"""A real local installer, private vault and CLI. Fake only the remote HTTPS reply."""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import test_workspace

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "code/paoe/scripts"
DOT = ROOT / "obsidian/paoe-dot"


@unittest.skipUnless(os.name == "nt", "Uses native Windows events")
class DotBridge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.install = self.root / "profile" / "installation.json"
        self.queue = self.root / "未发 队列"
        self.cli = test_workspace.Workspace.cli.__get__(self)
        self.old_path = sys.path[:]
        self.addCleanup(setattr, sys, "path", self.old_path)
        sys.path.insert(0, str(DOT))
        self.cli("install", "workspace", self.root / "Work")
        self.data = self.root / "Work/Data"
        self.info = dict(staff="S003", project="1001", queue=str(self.queue))
        file = self.data / "runtime/plugins/dot-profile.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(self.info), encoding="utf-8")

    def test_no_task_needed_and_two_messages_under_one_subject(self):
        from connection import paos
        from outbox import send_pending
        from orders import receive_batch

        self.cli(
            "project",
            "register",
            "1001",
            "--root",
            self.root / "Work/Projects",
            "--coordinator",
            "S001",
            "--home",
            "S003",
        )
        for who in ("S001", "S003"):
            self.cli("workstation", "init", "1001", who)
        self.cli("wake", "bind", "1001", "S003", "--driver", "dot", "--native-session-id", "S003")

        def send(mid, text):
            return self.cli(
                "agent",
                "send",
                "1001",
                "--to",
                "S003",
                "--sender-kind",
                "agent",
                "--sender-id",
                "S001",
                "--subject",
                "同一个主题",
                "--body",
                text,
                "--message-id",
                mid,
                "--remind",
            )

        send("first-message", "登录阻塞")
        send("second-message", "已经完成")
        send("second-message", "已经完成")
        delivered = []

        def cloud(route, request):
            self.assertEqual(route, "/relay/sync")
            delivered.append(request)
            return dict(id=request["id"], phase="notified")

        self.assertTrue((self.queue / "relay.sqlite").is_file())
        with closing(sqlite3.connect(self.queue / "relay.sqlite")) as db:
            self.assertFalse(send_pending(db, cloud))
            self.assertFalse(send_pending(db, cloud))
            self.assertEqual(db.execute("SELECT count(body) FROM outbox").fetchone()[0], 0)
        self.assertEqual([r["id"] for r in delivered], ["first-message", "second-message"])
        self.assertIn("登录阻塞", delivered[0]["body"])
        self.assertIn("已经完成", delivered[1]["body"])

        original = "dot-order-" + "a" * 32
        report = []

        def api(path, body):
            if path == "/relay/orders":
                return {
                    "orders": [
                        dict(
                            id=original,
                            title="请续接",
                            body="从原件接起",
                            links=[],
                            project="auto",
                            recipient="S001",
                            delivery="pending",
                        )
                    ]
                }
            report.append(body)
            return dict(ok=True)

        with patch.dict(os.environ, PAOS_INSTALLATION_FILE=str(self.install)):
            receive_batch(paos, api, "S003", "1001")
            receive_batch(paos, api, "S003", "1001")
        self.assertEqual([row["delivery"] for row in report], ["delivered", "delivered"])
        status = self.cli("mail", "status", "1001", original)
        self.assertEqual(len(status["deliveries"]), 1)
        self.assertEqual(status["deliveries"][0]["recipient_agent_id"], "S001")

    def test_outbox_waits_for_actual_enqueue_and_shutdown(self):
        from outbox import enqueue
        from service import exchange

        stop, ready, received = threading.Event(), threading.Event(), threading.Event()
        messages = []

        def remote(path, body):
            if path == "/relay/orders":
                return {"orders": []}
            messages.append(body["body"])
            received.set()
            return dict(id=body["id"], phase="notified")

        worker = threading.Thread(
            target=exchange, args=(self.info, remote, None, stop, ready.set), daemon=True
        )
        worker.start()
        try:
            self.assertTrue(ready.wait(5))
            enqueue(self.queue, "one-msg", "S001", "1001", "", "唤醒一次")
            self.assertTrue(received.wait(5))
        finally:
            stop.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(messages, ["唤醒一次"])


@unittest.skipUnless(os.name == "nt", "Uses native Windows events")
class WorkerTests(unittest.TestCase):
    def test_one_owner_handles_start_resume_and_stop(self):
        from paos_plugin_worker import Worker
        from paos_installation import write_installation_descriptor

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "测试 库"
            plugins = root / ".obsidian/plugins"
            data = Path(td) / "Data"
            data.mkdir()
            config = data / "installation.json"
            write_installation_descriptor(
                config,
                source_root=str(plugins / "paoe-core/Core/code/paoe"),
                system_root=str(root),
                data_root=str(data),
                library_roots_config=str(data / "roots.json"),
            )
            entry = plugins / "paoe-mint/service.py"
            entry.parent.mkdir(parents=True)
            entry.write_text(
                "def run(installation,data,stop,ready):\n    ready()\n    stop.wait()\n    (data/'closed').touch()\n",
                encoding="utf-8",
            )
            owner = Worker(config, "mint")
            self.assertFalse(owner.status()["running"])
            self.assertFalse(owner.record.exists())
            try:
                first = owner.start()
                self.assertTrue(first["running"])
                self.assertEqual(owner.start()["pid"], first["pid"])
                self.assertEqual(owner.status(), first)
            finally:
                self.assertFalse(owner.stop()["running"])
            self.assertTrue((data / "closed").is_file())
            self.assertFalse(owner.status()["running"])
