"""Isolated reconciliation of reviewed Codex seats with current Home records."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
import codex_login_check as login


class LoginCheck(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.descriptor = dict(configured=True, data_root=str(root))
        self.home = dict(home_id="S001", project_id="3001", project_root=str(root))
        self.stop = root / "STOP"
        self.runtime = root / "receiver.json"
        self.expected = dict(project="3001", session="one", status="在队。",
                             runtime=str(self.runtime), stop=str(self.stop))
        self.target = dict(stop_file=str(self.stop), session_id="one",
                           extension=dict(receiver_runtime_file=str(self.runtime)))
        self.team = root / "TEAM.md"
        self.team.write_text("## 当前成员\n### S001\n- Harness：Codex。\n- 成员状态：在队。\n",
                             encoding="utf-8")

    def view(self):
        with patch.object(login, "registered_target", return_value=(self.home, self.target)):
            return login.inspect_owner(self.descriptor, "S001", self.expected)

    def test_missing_no_creation_and_stop(self):
        self.assertEqual(self.view(), "runtime_file_missing")
        self.stop.touch()
        self.assertEqual(self.view(), "stopped")
        self.assertFalse(self.runtime.exists())

    def test_handover_and_rebind_block(self):
        self.team.write_text("## 已交接成员\n### S001\n- Harness：Codex。\n", encoding="utf-8")
        self.assertEqual(self.view(), "membership_changed")
        self.target["stop_file"] += ".other"
        self.assertEqual(self.view(), "binding_changed")

    def test_transport_and_local_state_are_independent(self):
        for problem in (FileNotFoundError(), ValueError("stale"), None):
            with (patch.object(login, "desktop_scope", return_value="test"),
                  patch.object(login, "current_pipe", side_effect=problem),
                  patch.object(login, "inspect_owner", side_effect=[ValueError(), "prepared"])):
                result = login.check(self.descriptor, {"unknown": {}, "S001": self.expected})
                self.assertEqual(result["desktop"] == "verified", problem is None)
                self.assertEqual(result["receivers"], {"unknown": "unverified:ValueError", "S001": "prepared"})
