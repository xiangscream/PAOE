"""Isolated Antigravity first-install and receiver-readiness contracts."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout, redirect_stderr
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

CORE = Path(__file__).resolve().parents[1]
SCRIPTS = CORE / "code" / "paoe" / "scripts"
NOTICES = CORE.parent / "Project-Template" / "Workstations" / "_workstation" / "notices"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(NOTICES))

import antigravity as agy
import paos_contact
import paos_wakeup


class AntigravityRegisterTests(unittest.TestCase):
    SESSION = "abcdef12-1234-5678-1234-567812345678"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.scripts = self.root / "install" / "scripts"
        script = self.scripts / "wakeup_native" / "antigravity_sidecar.py"
        script.parent.mkdir(parents=True)
        script.write_text("# fixture sidecar\n", encoding="utf-8")
        conversations = self.root / "antigravity" / "conversations"
        conversations.mkdir(parents=True)
        (conversations / (self.SESSION + ".db")).write_bytes(b"conversation")

    def register(self, session=None):
        return agy.register(self.root, "S032", session or self.SESSION, self.scripts)

    def test_first_install_creates_missing_config_and_project_entries(self):
        self.assertFalse((self.root / "config" / "config.json").exists())
        self.assertFalse((self.root / "config" / "projects").exists())
        target, runtime = self.register()
        key = "paoe-wake-s032"
        folder = self.root / "config" / "sidecars" / key
        self.assertEqual(target, folder / "contact-target.json")
        self.assertEqual(runtime, self.root / "antigravity/sidecar_data" / key / "data/wake-receiver.json")
        config = json.loads((self.root / "config/config.json").read_text(encoding="utf-8"))
        entry = config["sidecars"][key]
        self.assertEqual(entry["enabled"], True)
        self.assertEqual(entry["schemaVersion"], 1)
        project_id = entry["projectId"]
        project = self.root / "config" / "projects" / (project_id + ".json")
        data = json.loads(project.read_text(encoding="utf-8"))
        self.assertEqual((data["id"], data["name"], data["sidecar"]["sidecarId"]),
                         (project_id, key, key))
        self.assertTrue(data["permissionGrants"]["v2Migrated"])
        sidecar = json.loads((folder / "sidecar.json").read_text(encoding="utf-8"))
        self.assertNotIn("-B", sidecar["args"])
        self.assertIn("--conversation", sidecar["args"])
        self.assertIn(self.SESSION, sidecar["args"])
        self.assertIn("--stop-file", sidecar["args"])
        contact = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(contact["runtime_file"], runtime.as_posix())
        self.assertEqual(contact["stop_file"], (folder / "STOP").as_posix())

    def test_existing_config_grants_and_projects_are_preserved(self):
        config_path = self.root / "config/config.json"
        project_dir = self.root / "config/projects"
        project_dir.mkdir(parents=True)
        other_id = str(uuid4())
        other_project = project_dir / (other_id + ".json")
        other_data = {"id": other_id, "name": "other", "permissionGrants": {"allow": ["keep"]}}
        other_project.write_text(json.dumps(other_data), encoding="utf-8")
        config_path.write_text(json.dumps({
            "theme": "dark",
            "permissions": {"allow": ["existing"]},
            "sidecars": {"other": {"enabled": True, "projectId": other_id, "schemaVersion": 1}},
        }), encoding="utf-8")
        self.register()
        config = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(config["theme"], "dark")
        self.assertEqual(config["permissions"], {"allow": ["existing"]})
        self.assertEqual(config["sidecars"]["other"]["projectId"], other_id)
        self.assertEqual(json.loads(other_project.read_text(encoding="utf-8")), other_data)
        project_id = config["sidecars"]["paoe-wake-s032"]["projectId"]
        project = project_dir / (project_id + ".json")
        # App-added grants and resources on our project file must not be overwritten.
        granted = {**json.loads(project.read_text(encoding="utf-8")),
                   "projectResources": {"file": str(project_dir / "example.md")},
                   "permissionGrants": {"permissionGrants": {"allow": ["read"]}, "v2Migrated": True}}
        project.write_text(json.dumps(granted), encoding="utf-8")
        before_config = config_path.read_bytes()
        before_project = project.read_bytes()
        self.register()
        self.assertEqual(config_path.read_bytes(), before_config)
        self.assertEqual(project.read_bytes(), before_project)

    def test_existing_sidecar_launch_settings_reenter_without_b_rewrite(self):
        folder = self.root / "config/sidecars/paoe-wake-s032"
        self.register()
        sidecar = folder / "sidecar.json"
        config = self.root / "config/config.json"
        before_sidecar, before_config = sidecar.read_bytes(), config.read_bytes()
        launch = json.loads(before_sidecar)
        self.assertNotIn("-B", launch["args"])
        self.register()
        self.assertEqual(sidecar.read_bytes(), before_sidecar)
        self.assertEqual(config.read_bytes(), before_config)
        self.assertEqual(launch["args"], [self.scripts.as_posix() + "/wakeup_native/antigravity_sidecar.py",
                                         "--conversation", self.SESSION,
                                         "--stop-file", (folder / "STOP").as_posix()])

    def test_partial_install_without_config_adopts_existing_project_and_grants(self):
        project_id = str(uuid4())
        project_dir = self.root / "config/projects"
        project_dir.mkdir(parents=True)
        project = project_dir / (project_id + ".json")
        existing = {"id": project_id, "name": "paoe-wake-s032", "sidecar": {"sidecarId": "paoe-wake-s032"},
                    "permissionGrants": {"permissionGrants": {"allow": ["read"]}, "v2Migrated": True},
                    "projectResources": {"keep": True}}
        project.write_text(json.dumps(existing), encoding="utf-8")
        before = project.read_bytes()
        self.register()
        config = json.loads((self.root / "config/config.json").read_text(encoding="utf-8"))
        self.assertEqual(config["sidecars"]["paoe-wake-s032"]["projectId"], project_id)
        self.assertEqual(project.read_bytes(), before)

    def test_stop_disabled_and_conflicting_identity_files_are_not_overwritten(self):
        key = "paoe-wake-s032"
        folder = self.root / "config/sidecars" / key
        folder.mkdir(parents=True)
        (folder / "STOP").write_text("stop", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "STOP"):
            self.register()
        self.assertFalse((self.root / "config/config.json").exists())
        (folder / "STOP").unlink()

        config_path = self.root / "config/config.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps({"sidecars": {key: {"enabled": False, "projectId": str(uuid4())}}}), encoding="utf-8")
        before = config_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "停用"):
            self.register()
        self.assertEqual(config_path.read_bytes(), before)
        config_path.unlink()

        sidecar = folder / "sidecar.json"
        sidecar.write_text(json.dumps({"display_name": "other", "command": "x", "args": ["--conversation", str(uuid4())],
                                       "restart_policy": "on-failure"}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "现有文件不匹配"):
            self.register()
        self.assertFalse(config_path.exists())

    def test_session_must_be_existing_canonical_conversation(self):
        with self.assertRaisesRegex(ValueError, "原会话"):
            self.register(str(uuid4()))
        with self.assertRaisesRegex(ValueError, "原会话"):
            self.register(self.SESSION.upper())


class AntigravityReceiverWaitTests(unittest.TestCase):
    SESSION = "12345678-1234-5678-1234-567812345678"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.runtime = self.root / "antigravity/sidecar_data/paoe-wake-s032/data/wake-receiver.json"
        self.server = socket.socket()
        self.addCleanup(self.server.close)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(1)
        self.port = self.server.getsockname()[1]

    def payload(self, **overrides):
        data = {"endpoint": f"http://127.0.0.1:{self.port}",
                "targets": [self.SESSION], "token": "fixture-token"}
        data.update(overrides)
        return data

    def write_runtime(self, **overrides):
        self.runtime.parent.mkdir(parents=True, exist_ok=True)
        self.runtime.write_text(json.dumps(self.payload(**overrides)), encoding="utf-8")

    def no_sleep_time(self):
        def fail_sleep(_):
            raise AssertionError("must not poll with sleep")
        return patch.object(agy, "time", SimpleNamespace(monotonic=time.monotonic, sleep=fail_sleep))

    @unittest.skipUnless(os.name == "nt", "Windows native directory events")
    def test_waits_for_native_directory_event_without_sleep_polling(self):
        def create():
            time.sleep(0.15)
            self.write_runtime()
        worker = threading.Thread(target=create, daemon=True)
        worker.start()
        with self.no_sleep_time():
            started = time.monotonic()
            agy.wait_for_receiver(self.runtime, self.SESSION, timeout=3)
            elapsed = time.monotonic() - started
        worker.join(3)
        self.assertTrue(self.runtime.is_file())
        self.assertLess(elapsed, 2.0)

    def test_existing_runtime_verifies_without_waiting_or_sleeping(self):
        self.write_runtime()
        with self.no_sleep_time():
            agy.wait_for_receiver(self.runtime, self.SESSION, timeout=0)

    @unittest.skipUnless(os.name == "nt", "Windows native directory events")
    def test_timeout_explains_next_step_and_never_claims_success(self):
        with self.no_sleep_time():
            started = time.monotonic()
            with self.assertRaisesRegex(ValueError, "尚未加载接收器.*重试.*未完成绑定"):
                agy.wait_for_receiver(self.runtime, self.SESSION, timeout=0.05)
            self.assertLess(time.monotonic() - started, 1.0)
        self.assertFalse(self.runtime.exists())

    def test_verify_rejects_wrong_target(self):
        self.write_runtime(targets=["different"])
        with self.assertRaisesRegex(ValueError, "接收器目标或本机地址错误"):
            agy.verify(self.runtime, self.SESSION)


class AntigravityBodyModeTests(unittest.TestCase):
    SESSION = "12345678-1234-5678-1234-567812345678"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.app_home = self.base / "home"
        self.root = self.app_home / ".gemini"
        scripts = self.base / "install" / "scripts"
        script = scripts / "wakeup_native" / "antigravity_sidecar.py"
        script.parent.mkdir(parents=True)
        script.write_text("# fixture sidecar\n", encoding="utf-8")
        conversations = self.root / "antigravity" / "conversations"
        conversations.mkdir(parents=True)
        (conversations / (self.SESSION + ".db")).write_bytes(b"conversation")
        self.scripts = scripts
        self.install = self.base / "installation.json"
        self.project = self.base / "project"
        self.ref = {"home_id": "S032", "project_id": "3002", "project_root": str(self.project)}

    def test_home_mode_success_stays_single_json_object(self):
        key = "paoe-wake-s032"
        stop = self.root / "config/sidecars" / key / "STOP"
        grant = self.root / "antigravity/sidecar_data" / key / "data/wake-receiver.json"
        targets = {"S032": {"runtime": "antigravity", "session_id": self.SESSION,
                            "stop_file": stop.as_posix(), "runtime_file": grant.as_posix()}}
        out, err = io.StringIO(), io.StringIO()
        with patch.object(Path, "home", return_value=self.app_home), \
                patch.object(agy, "context", return_value=(self.install, {}, self.scripts, self.root, self.ref)), \
                patch.object(agy, "wait_for_receiver"), patch.object(agy, "verify"), \
                patch.object(paos_contact, "load_native_targets", return_value=targets), \
                redirect_stdout(out), redirect_stderr(err):
            code = agy.main(["--installation-file", str(self.install), "--home", "S032",
                             "--session-id", self.SESSION])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(json.loads(out.getvalue()), {"ok": True, "home": "S032", "listening": True})

    def test_home_mode_failure_returns_json_without_false_success(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(agy, "context", side_effect=ValueError("原会话不存在")), \
                redirect_stdout(out), redirect_stderr(err):
            code = agy.main(["--home", "S032", "--session-id", self.SESSION])
        self.assertEqual(code, 1)
        value = json.loads(out.getvalue())
        self.assertIs(value["ok"], False)
        self.assertIs(value["listening"], False)
        self.assertIn("原会话不存在", value["error"])
        self.assertEqual(err.getvalue(), "")


class AntigravitySidecarEntryTests(unittest.TestCase):
    SESSION = "abcdef12-1234-5678-1234-567812345678"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.pkg = self.root / "paoe-core/Core/code/paoe/scripts"
        (self.pkg / "wakeup_native").mkdir(parents=True)
        self.sidecar = self.pkg / "wakeup_native/antigravity_sidecar.py"
        shutil.copyfile(SCRIPTS / "wakeup_native/antigravity_sidecar.py", self.sidecar)
        shutil.copyfile(SCRIPTS / "paos_event_server.py", self.pkg / "paos_event_server.py")
        self.data_dir = self.root / "sidecar-data/data"
        self.data_dir.mkdir(parents=True)
        self.runtime = self.data_dir / "wake-receiver.json"
        self.stop = self.root / "STOP"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        fake = self.bin / ("agentapi.exe" if os.name == "nt" else "agentapi")
        fake.write_bytes(b"fixture")
        if os.name != "nt":
            fake.chmod(0o755)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in {"PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX"}}
        self.env["ANTIGRAVITY_EXECUTABLE_DATA_DIR"] = str(self.data_dir)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env.get("PATH", "")

    def launch_settings(self):
        return {
            "display_name": "PAOE wake S032",
            "command": Path(sys.executable).as_posix(),
            "args": [self.sidecar.as_posix(), "--conversation", self.SESSION,
                     "--stop-file", self.stop.as_posix()],
            "restart_policy": "on-failure",
        }

    def launch(self, command, args):
        process = subprocess.Popen([command, *args], cwd=self.root, env=self.env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE)
        self.addCleanup(self.stop_process, process)
        return process

    def stop_process(self, process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if process.stderr:
            process.stderr.close()

    def wait_runtime(self, process):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                error = process.stderr.read().decode("utf-8", "replace") if process.stderr else ""
                self.fail(f"sidecar exited {process.returncode}: {error}")
            try:
                data = json.loads(self.runtime.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(0.05)
                continue
            if data.get("targets") == [self.SESSION] and data.get("token"):
                return data
            time.sleep(0.05)
        self.fail("sidecar did not publish wake-receiver.json")

    def test_existing_sidecar_launch_without_b_writes_no_cache_and_reenters(self):
        settings = self.launch_settings()
        self.assertNotIn("-B", settings["args"])
        first_process = self.launch(settings["command"], settings["args"])
        first = self.wait_runtime(first_process)
        self.stop_process(first_process)
        self.runtime.unlink()
        second_process = self.launch(settings["command"], settings["args"])
        second = self.wait_runtime(second_process)
        self.stop_process(second_process)
        self.assertEqual(first["targets"], [self.SESSION])
        self.assertEqual(second["targets"], [self.SESSION])
        self.assertFalse(list(self.root.rglob("*.pyc")))
        self.assertFalse(list(self.root.rglob("__pycache__")))

    def test_stop_is_still_a_send_fence_for_sidecar_launched_without_b(self):
        self.stop.write_text("STOP", encoding="utf-8")
        settings = self.launch_settings()
        process = self.launch(settings["command"], settings["args"])
        runtime = self.wait_runtime(process)
        request = Request(runtime["endpoint"] + "/send",
                          data=json.dumps({"session_id": self.SESSION, "message": "fixture",
                                           "clientRequestId": "a" * 32}).encode("utf-8"),
                          headers={"Authorization": "Bearer " + runtime["token"],
                                   "Content-Type": "application/json"},
                          method="POST")
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=5)
        self.assertEqual(raised.exception.code, 400)
        self.assertEqual(json.loads(raised.exception.read())["error"], "native_stopped")
        self.stop_process(process)
        self.assertTrue(self.stop.is_file())
        self.assertFalse(list(self.root.rglob("*.pyc")))

    def test_antigravity_entry_imports_local_module_without_cache_without_b(self):
        notices = self.root / "notices"
        notices.mkdir()
        entry = notices / "antigravity.py"
        shutil.copyfile(NOTICES / "antigravity.py", entry)
        shutil.copyfile(NOTICES / "wake_entry.py", notices / "wake_entry.py")
        result = subprocess.run([sys.executable, str(entry), "--help"], cwd=self.root,
                                env=self.env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertFalse(list(notices.rglob("*.pyc")))
        self.assertFalse(list(notices.rglob("__pycache__")))


if __name__ == "__main__":
    unittest.main()
