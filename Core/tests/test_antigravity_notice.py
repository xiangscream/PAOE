"""Isolated Antigravity first-install and receiver-readiness contracts."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout, redirect_stderr
from types import SimpleNamespace
from unittest.mock import patch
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


if __name__ == "__main__":
    unittest.main()
