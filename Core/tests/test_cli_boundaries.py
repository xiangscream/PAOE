"""Exercise the public command boundary against real temporary workstations."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import test_headless

SCRIPTS = Path(__file__).resolve().parents[1] / "code/paoe/scripts"
sys.path.insert(0, str(SCRIPTS))
import check_architecture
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
