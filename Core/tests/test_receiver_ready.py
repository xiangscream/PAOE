"""Real process exits and named events, no production Contact, prompts or model calls."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

scripts = Path(__file__).resolve().parents[1] / "code/paoe/scripts"
sys.path.insert(0, str(scripts))
import codex_receiver_session_start as start
from wakeup_native.codex_receiver import READY_EVENT, startup_event

# A child can finish before the waiting thread runs, quit during startup or
# remain alive after a parent timeout. Hold the late one on stdin, not a timer.
CHILD = """
import os,sys
sys.path.insert(0,sys.argv[1])
from wakeup_native.codex_receiver import READY_EVENT,startup_event
from paos_content_watch_win32 import set_event
# Process launch and cold Python imports vary under a busy CI runner.
# Coordinate only the test fixture, keeping the production event wait intact.
print("loaded",flush=True)
if sys.argv[2]=='late': sys.stdin.buffer.read(1)
with startup_event(os.environ[READY_EVENT]) as ev:
    set_event(ev)
print('signalled',flush=True)
sys.stdin.buffer.read(1)
"""


@unittest.skipUnless(os.name == "nt", "Windows named events")
class Startup(unittest.TestCase):
    def test_parent_checks_ready_exactly_once_and_does_not_kill_a_late_child(self):
        for mode in ["ready", "late"]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as scratch:
                home = Path(scratch)
                name = "Local\\PAOE.Fixture." + uuid4().hex
                args = [sys.executable, "-B", "-c", CHILD, str(scripts), mode]
                with (
                    startup_event(name) as ready,
                    patch.object(start, "reusable_owned_runtime") as status,
                ):
                    child = subprocess.Popen(
                        args,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        env={**os.environ, READY_EVENT: name},
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    self.assertEqual(child.stdout.readline().strip(), b"loaded")
                    status.return_value = child.pid
                    result = start._automatic_start(
                        child, ready, home / "runtime.json", home / "STOP", {}, "fixture"
                    )
                    self.assertIsNone(child.poll())
                    if mode == "ready":
                        self.assertIn("receiver_prepare_ready", result)
                        status.assert_called_once_with(
                            home / "runtime.json",
                            home / "STOP",
                            environment={},
                            expected_pid=child.pid,
                        )
                    else:
                        self.assertIn("not ready", result)
                        status.assert_not_called()
                output, _ = child.communicate(b"xy", timeout=6)
                self.assertEqual((child.returncode, output.strip()), (0, b"signalled"))

    def test_ready_status_failures_keep_the_task_without_a_second_request(self):
        import paos_codex_hook as hook
        from wakeup_native.codex_receiver import ReceiverError
        from runtime_injection import InjectionError

        errors = [
            InjectionError("busy", code="native_busy"),
            ReceiverError("not_available", "late"),
            OSError("io"),
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            home = {"home_id": "fixture", "home_kind": "project_agent", "project_id": "3004"}
            response = dict(
                schema="paoe-context/v1",
                home_id="fixture",
                reason="request",
                missing=[],
                documents=[dict(kind="task", body="Retained TODO", path="TODO.md", version="1")],
            )
            for exc in errors:
                with self.subTest(error=type(exc).__name__):
                    name = "Local\\PAOE.Fixture." + uuid4().hex
                    child_args = [sys.executable, "-B", "-c", CHILD, str(scripts), "ready"]
                    with (
                        startup_event(name) as signal,
                        subprocess.Popen(
                            child_args,
                            stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE,
                            env={**os.environ, READY_EVENT: name},
                            creationflags=subprocess.CREATE_NO_WINDOW,
                        ) as child,
                    ):
                        self.assertEqual(child.stdout.readline().strip(), b"loaded")

                        def check(**kw):
                            return start._automatic_start(
                                child, signal, path / "runtime", path / "STOP", {}, "fixture"
                            )

                        with (
                            patch.dict(os.environ, CODEX_THREAD_ID="fixture-thread"),
                            patch.object(hook, "load_installation_descriptor", return_value={}),
                            patch.object(
                                hook,
                                "registered_target",
                                return_value=(home, dict(stop_file=str(path / "STOP"))),
                            ),
                            patch.object(hook, "observe_hook_entry"),
                            patch.object(hook, "prepare_current", side_effect=check),
                            patch.object(
                                start, "reusable_owned_runtime", side_effect=exc
                            ) as status,
                            patch.object(hook, "call_context", return_value=response) as read,
                        ):
                            result = hook.run_hook(
                                dict(
                                    session_id="fixture-thread", hook_event_name="UserPromptSubmit"
                                ),
                                path / "install",
                            )
                        self.assertIsNone(child.poll())
                        child.communicate(b"x", timeout=4)
                        status.assert_called_once()
                        read.assert_called_once()
                        self.assertIn("receiver_prepare_unavailable", result["systemMessage"])
                        self.assertIn(
                            getattr(exc, "code", type(exc).__name__), result["systemMessage"]
                        )
                        self.assertIn(
                            "Retained TODO", result["hookSpecificOutput"]["additionalContext"]
                        )
                        self.assertNotIn("continue", result)

    def test_early_exit_reuses_one_diagnostic_log_and_manual_has_no_ready_event(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            runtime = root / "project" / "runtime.json"
            data = root / "data"
            descriptor = {
                "configured": True,
                "source_root": str(scripts.parent),
                "data_root": str(data),
            }
            target = {
                "extension": {
                    "windows_python": sys.executable,
                    "receiver_runtime_file": str(runtime),
                },
                "stop_file": str(root / "STOP"),
            }
            event = dict(session_id="synthetic", hook_event_name="UserPromptSubmit")
            processes = []
            popen = subprocess.Popen

            def fake(_args, **kw):
                self.assertEqual(kw["stdout"], subprocess.DEVNULL)
                self.assertEqual(READY_EVENT in kw["env"], len(processes) < 2)
                child = popen(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        "import sys; print('example-error',file=sys.stderr); sys.exit(7)",
                    ],
                    stdin=kw["stdin"],
                    stdout=kw["stdout"],
                    stderr=kw["stderr"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                processes.append(child)
                return child

            with (
                patch.dict(
                    os.environ, CODEX_THREAD_ID="synthetic", CODEX_APP_TOOLS_PIPE_PATH="fixture"
                ),
                patch.object(start, "load_installation_descriptor", return_value=descriptor),
                patch.object(
                    start, "registered_target", return_value=({"home_id": "fixture"}, target)
                ),
                patch.object(start, "publish_current", return_value=root / "not-a-real-contact"),
                patch.object(start, "reusable_owned_runtime") as status,
                patch.object(start.subprocess, "Popen", side_effect=fake),
            ):
                for _ in range(2):
                    result = start.prepare_current(
                        event=event, installation_path=root / "install.json"
                    )
                    self.assertIn("exited with code 7", result)
                manual = start.prepare_current(installation_path=root / "install.json")
                self.assertIn("receiver_prepare_started", manual)
                status.assert_not_called()
            for p in processes:
                self.assertEqual(p.wait(timeout=3), 7)
            logs = list(root.rglob("*.log"))
            self.assertEqual(logs, [data / "logs" / "codex-start" / "fixture.stderr.log"])
            self.assertEqual(logs[0].read_text().splitlines(), ["example-error"] * 3)
            self.assertFalse(any(runtime.parent.iterdir()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
