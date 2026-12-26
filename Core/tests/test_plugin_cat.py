"""Offline checks for the PAOE independent CAT plugin and service."""
from __future__ import annotations

import importlib.util
import inspect
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "Core" / "obsidian" / "paoe-cat"
JS_TEST = Path(__file__).resolve().with_name("test_plugin_cat_ui.cjs")
sys.dont_write_bytecode = True


def load_service():
    plugin_text = str(PLUGIN)
    if plugin_text not in sys.path:
        sys.path.insert(0, plugin_text)
    spec = importlib.util.spec_from_file_location("paoe_cat_service_under_test", PLUGIN / "service.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SERVICE = load_service()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def http_json(port: int, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


class PluginStructureTests(unittest.TestCase):
    def test_manifest_runtime_and_sources(self):
        manifest = json.loads((PLUGIN / "manifest.json").read_text("utf-8"))
        self.assertEqual(manifest["id"], "paoe-cat")
        core = json.loads((PLUGIN.parent / "paoe-core" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], core["version"])
        self.assertEqual(manifest["minAppVersion"], "1.8.0")
        self.assertTrue(manifest["isDesktopOnly"])
        self.assertTrue(manifest["name"])
        self.assertTrue(manifest["description"])

        runtime = [line for line in (PLUGIN / "runtime.txt").read_text("utf-8").splitlines() if line]
        self.assertEqual(len(runtime), len(set(runtime)))
        self.assertIn("main.js", runtime)
        self.assertIn("manifest.json", runtime)
        self.assertIn("service.py", runtime)
        self.assertNotIn("runtime.txt", runtime)
        self.assertNotIn("README.md", runtime)
        self.assertNotIn("roundtable/README.md", runtime)
        for name in runtime:
            target = PLUGIN / name
            self.assertTrue(target.is_file(), name)
            self.assertNotIn("..", Path(name).parts)
        for path in (PLUGIN / "roundtable").glob("*.py"):
            self.assertIn(f"roundtable/{path.name}", runtime)
        self.assertEqual(
            sorted(path.name for path in PLUGIN.rglob("*.py")),
            sorted(["service.py"] + [path.name for path in (PLUGIN / "roundtable").glob("*.py")]),
        )
        self.assertFalse(list(PLUGIN.rglob("__pycache__")))
        self.assertFalse(list(PLUGIN.rglob("*.pyc")))
        # Local data must never live in the plugin directory.
        self.assertEqual(
            sorted(path.name for path in PLUGIN.iterdir()),
            sorted([
                "README.md",
                "main.js",
                "manifest.json",
                "roundtable",
                "runtime.txt",
                "service.py",
            ]),
        )
        self.assertTrue((PLUGIN / "roundtable" / "README.md").is_file())
        readme = (PLUGIN / "README.md").read_text("utf-8")
        self.assertIn("d3a65b8", readme)
        self.assertIn("xiangscream", readme)

    def test_javascript_contract_is_host_managed_and_explicit(self):
        text = (PLUGIN / "main.js").read_text("utf-8")
        self.assertIn("require('obsidian')", text)
        for forbidden in ("require('fs')", "require('path')", "require('electron')", "setInterval(", "setTimeout("):
            self.assertNotIn(forbidden, text)
        self.assertNotIn("api.service", text)
        self.assertIn("this.app.workspace.on('paoe:core'", text)
        self.assertIn("this.app.workspace.trigger('paoe:request'", text)
        self.assertIn("api.manage(this", text)
        self.assertIn("'--no-notify'", text)
        self.assertIn("'--notify'", text)
        self.assertIn("cat", text)
        self.assertNotIn("C:" + "/Users", text)
        self.assertNotIn("C:" + "\\Users", text)

    def test_service_signature_and_paths(self):
        signature = inspect.signature(SERVICE.run)
        self.assertEqual(list(signature.parameters), ["installation", "data", "stop", "ready"])
        serve_signature = inspect.signature(SERVICE._serve)
        self.assertEqual(serve_signature.parameters["port"].default, 8870)
        self.assertEqual(serve_signature.parameters["host"].default, "127.0.0.1")
        source = (PLUGIN / "service.py").read_text("utf-8")
        self.assertIn("build_service", source)
        self.assertIn("build_server", source)
        self.assertNotIn("C:" + "/Users", source)
        self.assertNotIn("C:" + "\\Users", source)


class CatServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.temp.name)
        self.installation = self.root / "installation.json"
        self.installation.write_text("{}", encoding="utf-8")
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.fake_py = self.bin_dir / "fake_paos.py"
        self.fake_py.write_text(
            "\n".join([
                "import json, sys",
                "from pathlib import Path",
                "args = sys.argv[1:]",
                "with Path(__file__).with_name('cli-calls.log').open('a', encoding='utf-8') as log:",
                "    log.write(json.dumps(args, ensure_ascii=False) + '\\n')",
                "clean = [item for item in args if item != '--json']",
                "if clean[:2] == ['agent', 'resolve']:",
                "    home = clean[2] if len(clean) > 2 else ''",
                "    if home == 'S040':",
                "        print(json.dumps({'ok': True, 'home_id': 'S040', 'staff_number': 'S040', 'project_id': '3002', 'home_kind': 'project_agent'}))",
                "        raise SystemExit(0)",
                "    print(json.dumps({'ok': False, 'error': {'code': 'attention_recipient_home_not_registered', 'message': 'not registered'}}))",
                "    raise SystemExit(1)",
                "print(json.dumps({'ok': False, 'error': {'code': 'unexpected', 'message': 'unexpected call'}}))",
                "raise SystemExit(2)",
                "",
            ]),
            encoding="utf-8",
        )
        self.fake_cmd = self.bin_dir / "paos.cmd"
        self.fake_cmd.write_text(
            f'@echo off\r\n"{sys.executable}" "{self.fake_py}" %*\r\n',
            encoding="utf-8",
        )
        self.data = self.root / "data"
        self.port = free_port()
        self.assertNotEqual(self.port, 8870)

    def tearDown(self):
        self.temp.cleanup()

    def start(self, port: int | None = None):
        stop = threading.Event()
        ready_calls: list[dict] = []
        ready = threading.Event()
        errors: list[BaseException] = []

        def mark_ready(**kwargs):
            ready_calls.append(kwargs)
            ready.set()

        def target():
            try:
                SERVICE._serve(
                    self.installation,
                    self.data,
                    stop,
                    mark_ready,
                    port=port if port is not None else self.port,
                )
            except BaseException as error:  # pragma: no cover - asserted in tests
                errors.append(error)
                ready.set()

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(10), "service did not become ready")
        self.assertFalse(errors, errors)
        return stop, thread, ready_calls, errors

    def stop(self, stop, thread, errors):
        stop.set()
        thread.join(10)
        self.assertFalse(thread.is_alive(), "service did not stop")
        self.assertFalse(errors, errors)

    def test_existing_desktop_rooms_are_opened_in_place(self):
        """A plugin upgrade must reopen the desktop archive, not start a second history."""
        previous = self.data / "runtime" / "cat" / "roundtable"
        desktop = SERVICE.build_service(previous, "")
        desktop.create_room({"id": "room-original", "title": "接替旧服务"})
        stop, thread, _, errors = self.start()
        try:
            status, result = http_json(self.port, "GET", "/api/rooms")
            self.assertEqual(status, 200)
            self.assertEqual([room["id"] for room in result["rooms"]], ["room-original"])
            self.assertFalse((self.data / "cat").exists())
        finally:
            self.stop(stop, thread, errors)

    def test_start_stop_restart_history_and_no_duplicate_port(self):
        stop, thread, ready_calls, errors = self.start()
        try:
            expected = f"http://127.0.0.1:{self.port}"
            self.assertEqual(ready_calls, [{"endpoint": expected}])
            self.assertTrue((self.data / "runtime" / "cat" / "roundtable" / "rooms").is_dir())
            status, health = http_json(self.port, "GET", "/health")
            self.assertEqual(status, 200)
            self.assertEqual(health, {"ok": True, "service": "roundtable"})

            status, created = http_json(self.port, "POST", "/api/rooms", {
                "title": "重启后保留的合成老房间",
                "created_by": "human",
            })
            self.assertEqual(status, 201)
            room_id = created["room"]["id"]

            status, joined = http_json(self.port, "POST", f"/api/rooms/{room_id}/members", {
                "home_id": "S040",
                "label": "合成成员",
            })
            self.assertEqual(status, 201)
            self.assertEqual(joined["member"]["home_id"], "S040")
            calls_log = self.bin_dir / "cli-calls.log"
            self.assertTrue(calls_log.is_file())
            calls = [json.loads(line) for line in calls_log.read_text("utf-8").splitlines()]
            self.assertIn(["--json", "agent", "resolve", "S040"], calls)

            status, posted = http_json(self.port, "POST", f"/api/rooms/{room_id}/messages", {
                "message_id": "msg-old-1",
                "sender_id": "S040",
                "body": "旧历史消息",
                "notify": False,
            })
            self.assertEqual(status, 201)
            self.assertTrue(posted["accepted"])
            self.assertEqual(posted["dispatch"], "skipped")

            status, listed = http_json(self.port, "GET", "/api/rooms")
            self.assertEqual(status, 200)
            self.assertEqual([room["id"] for room in listed["rooms"]], [room_id])

            # A second listener on the same port must fail before ready().
            duplicate_stop = threading.Event()
            duplicate_ready: list[dict] = []
            duplicate_errors: list[BaseException] = []

            def second():
                try:
                    SERVICE._serve(
                        self.installation,
                        self.data,
                        duplicate_stop,
                        lambda **kwargs: duplicate_ready.append(kwargs),
                        port=self.port,
                    )
                except BaseException as error:
                    duplicate_errors.append(error)

            duplicate = threading.Thread(target=second, daemon=True)
            duplicate.start()
            duplicate.join(5)
            if duplicate.is_alive():
                duplicate_stop.set()
                duplicate.join(5)
                self.fail("second service unexpectedly kept serving the same port")
            self.assertEqual(len(duplicate_errors), 1)
            self.assertIsInstance(duplicate_errors[0], OSError)
            self.assertEqual(duplicate_ready, [])
            self.assertEqual(ready_calls, [{"endpoint": expected}])

            status, health = http_json(self.port, "GET", "/health")
            self.assertEqual(status, 200)
        finally:
            self.stop(stop, thread, errors)

        # The listener released its port and the history file is under data/runtime/cat/roundtable.
        self.assertTrue((self.data / "runtime" / "cat" / "roundtable" / "rooms" / f"{room_id}.json").is_file())
        with self.assertRaises(OSError):
            http_json(self.port, "GET", "/health")

        # Restart on the same port and read the old room and its history.
        stop2, thread2, ready2, errors2 = self.start()
        try:
            self.assertEqual(ready2, [{"endpoint": expected}])
            status, listed = http_json(self.port, "GET", "/api/rooms")
            self.assertEqual(status, 200)
            self.assertEqual(listed["rooms"][0]["id"], room_id)
            self.assertEqual(listed["rooms"][0]["title"], "重启后保留的合成老房间")
            status, read = http_json(self.port, "GET", f"/api/rooms/{room_id}/messages?after=0")
            self.assertEqual(status, 200)
            self.assertEqual([message["id"] for message in read["messages"]], ["msg-old-1"])
            self.assertEqual(read["messages"][0]["body"], "旧历史消息")
            self.assertEqual(read["messages"][0]["sender_id"], "S040")

            status, posted = http_json(self.port, "POST", f"/api/rooms/{room_id}/messages", {
                "message_id": "msg-new-2",
                "sender_id": "S040",
                "body": "重启后的新消息",
                "notify": False,
            })
            self.assertEqual(status, 201)
            status, read = http_json(self.port, "GET", f"/api/rooms/{room_id}/messages?after=0")
            self.assertEqual([message["id"] for message in read["messages"]], ["msg-old-1", "msg-new-2"])
        finally:
            self.stop(stop2, thread2, errors2)

        # Port is reusable after a graceful stop.
        stop3, thread3, ready3, errors3 = self.start()
        try:
            self.assertEqual(ready3, [{"endpoint": expected}])
            self.assertEqual(http_json(self.port, "GET", "/health")[0], 200)
        finally:
            self.stop(stop3, thread3, errors3)

    def test_ready_is_once_and_stop_releases_quickly(self):
        stop, thread, ready_calls, errors = self.start()
        try:
            deadline = time.monotonic() + 5
            while len(ready_calls) < 1 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(ready_calls), 1)
        finally:
            started = time.monotonic()
            self.stop(stop, thread, errors)
            self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(len(ready_calls), 1)


class JsUiTests(unittest.TestCase):
    def test_node_ui_test_when_node_is_available(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not on PATH")
        completed = subprocess.run(
            [node, str(JS_TEST)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()
