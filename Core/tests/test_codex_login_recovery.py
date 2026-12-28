"""No production Home, Desktop call or reminder. Two real Windows mutex contenders."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
import codex_login_recovery as recovery
import codex_receiver_session_start as hook


class LoginRecovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = dict(configured=True, data_root=temp.name)
        root = recovery.folder(self.data)
        root.mkdir(parents=True)
        self.file = root / "recovery.json"
        self.rows = {k: dict(session=k+"-thread", runtime=str(root/k), stop=str(root/(k+".STOP")))
                     for k in ("A", "B", "C")}
        self.file.write_text(json.dumps(self.rows))
        self.client = Mock()
        self.locate = self.enterContext(patch.object(recovery.CodexDesktop, "locate",
                                                     return_value=(self.client, "notLoaded")))
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID="A-thread"))
        self.verify = self.enterContext(patch.object(recovery, "verified", return_value=True))
        self.state = self.enterContext(patch.object(recovery, "inspect_owner",
                                                    return_value="process_not_running"))

    def batch(self):
        out = io.StringIO()
        recovery.recover(self.data, "A", out)
        return [json.loads(row)["state"] for row in out.getvalue().splitlines()]

    def test_exact_target_fixed_prompt_no_model_or_retry(self):
        self.state.side_effect = ["process_not_running", "process_not_running", "prepared"]
        self.client.wake.side_effect = TimeoutError()
        self.assertEqual(self.batch(), ["reserved_before_submit", "uncertain", "prepared", "batch_finished"])
        self.client.wake.assert_called_once()
        self.assertEqual(self.client.wake.call_args.args, ("B-thread", recovery.MESSAGE))
        self.assertEqual(set(self.client.wake.call_args.kwargs), {"request_id"})

    def test_stop_or_hook_wins_before_submit(self):
        for state in ("stopped", "prepared", "binding_changed", "membership_changed"):
            self.state.side_effect = ["process_not_running", state, "process_unknown"]
            self.assertEqual(self.batch(), [state, "process_unknown", "batch_finished"])
        self.client.wake.assert_not_called()

    def test_busy_stale_desktop_and_policy_revocation(self):
        self.locate.return_value = self.client, "active"
        self.assertEqual(self.batch(), ["not_idle", "not_idle", "batch_finished"])
        self.verify.return_value = False
        self.assertEqual(self.batch(), ["caller_or_policy_changed"])
        self.verify.return_value = True
        self.locate.side_effect = lambda thread: (self.file.write_text("{}") and self.client, "idle")
        self.assertEqual(self.batch(), ["caller_or_policy_changed"])
        self.client.wake.assert_not_called()

    def test_offline_only_and_owner_never_targeted(self):
        self.state.side_effect = ["process_identity_mismatch"] * 2 + ["runtime_file_missing"] * 2
        self.assertEqual(self.batch().count("submitted"), 2)
        self.assertEqual([x.args[0] for x in self.client.wake.call_args_list], ["B-thread", "C-thread"])
        os.environ["CODEX_THREAD_ID"] = "foreign"
        self.assertEqual(self.batch(), ["caller_changed"])

    @unittest.skipUnless(os.name == "nt", "Windows login mutex")
    def test_two_owners_one_batch_no_recursion_and_next_login(self):
        def launch(k):
            recovery.launch_once(k, self.rows[k]["session"])
        with (patch.object(recovery, "load_installation_descriptor", return_value=self.data),
              patch.object(recovery, "login_key", return_value="login1") as key,
              patch.object(recovery.subprocess, "Popen") as spawn,
              ThreadPoolExecutor(max_workers=2) as pool):
            spawn.side_effect = OSError("no start")
            launch("A")
            spawn.side_effect = None
            spawn.reset_mock()
            list(pool.map(launch, ["A", "B"]))
            launch("C")
            spawn.assert_called_once()
            initiator = spawn.call_args.args[0][-2]
            self.assertEqual(spawn.call_args.kwargs["env"]["CODEX_THREAD_ID"], initiator+"-thread")
            key.return_value = "login2"
            launch("C")
            self.assertEqual(spawn.call_count, 2)

    def test_only_receiver_prompt_after_success(self):
        for kind, result, expected in (
            ("SessionStart", "receiver_prepare_ready:", False),
            ("UserPromptSubmit", "receiver_prepare_unavailable:", False),
            ("UserPromptSubmit", "receiver_prepare_ready:", True),
            ("UserPromptSubmit", "receiver_prepare_reused:", True),
        ):
            event = dict(hook_event_name=kind, session_id="A-thread", prompt="private")
            with (patch.object(sys, "argv", ["hook"]),
                  patch.object(sys, "stdin", Mock(buffer=io.BytesIO(json.dumps(event).encode()))),
                  patch.object(sys, "stdout", io.StringIO()),
                  patch.object(hook, "observe_hook_entry", return_value={"home_id": "A"}),
                  patch.object(hook, "prepare", return_value=result),
                  patch.object(recovery, "launch_once") as launch):
                self.assertEqual(hook.main(), 0)
                self.assertEqual(launch.called, expected)
                if expected:
                    launch.assert_called_once_with("A", "A-thread")
