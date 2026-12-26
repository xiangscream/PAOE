"""PAOE Mint Obsidian plugin: package contract, service lifecycle and real observer."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import inspect
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

CORE = Path(__file__).resolve().parents[1]
PLUGIN = CORE / "obsidian" / "paoe-mint"
SCRIPTS = CORE / "code" / "paoe" / "scripts"
REPO = CORE.parent
sys.path.insert(0, str(SCRIPTS))

from paos_contact import save_native_targets
from paos_content_watch import ContentWatcher, single_watcher
from paos_installation import write_installation_descriptor
from paos_mint import arrange
from paos_todo import read_todo, render_todo
import paos_wake_delivery


class MintPluginContractTests(unittest.TestCase):
    def test_manifest_runtime_and_service_entry(self):
        manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "paoe-mint")
        core = json.loads((PLUGIN.parent / "paoe-core" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], core["version"])
        self.assertEqual(manifest["minAppVersion"], "1.8.0")
        self.assertIs(manifest["isDesktopOnly"], True)
        self.assertTrue(manifest["name"])
        self.assertTrue(manifest["description"])
        runtime = (PLUGIN / "runtime.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(runtime, ["manifest.json", "main.js", "service.py"])
        self.assertNotIn("runtime.txt", runtime)
        self.assertTrue(all(not Path(name).is_absolute() and ".." not in Path(name).parts
                            for name in runtime))
        for name in runtime:
            self.assertTrue((PLUGIN / name).is_file(), name)
        self.assertEqual({p.name for p in PLUGIN.iterdir()},
                         {"manifest.json", "main.js", "runtime.txt", "service.py"})
        service = runpy.run_path(str(PLUGIN / "service.py"))
        self.assertTrue(callable(service["run"]))
        self.assertEqual(list(inspect.signature(service["run"]).parameters),
                         ["installation", "data", "stop", "ready"])

    def test_service_ready_is_called_once_only_after_ready_event(self):
        service = runpy.run_path(str(PLUGIN / "service.py"))
        install = Path("fixture-installation.json")
        data = Path("fixture-data")
        stop = threading.Event()
        calls = []
        seen = {}

        def fake_watch(args, installation, *, stop=None, emit=None):
            seen.update(args=args, installation=installation, stop=stop)
            emit({"event": "subscribed", "roots": []})
            emit({"event": "ready"})
            emit({"event": "ready"})
            return {"ok": True, "event": "stopped"}

        with patch("paos_content_watch_cli.execute_watch", side_effect=fake_watch):
            service["run"](install, data, stop, lambda *a, **k: calls.append((a, k)))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], ((), {}))
        self.assertIs(seen["stop"], stop)
        self.assertEqual(seen["installation"], install)
        self.assertEqual(seen["args"].rules_status, False)
        self.assertEqual(seen["args"].mint_paused_home, [])

        no_ready = []
        def fake_no_ready(args, installation, *, stop=None, emit=None):
            emit({"event": "subscribed", "roots": []})
            return {"ok": True, "event": "stopped"}

        with patch("paos_content_watch_cli.execute_watch", side_effect=fake_no_ready):
            service["run"](install, data, stop, lambda *a, **k: no_ready.append(1))
        self.assertEqual(no_ready, [])

    def test_main_js_uses_only_the_shared_core_protocol(self):
        source = (PLUGIN / "main.js").read_text(encoding="utf-8")
        self.assertIn("this.registerEvent(this.app.workspace.on('paoe:core', accept));", source)
        self.assertIn("this.app.workspace.trigger('paoe:request', accept);", source)
        self.assertIn("api.manage(this, { key: KEY, title: TITLE, description: DESCRIPTION })", source)
        self.assertIn("key: KEY", source)
        self.assertIn("const KEY = 'mint';", source)
        for forbidden in ("setInterval", "setTimeout", "child_process", "api.service(", "require('fs')",
                          "require('path')", "fetch("):
            self.assertNotIn(forbidden, source, forbidden)

    def test_dedicated_js_plugin_tests_pass(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is unavailable for the dedicated Mint JS test")
        test = CORE / "tests" / "test_plugin_mint.mjs"
        result = subprocess.run([node, str(test)], cwd=REPO, capture_output=True, text=True,
                                encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class MintPluginServiceTests(unittest.TestCase):
    HOME_ID = "S032"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.data = self.root / "data"
        self.rooter = self.root / "rooter"
        self.rooter.mkdir()
        (self.root / "numbers.json").write_text("{}", encoding="utf-8")
        self.workflow = self.root / "workflow"
        self.skill = self.root / "skill"
        self.workflow.mkdir()
        self.skill.mkdir()
        catalog = self.rooter / "catalog.md"
        catalog.write_text("tools", encoding="utf-8")
        libraries = self.root / "libraries.json"
        libraries.write_text(json.dumps({
            "schema": "paos-library-roots/v1",
            "workflow_root": str(self.workflow),
            "skill_root": str(self.skill),
            "tool_catalog": str(catalog),
        }), encoding="utf-8")
        self.install = self.root / "installation.json"
        write_installation_descriptor(
            self.install, source_root=str(CORE / "code" / "paoe"),
            data_root=str(self.data), library_roots_config=str(libraries),
            rooter_home=str(self.rooter), agent_numbers_config=str(self.root / "numbers.json"),
        )
        records = self.data / "project-registry" / "projects"
        records.mkdir(parents=True)
        (records / "3002.json").write_text(json.dumps({
            "schema": "paos-project-registry/v1",
            "id": "3002",
            "root_path": str(self.project),
            "homes": [self.HOME_ID],
            "coordinator_home_id": self.HOME_ID,
        }), encoding="utf-8")
        self.home = self.project / "Workstations" / self.HOME_ID
        for home, kind, ident in ((self.home, "project_agent", self.HOME_ID),
                                  (self.rooter, "rooter", "rooter-001")):
            (home / "mailbox").mkdir(parents=True)
            (home / "notices").mkdir()
            (home / "ENTRY.md").write_text("入口\n", encoding="utf-8")
            (home / "TODO.md").write_text(render_todo(
                home_kind=kind, home_id=ident, project_id="3002" if kind == "project_agent" else "",
                objective="原任务", next_action="继续原任务",
                tasks=[dict(id="RUN", title="已有任务", state="doing")],
            ), encoding="utf-8")
        for target in (self.project, self.rooter):
            for name in ("AGENTS.md", "WORK-LEAD.md"):
                shutil.copyfile(REPO / "Project-Template" / name, target / name)
        save_native_targets(self.project, {
            self.HOME_ID: {"runtime": "codex", "session_id": "synthetic-session"},
        }, installation_path=self.install)
        self.home_ref = dict(home_kind="project_agent", home_id=self.HOME_ID, project_id="3002",
                             home_path=str(self.home), project_root=str(self.project))

    def test_original_cli_accepts_plugin_generated_id_and_default_task_source(self):
        result = subprocess.run([
            sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "paos.py"),
            "--installation-file", str(self.install), "--json",
            "mint", "arm", self.HOME_ID, "--task", "RUN",
            "--id", "review-20261226-120000-abcd",
            "--at", "2030-01-01T09:00:00+08:00",
            "--source-ref", "task:RUN",
            "--note", "确认进度",
        ], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        receipt = json.loads(result.stdout)
        self.assertEqual((receipt["ok"], receipt["task_id"], receipt["checkpoint_id"]),
                         (True, "RUN", "review-20261226-120000-abcd"))
        point = read_todo(self.home / "TODO.md")["tasks"][0]["checkpoints"][0]
        self.assertEqual(point["id"], "review-20261226-120000-abcd")
        self.assertEqual(point["at"], "2030-01-01T09:00:00+08:00")
        self.assertEqual(point["source_ref"], "task:RUN")
        self.assertEqual(point["note"], "确认进度")
        self.assertIs(point["armed"], True)
        self.assertIs(point["cancelled"], False)

    def wait_until(self, predicate, timeout=8.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        return False

    def test_idle_observer_does_not_poll_or_wake_and_stop_releases_lock(self):
        wake = Mock(return_value={"accepted": True, "request_id": "synthetic"})
        original_step = ContentWatcher.step
        steps = []
        service = runpy.run_path(str(PLUGIN / "service.py"))
        ready = threading.Event()
        errors = []
        stop = threading.Event()
        patch_setup = patch.object(paos_wake_delivery, "inject", wake)

        def counting_step(watcher):
            steps.append(1)
            return original_step(watcher)

        def target():
            try:
                with patch_setup:
                    service["run"](self.install, self.data, stop, lambda *a, **k: ready.set())
            except BaseException as exc:
                errors.append(exc)

        with patch.object(ContentWatcher, "step", counting_step):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self.assertTrue(ready.wait(10), "service did not emit ready")
            def stop_thread():
                stop.set()
                thread.join(5)
            self.addCleanup(stop_thread)
            self.assertTrue(self.wait_until(lambda: len(steps) >= 1), "observer did not run its startup step")
            # Let startup rules writes settle, then observe a genuinely idle window.
            time.sleep(0.7)
            idle_steps = len(steps)
            time.sleep(0.5)
            self.assertEqual(len(steps), idle_steps, "idle observer kept scanning")
            wake.assert_not_called()
            stop.set()
            thread.join(5)
            self.assertFalse(thread.is_alive(), "stop did not release the observer")
            self.assertEqual(errors, [])
        with single_watcher(self.data):
            pass

    def test_due_checkpoint_wakes_once_and_stop_releases(self):
        wake = Mock(return_value={"accepted": True, "request_id": "synthetic"})
        due = datetime.now(timezone.utc) + timedelta(seconds=1.0)
        arrange(self.home_ref, "RUN", ident="DUE", at=due.isoformat(), source="Works/original.md")
        service = runpy.run_path(str(PLUGIN / "service.py"))
        ready = threading.Event()
        errors = []
        stop = threading.Event()

        def target():
            try:
                with patch.object(paos_wake_delivery, "inject", wake):
                    service["run"](self.install, self.data, stop, lambda *a, **k: ready.set())
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        def stop_thread():
            stop.set()
            thread.join(5)
        self.addCleanup(stop_thread)
        self.assertTrue(ready.wait(10), "service did not emit ready")
        self.assertTrue(self.wait_until(lambda: wake.call_count >= 1, timeout=8),
                        "due checkpoint did not wake")
        time.sleep(0.4)
        self.assertEqual(wake.call_count, 1)
        kwargs = wake.call_args.kwargs
        self.assertIn("DUE", kwargs["message"])
        self.assertIn("RUN", kwargs["message"])
        stop.set()
        thread.join(5)
        self.assertFalse(thread.is_alive(), "stop did not release the observer")
        self.assertEqual(errors, [])
        with single_watcher(self.data):
            pass


if __name__ == "__main__":
    unittest.main()
