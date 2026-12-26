"""Exercise notice entry boundaries against disposable registered Homes only."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SYSTEM = next(p for p in Path(__file__).resolve().parents if (p / 'Core/code/paoe/scripts/paos.py').is_file())
SCRIPTS = SYSTEM / 'Core/code/paoe/scripts'
MOTHER = SYSTEM / 'Project-Template/Workstations/_workstation/notices'
sys.path.insert(0, str(SCRIPTS))
import codex_receiver_session_start
import paos_contact


class WakeEntryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='paoe-wake-entry-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / 'Project/Workstations/3002-s099'
        notices = self.home / 'notices'; notices.mkdir(parents=True)
        for name in ('codex.py', 'opencode.py', 'wake_entry.py'):
            shutil.copyfile(MOTHER / name, notices / name)
        self.install = self.root / 'installation.json'
        self.install.write_text(json.dumps({
            'schema': 'paos-installation/v1', 'source_root': str(SCRIPTS.parent),
            'data_root': str(self.root/'data'),
            'library_roots_config': str(self.root/'libraries.json'),
        }), 'utf-8')
        record = self.root / 'data/project-registry/projects/3002.json'
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({'schema': 'paos-project-registry/v1', 'id': '3002',
            'root_path': str(self.root/'Project'), 'homes': ['3002-s099'],
            'coordinator_home_id': '3002-s099'}), 'utf-8')
        spec = importlib.util.spec_from_file_location('fixture_wake_entry', notices/'wake_entry.py')
        self.entry = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.entry)

    def snapshot(self):
        return {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                if p.is_file() else None for p in self.root.rglob('*')}

    def call(self, driver, *args):
        with contextlib.redirect_stderr(io.StringIO()):
            return self.entry.main(driver, ['--installation-file', str(self.install), *args])

    def test_shared_entry_uses_registered_home_and_copies_cannot_retarget(self):
        spec = importlib.util.spec_from_file_location("shared_wake_entry", MOTHER / "wake_entry.py")
        shared = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(shared)
        before = self.snapshot()
        result = shared.context(str(self.install), home_id="3002-s099")
        self.assertEqual(result[3], self.home.resolve())
        self.assertEqual(result[4]["home_id"], "3002-s099")
        with self.assertRaisesRegex(ValueError, "共享入口"):
            self.entry.context(str(self.install), home_id="3002-s099")
        self.assertEqual(before, self.snapshot())

    def test_codex_binding_uses_this_home_and_explicit_installation(self):
        before = self.snapshot()
        with patch.dict(os.environ, {'PAOS_INSTALLATION_FILE': str(self.root/'wrong.json')}), \
             patch.object(self.entry.subprocess, 'run') as run:
            run.return_value.returncode = 0
            self.assertEqual(self.call('codex', 'bind', '--session-id', 'real-thread'), 0)
            command = run.call_args.args[0]
            self.assertEqual(command[command.index('bind')+1:],
                ['3002','3002-s099','--driver','codex','--native-session-id','real-thread'])
            self.assertEqual(run.call_args.kwargs['env']['PAOS_INSTALLATION_FILE'], str(self.install))
        self.assertEqual(before, self.snapshot())

    def test_opencode_binding_uses_the_supplied_private_config(self):
        config = self.root/'target.json'; config.write_text('{}','utf-8')
        before = self.snapshot()
        with patch.object(self.entry.subprocess, 'run') as run:
            run.return_value.returncode = 0
            self.assertEqual(self.call('opencode','bind','--session-id','real-session','--driver-config',str(config)),0)
            command = run.call_args.args[0]
            self.assertEqual(command[-2:], ['--driver-config',str(config.resolve())])
            self.assertEqual(command[command.index('--driver')+1], 'opencode')
        self.assertEqual(before, self.snapshot())

    def test_copied_entry_outside_registered_home_is_rejected(self):
        wrong = self.root/'other/Workstations/3002-s099/notices/wake_entry.py'
        wrong.parent.mkdir(parents=True); shutil.copyfile(MOTHER/'wake_entry.py',wrong)
        self.entry.__file__ = str(wrong)
        before = self.snapshot()
        with patch.object(self.entry.subprocess,'run') as run:
            self.assertEqual(self.call('codex','bind','--session-id','thread'),2)
            run.assert_not_called()
        self.assertEqual(before,self.snapshot())

    def test_prepare_requires_original_desktop_environment(self):
        before = self.snapshot()
        with patch.dict(os.environ,{'CODEX_THREAD_ID':'','CODEX_APP_TOOLS_PIPE_PATH':''}), \
             patch.object(self.entry.subprocess,'run') as run:
            self.assertEqual(self.call('codex','prepare'),2); run.assert_not_called()
        self.assertEqual(before,self.snapshot())

    def test_prepare_rejects_another_owner(self):
        before = self.snapshot()
        with patch.dict(os.environ,{'CODEX_THREAD_ID':'other-thread','CODEX_APP_TOOLS_PIPE_PATH':'test-only'}), \
             patch.object(codex_receiver_session_start,'registered_target',return_value=({'home_path':str(self.root/'Other')},{})) as resolve, \
             patch.object(self.entry.subprocess,'run') as run:
            self.assertEqual(self.call('codex','prepare'),2); run.assert_not_called()
            resolve.assert_called_once()
        self.assertEqual(before,self.snapshot())

    def test_prepare_calls_installed_owner_guard_once(self):
        before = self.snapshot()
        with patch.dict(os.environ,{'CODEX_THREAD_ID':'owner-thread','CODEX_APP_TOOLS_PIPE_PATH':'test-only'}), \
             patch.object(codex_receiver_session_start,'registered_target',return_value=({'home_path':str(self.home)},{})) as resolve, \
             patch.object(self.entry.subprocess,'run') as run:
            run.return_value.returncode = 0
            self.assertEqual(self.call('codex','prepare'),0)
            resolve.assert_called_once(); run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-2:],
                [str(SCRIPTS/'codex_receiver_session_start.py'),'--prepare-current'])
            self.assertEqual(run.call_args.kwargs['cwd'],SCRIPTS)
        self.assertEqual(before,self.snapshot())

    def test_wrong_harness_is_rejected_before_execution(self):
        before = self.snapshot()
        with patch.object(paos_contact,'load_native_targets',return_value={'3002-s099':{'runtime':'opencode'}}), \
             patch.object(self.entry.subprocess,'run') as run:
            self.assertEqual(self.call('codex','status'),2); run.assert_not_called()
        self.assertEqual(before,self.snapshot())

    def test_uncertain_or_failed_wake_is_not_retried(self):
        before = self.snapshot()
        with patch.object(self.entry.subprocess,'run') as run:
            run.return_value.returncode = 17
            self.assertEqual(self.call('opencode','wake','--prompt','resume original task'),17)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-2:],['--prompt','resume original task'])
        self.assertEqual(before,self.snapshot())

    def test_real_status_is_read_only_without_native_session(self):
        before = self.snapshot(); actual_run = subprocess.run; receipts = []
        def capture(command, **kwargs):
            result = actual_run(command, **kwargs, capture_output=True, text=True, encoding='utf-8', timeout=15)
            receipts.append(result)
            return result
        with patch.object(self.entry.subprocess,'run',side_effect=capture):
            code = self.call('opencode','status')
        self.assertEqual(code,0,receipts[0].stdout+receipts[0].stderr)
        self.assertTrue(json.loads(receipts[0].stdout)['ok'])
        self.assertEqual(before,self.snapshot())



class SidecarOnboardingTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("fixture_agy", MOTHER/"antigravity.py")
        self.agy = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"wake_entry": unittest.mock.Mock()}):
            spec.loader.exec_module(self.agy)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.session = "00000000-1234-1234-1234-123456789abc"
        self.config = self.root/"config/config.json"
        self.config.parent.mkdir()
        self.config.write_text('{"sidecars":{"other":{"enabled":true}}}')
        self.db = self.root/"antigravity/conversations"/(self.session+".db")
        self.db.parent.mkdir(parents=True)
        self.db.touch()

    def test_plugin_receives_json_only_after_listener_and_binding_are_verified(self):
        import socket

        install = self.root / "installation.json"
        install.write_text(json.dumps({"schema": "paos-installation/v1", "source_root": str(SCRIPTS.parent),
                                       "data_root": str(self.root/"data"),
                                       "library_roots_config": str(self.root/"libraries.json")}))
        ref = {"home_id": "S999", "project_id": "3002", "project_root": str(self.root)}
        gemini = self.root / ".gemini"
        gemini.mkdir()
        self.config.parent.rename(gemini / "config")
        self.db.parent.parent.rename(gemini / "antigravity")
        runtime = gemini / "antigravity/sidecar_data/paoe-wake-s999/data/wake-receiver.json"
        runtime.parent.mkdir(parents=True)
        out = io.StringIO()
        with socket.socket() as server, patch.object(Path, "home", return_value=self.root), \
             patch.object(self.agy, "context", return_value=(install, {}, SCRIPTS, self.root, ref)) as context, \
             patch.object(sys, "argv", ["antigravity.py", "--installation-file", str(install),
                                         "--home", "S999", "--session-id", self.session]), \
             contextlib.redirect_stdout(out):
            server.bind(("127.0.0.1", 0))
            server.listen()
            runtime.write_text(json.dumps({"endpoint": f"http://127.0.0.1:{server.getsockname()[1]}",
                                           "targets": [self.session], "token": "fixture"}))
            self.agy.main()
        context.assert_called_once_with(str(install), home_id="S999")
        self.assertEqual(json.loads(out.getvalue()), {"ok": True, "home": "S999", "listening": True})

    def test_waiting_changes_are_checked_before_contact_write(self):
        from paos_wakeup import bind_wakeup
        from paos_contact import load_native_targets
        install = self.root / "installation.json"
        install.write_text(json.dumps({"schema": "paos-installation/v1", "source_root": str(SCRIPTS.parent),
                                      "data_root": str(self.root/"data"),
                                      "library_roots_config": str(self.root/"libraries.json")}))
        ref = {"home_id": "S999", "project_id": "3002", "project_root": str(self.root)}
        fake = (install, {}, SCRIPTS, self.root, ref)
        root = self.root / ".gemini"
        root.mkdir(exist_ok=True)
        self.config.parent.rename(root / "config")
        self.config = root / "config/config.json"
        self.db.parent.parent.rename(root / "antigravity")
        target, runtime = self.agy.register(root, "S999", self.session, SCRIPTS)
        runtime.parent.mkdir(parents=True)
        runtime.touch()
        for case in ("stop", "disabled", "other", "changed"):
            original = self.config.read_bytes()
            def change(*args):
                if case == "stop":
                    (target.parent/"STOP").touch()
                elif case == "disabled":
                    cfg = json.loads(original)
                    cfg["sidecars"]["paoe-wake-s999"]["enabled"] = False
                    self.config.write_text(json.dumps(cfg))
                else:
                    bind_wakeup(root=self.root, installation_path=install, project_id="3002",
                                agent_id="S998" if case == "other" else "S999", runtime_id="",
                                driver_name="antigravity" if case == "other" else "opencode",
                                driver_config={"runtime_file": str(runtime)}, native_session_id=self.session)
            with self.subTest(case=case), patch.object(self.agy, "context", return_value=fake), \
                 patch.object(Path, "home", return_value=self.root), \
                 patch.object(self.agy, "register", return_value=(target, runtime)), \
                 patch.object(self.agy, "verify", side_effect=change), \
                 patch.object(sys, "argv", ["antigravity.py", "--session-id", self.session]):
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors):
                    self.assertEqual(self.agy.main(), 2)
                failure = {"stop": "Sidecar 已暂停", "disabled": "Sidecar 已暂停",
                           "other": "原会话已归属另一工位", "changed": "已有绑定不匹配"}
                self.assertIn(failure[case], errors.getvalue())
            store = load_native_targets(self.root, installation_path=install) or {}
            self.assertEqual(store.get("S999", {}).get("runtime"), "opencode" if case == "changed" else None)
            self.config.write_bytes(original)
            (target.parent/"STOP").unlink(missing_ok=True)
            (self.root/"data/contact/native-targets.json").unlink(missing_ok=True)

    def test_missing_grant_never_binds(self):
        fake = (self.root / "install.json", {}, SCRIPTS, self.root, {"home_id": "S999", "project_id": "3002"})
        with patch.object(self.agy, "context", return_value=fake), patch.object(self.agy, "register", return_value=(self.config, self.root / "absent.json")), \
             patch.object(paos_contact, "load_native_targets", return_value={}), \
             patch.object(sys, "argv", ["antigravity.py", "--session-id", self.session]), \
             patch.object(self.agy.time, "monotonic", side_effect=[0, 16]), \
             patch.object(self.agy.subprocess, "run") as run:
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors), patch("paos_wakeup.bind_wakeup") as bind:
                self.assertEqual(self.agy.main(), 2)
                self.assertIn("Antigravity", errors.getvalue())
                bind.assert_not_called()
            run.assert_not_called()

    def test_registration_preserves_peers_and_reuses_project(self):
        args = (self.root, "S999", self.session, SCRIPTS)
        target, runtime = self.agy.register(*args)
        before = self.config.read_bytes()
        peers = json.loads(before)["sidecars"]
        self.assertTrue(peers["other"]["enabled"])
        reg = peers["paoe-wake-s999"]
        self.assertTrue(reg["enabled"])
        project = self.config.parent/"projects"/(reg["projectId"]+".json")
        self.assertEqual(json.loads(project.read_bytes())["sidecar"]["sidecarId"], "paoe-wake-s999")
        self.assertEqual(json.loads(target.read_bytes())["runtime_file"], runtime.as_posix())
        self.agy.register(*args)
        self.assertEqual(before, self.config.read_bytes())
        (target.parent/"STOP").touch()
        with self.assertRaises(ValueError):
            self.agy.register(*args)
        self.assertEqual(before, self.config.read_bytes())

    def test_missing_app_and_wrong_receiver(self):
        self.db.unlink()
        before = self.config.read_bytes()
        with self.assertRaises(ValueError):
            self.agy.register(self.root, "S999", self.session, SCRIPTS)
        self.assertEqual(before, self.config.read_bytes())
        with self.assertRaises(FileNotFoundError):
            self.agy.verify(self.db, self.session)
        self.db.write_text('{"endpoint":"http://127.0.0.1:1","targets":["wrong"],"token":"test"}')
        with self.assertRaises(ValueError):
            self.agy.verify(self.db, self.session)

    def test_conflict_before_registration(self):
        folder = self.config.parent / "sidecars/paoe-wake-s999"
        folder.mkdir(parents=True)
        file = folder / "sidecar.json"
        file.write_text('{"command":"keep"}')
        before = self.config.read_bytes()
        with self.assertRaises(ValueError):
            self.agy.register(self.root, "S999", self.session, SCRIPTS)
        self.assertEqual(before, self.config.read_bytes())
        self.assertFalse((folder / "contact-target.json").exists())

    def test_loopback_listener_and_refused_port(self):
        import socket
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            port = server.getsockname()[1]
            self.db.write_text(json.dumps({"endpoint":f"http://127.0.0.1:{port}",
                                           "targets":[self.session], "token":"fixture"}))
            server.listen()
            self.agy.verify(self.db, self.session)
        with self.assertRaises(OSError):
            self.agy.verify(self.db, self.session)


if __name__ == '__main__':
    unittest.main()
