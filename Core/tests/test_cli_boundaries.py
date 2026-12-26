"""Exercise the public command boundary against real temporary workstations."""
import json
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import unittest
from pathlib import Path
from unittest.mock import patch

import test_headless

SCRIPTS = Path(__file__).resolve().parents[1] / "code/paoe/scripts"
sys.path.insert(0, str(SCRIPTS))
import check_architecture
from paos_contact import save_native_targets
from paos_cli_io import CliError, text_arg, todo_text_arg


class CommandBoundaryTests(unittest.TestCase):
    def test_local_handlers_keep_the_no_project_http_contract(self):
        names = tuple(path.name for path in SCRIPTS.glob("paos_cli_*.py"))
        with patch.object(check_architecture, "LOCAL_ENTRY_POINTS", names):
            self.assertEqual(check_architecture.problems(), [])

    def test_todo_file_preserves_line_endings_ordinary_input_trims(self):
        path = self.fixture.root / "draft.md"
        path.write_bytes("  原件\r\n第二行 \r\n".encode())
        self.assertEqual(text_arg("@" + str(path), "body"), "原件\n第二行")
        self.assertEqual(todo_text_arg("@" + str(path), "TODO"), "  原件\r\n第二行 \r\n")
        for parse in (text_arg, todo_text_arg):
            self.assertEqual(parse("@@literal", "body"), "@literal")
            with self.assertRaises(CliError):
                parse("  ", "body", required=True)

    def setUp(self):
        self.fixture = test_headless.HeadlessTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_send_spellings_keep_their_own_reminder_defaults(self):
        """Exercise persistence and replay. The reminder boundary is replaced."""
        for command, flags, expected in [
            ("mail", [], 0), ("agent", [], 1), ("agent", ["--silent"], 0),
            ("attention", [], 0), ("attention", ["--activate"], 1),
        ]:
            mid = "trial-" + command + "".join(flags)
            who = "3002-s002"
            args = (command, "send", "3002", "--to", who, "--subject", "原件",
                    "--body", "保留原文", "--message-id", mid, *flags)
            with self.subTest(command=command, flags=flags), patch(
                "paos_cli_wake._remind_via_native", return_value={"agent_id": who, "accepted": True}
            ) as wake:
                self.fixture.call(*args)
                self.fixture.call(*args)
                self.assertEqual(wake.call_count, expected)
                letter = self.fixture.call("mail", "read", "3002", who, mid)[1]
                self.assertIn("保留原文", letter["markdown"])
                self.assertFalse(letter["notice"]["claimed"])

    def test_native_request_count_when_receipt_is_lost_or_stopped(self):
        """Count HTTP submissions, not merely recorded reminders or mock calls."""
        posts = []

        class Receiver(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def answer(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"data": data}).encode())

            def do_GET(self):
                if self.path == "/api/session/active":
                    self.answer({})
                elif self.path == "/api/session/ses_trial":
                    self.answer({"id": "ses_trial", "location": {"directory": "fixture"}})
                else:
                    self.send_error(404)

            def do_POST(self):
                item = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                posts.append((self.path, item))
                if len(posts) == 2:
                    # The receiver got the message but the sender never got a receipt.
                    self.close_connection = True
                    return
                self.answer({"id": item["id"], "sessionID": "ses_trial",
                             "type": "user", "delivery": "queue"})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(server.server_close)
        worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        f = self.fixture
        address = "3002-s002"
        auth, stop = f.root / "auth.json", f.root / "STOP"
        auth.write_text('{"password":"fixture"}', encoding="utf8")
        target = dict(runtime="opencode", api_version=2, session_id="ses_trial",
                      base_url=f"http://127.0.0.1:{server.server_port}",
                      auth_file=str(auth), stop_file=str(stop))
        save_native_targets(f.vault, {address: target}, installation_path=f.install)
        cli = [sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "paos.py"),
               "--installation-file", str(f.install), "--json"]
        for mid, accepted, count in [("first", True, 1), ("lost", None, 2), ("stopped", False, 2)]:
            if mid == "stopped":
                stop.touch()
            args = [*cli, "agent", "send", "3002", "--to", address, "--message-id", mid,
                    "--body", "Only in mailbox", "--subject", "Example", "--remind"]
            for attempt in range(2):
                result = subprocess.run(args, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                receipt = json.loads(result.stdout)
                if attempt == 0:
                    self.assertIs(receipt["reminders"][0]["accepted"], accepted)
                else:
                    self.assertEqual(receipt["home_deliveries"], [])
                self.assertEqual(len(posts), count)
            letter = f.call("mail", "read", "3002", address, mid)[1]
            self.assertIn("Only in mailbox", letter["markdown"])
        for path, item in posts:
            self.assertEqual(path, "/api/session/ses_trial/prompt")
            self.assertNotIn("Only in mailbox", item["text"])
