"""Isolated protocol tests. No desktop, real Sidecars or account data."""
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
import antigravity_login_check as login
from paos_antigravity_steps import Step, Unknown
from paos_wake_delivery import _binding, _verify_original_submission
from runtime_transports import antigravity as agy, gemini_desktop as gd


def step(index, source=5, kind=101, run=b"same", local=True):
    return Step(index, kind, 3, source, run, b"", (), local)


class WakeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = dict(runtime="antigravity", session_id="test", stop_file=str(self.root/"side"/"STOP"),
                           runtime_file=str(self.root/"receiver.json"))
        self.baseline = dict(trajectory="t", before_idx=1)

    def test_sdk_only(self):
        for steps, expected in [
            ([step(1)], None), ([step(2, 6)], None), ([step(2, 4, 14)], None),
            ([step(2, local=False)], None), ([step(2, run=b"")], None),
            ([step(1, 4, 14), step(2)], None), ([step(1, 4, 14, b"prior"), step(2)], 2),
            ([step(2, 6), step(3)], 3), ([step(2)], 2), ([step(4)], None)
        ]:
            with self.subTest(steps=steps), patch.object(agy, "read_tail", return_value=("t", steps)):
                self.assertEqual(agy.observe_sdk("test", self.baseline), expected)
        with patch.object(agy, "read_tail", return_value=("other", [step(2)])):
            self.assertIsNone(agy.observe_sdk("test", self.baseline))

    def test_one_send_with_locked_or_delayed_tail(self):
        Path(self.target["runtime_file"]).write_text(json.dumps(dict(
            endpoint="http://127.0.0.1:19999", targets=["test"], token="fixture")))
        result = dict(session_id="test", clientRequestId="r")
        for reads, expected in [
            ([Unknown("db_locked")], "exit_zero_unconfirmed"),
            ([("t", [step(1)]), Unknown("db_locked")], "exit_zero_unconfirmed"),
            ([("t", [step(1)])] * 4, "exit_zero_unconfirmed"),
            ([("t", [step(1)])] * 3 + [("t", [step(2)])], "trajectory_sdk_step_observed")
        ]:
            with patch.object(agy, "read_tail", side_effect=reads) as tail, \
                    patch.object(agy.base, "request", return_value=(result, 200)) as send, \
                    patch.object(agy.time, "sleep"):
                receipt = agy.antigravity(self.target, "fixture", None, request_id="r")
                self.assertEqual(receipt["native_disposition"], expected)
                self.assertEqual(len(reads), tail.call_count)
                send.assert_called_once()
                self.assertNotIn("fixture", str(receipt))

    def test_lookup_only_same_contact(self):
        row = dict(binding=_binding(self.target), state="submitted",
                   native_disposition="exit_zero_unconfirmed", trajectory_baseline=self.baseline)
        with patch.object(agy, "read_tail", return_value=("t", [step(2)])) as read:
            changed = dict(self.target, session_id="other")
            self.assertIs(_verify_original_submission(None, row, changed), row)
            read.assert_not_called()
            self.assertEqual(_verify_original_submission(None, row, self.target)["step_index"], 2)
            read.assert_called_once()
            self.assertNotIn("step_index", row)

    def test_inventory_skips_other_hosts_and_stops(self):
        config = self.root/".gemini/config/config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"sidecars":{"side":{"enabled":True}}}))
        stop = Path(self.target["stop_file"])
        stop.parent.mkdir()
        stop.touch()
        self.assertEqual(login.check(self.target, None, {}), "stopped")
        stop.unlink()
        self.assertEqual(login.check(self.target, None, {}), "disabled")
        stream = io.StringIO()
        with patch.object(Path, "home", return_value=self.root), patch("paos_desktop_health._probe") as probe:
            targets = {"a": self.target, "b": {"runtime":"codex"}, "c":{"runtime":"antigravity"}}
            login.inventory(None, targets, stream)
            probe.assert_not_called()
            Path(self.target["runtime_file"]).touch()
            probe.side_effect = [("reachable",""), ("unknown","")]
            login.inventory(None, {"d":self.target,"e":self.target}, stream)
        self.assertEqual([json.loads(s)["state"] for s in stream.getvalue().splitlines()],
                         ["runtime_missing","config_unknown","ready","sidecar_offline"])

    @unittest.skipUnless(sys.platform == "win32", "Windows login")
    def test_login_once_and_spawn_failure(self):
        with patch("codex_login_recovery.login_key", return_value="fixture"), \
                patch("paos_installation.load_installation_descriptor"), \
                patch("paos_installation.effective_data_root", return_value=self.root), \
                patch.object(subprocess,"Popen",side_effect=[OSError(), None]) as spawn:
            for _ in range(3):
                login.launch_once(self.root/"install")
            self.assertEqual(spawn.call_count, 2)
            self.assertTrue(login.journal(self.root, "fixture").exists())

    def test_managed_opt_in_and_disabled(self):
        a, b = ["https://gemini.google.com/app/" + name for name in ("alpha", "beta")]
        target = dict(session_id=a, stop_file=str(self.root/"STOP"), managed_urls=[a,b])
        for invalid in ([b], [a,a], [a, a+"?pli=1"], [a, "file:///"], a):
            self.assertRaises(ValueError, gd._managed, a, invalid)
        helper = self.root/"helper.exe"
        helper.touch()
        with patch.object(gd, "plugin_path", return_value=helper), patch.object(gd,"os") as system, \
                patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True), patch.object(subprocess,"run") as run:
            system.name="nt"
            run.return_value = subprocess.CompletedProcess([], 0, stdout=b"idle")
            self.assertEqual(gd.busy_state(target), "idle")
            self.assertEqual(len(run.call_args.args[0]), 4)
            gd._call(target, "send", "fixture")
            self.assertEqual(run.call_args.args[0][-2:], [a,b])
            (self.root/"DISABLED").touch()
            self.assertEqual(gd._call(target, "send"), "unavailable")
            self.assertEqual(run.call_count, 2)
