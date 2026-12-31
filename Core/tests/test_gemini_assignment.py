"""Verify the assignment receipt separately from delivery, read state and human activity."""

import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_gemini_desktop as fixture
from paos_mint import MintRunner
from paos_wake_delivery import read_reminder


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.DesktopTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.route()
        self.rid = self.case.marker[3:]
        self.start = "PAOE 已接单\n^gd-start-" + self.rid
        self.assertIn(self.start, self.case.calls[0])
        effect = patch("paos_wake_delivery.inject", return_value={"accepted": True})
        self.send = effect.start()
        self.addCleanup(effect.stop)

    def original(self):
        return read_reminder(self.case.f.data, self.case.who, "mail:t6-test-letter")

    def test_start_then_result(self):
        c = self.case
        original = self.original()
        c.edit(self.start)
        submitted = self.original()
        first = submitted.pop("assignment_ack_at")
        self.assertIsNotNone(datetime.fromisoformat(first).tzinfo)
        self.assertEqual(submitted, original)
        c.edit(self.start)
        MintRunner(c.f.install).step()
        self.send.assert_not_called()
        view = c.f.call("wake", "status", "3002", c.who, "--request-id", self.rid)[1]
        row = view["recent_deliveries"][0]
        self.assertEqual(row["assignment_ack_at"], first)
        self.assertEqual(row["acknowledgements"][0]["state"], "unread")
        self.assertNotIn("last_input_at", row)
        for _ in range(2):
            c.edit(self.start + "\n\n" + c.block)
        self.send.assert_called_once()
        self.assertEqual(self.original()["assignment_ack_at"], first)

    def test_closed_or_coalesced_cannot_backdate(self):
        self.case.edit(self.start + "\n\n" + self.case.block)
        self.case.edit(self.start)
        self.assertNotIn("assignment_ack_at", self.original())
        self.send.assert_called_once()

    def test_reject_incomplete_wrong_paused_stopped_rebound(self):
        c = self.case
        for content in [
            self.start.splitlines()[1],
            self.start + "extra",
            self.start.replace(self.rid, "a" * 32),
        ]:
            c.edit(content)
        c.runner.paused = {c.who}
        c.edit(self.start)
        c.runner.paused.clear()
        flag = Path(c.target["stop_file"])
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
        c.edit(self.start)
        flag.unlink()
        c.store.write_text(
            c.store.read_text(encoding="utf8").replace("original", "another"), encoding="utf8"
        )
        c.edit(self.start)
        self.assertNotIn("assignment_ack_at", self.original())
        self.send.assert_not_called()
