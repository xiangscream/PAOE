"""Daily-path regressions for MintRunner.step after its readability refactor."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "code" / "paoe" / "scripts"))
sys.path.insert(0, str(CORE / "tests"))

import test_history_archive as fixtures
from paos_data_paths import contact_store_path
from paos_mint import MintRunner, arrange
from paos_mint_closeout import observer_snapshot
from paos_presence import report_bound
from paos_todo import read_todo, render, write_todo


class MintStepRegressionTests(unittest.TestCase):
    HOME = "3002-s002"

    def setUp(self):
        self.f = fixtures.HistoryArchiveTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.root.joinpath("numbers.json").write_text("{}", encoding="utf-8")
        self.path = self.f.vault / "Workstations" / self.HOME
        self.home = dict(home_kind="project_agent", home_id=self.HOME, project_id="3002",
                         home_path=str(self.path), project_root=str(self.f.vault))
        self.now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.wake = Mock(return_value={"accepted": True, "request_id": "synthetic"})
        self.put([dict(id="RUN", title="Real responsibility", state="doing")])

    def put(self, tasks):
        doc = read_todo(self.path / "TODO.md")
        doc["tasks"] = tasks
        write_todo(self.path / "TODO.md", render(doc))

    def point(self, ident="DUE", at=None):
        arrange(self.home, "RUN", ident=ident, at=(at or self.now).isoformat(),
                on="manual", source="Works/original.md")

    def runner(self):
        return MintRunner(self.f.install, wake=self.wake)

    def test_delivered_checkpoint_is_recorded_once(self):
        self.point()
        runner = self.runner()
        rows = runner.step(self.now)
        self.assertEqual([row["status"] for row in rows], ["submitted"])
        self.wake.assert_called_once()
        self.assertEqual(read_todo(self.path / "TODO.md")["tasks"][0]["state"], "doing")
        self.assertEqual(runner.step(self.now + timedelta(minutes=1)), [])
        self.assertEqual(self.runner().step(self.now + timedelta(minutes=2)), [])
        self.wake.assert_called_once()

    def test_alarm_waits_until_due_before_waking_once(self):
        due = self.now + timedelta(minutes=5)
        self.point(at=due)
        runner = self.runner()
        self.assertEqual(runner.step(self.now, monotonic=100), [])
        self.wake.assert_not_called()
        self.assertAlmostEqual(runner.next_tick, 100 + (due - self.now).total_seconds())
        self.assertEqual(runner.step(due - timedelta(seconds=1)), [])
        self.wake.assert_not_called()
        rows = runner.step(due)
        self.assertEqual([row["status"] for row in rows], ["submitted"])
        self.wake.assert_called_once()

    def test_active_turn_submits_due_point_once_even_without_sleep_report(self):
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.HOME: {"runtime": "codex", "session_id": "session-one"}}),
                         encoding="utf-8")
        turn = report_bound(self.f.install, self.f.data, self.home, "session-one", "active")
        self.point()
        runner = self.runner()
        self.assertEqual([row["status"] for row in runner.step(self.now)], ["submitted"])
        self.wake.assert_called_once()
        self.assertIn("DUE", self.wake.call_args.args[2])
        # A stale active marker and a late sleep event must not replay this point.
        self.assertEqual(runner.step(self.now + timedelta(minutes=1)), [])
        report_bound(self.f.install, self.f.data, self.home, "session-one", "sleeping",
                     generation=turn["generation"])
        # The doing task has its own on-sleep continuation, distinct from DUE.
        resumed = runner.step(self.now + timedelta(minutes=2))
        self.assertEqual([json.loads(r['checkpoint_id'])[:3] for r in resumed],
                         [['sleep', 'session-one', 'RUN']])
        self.assertEqual(self.wake.call_count, 2)
        self.assertNotIn('DUE', self.wake.call_args.args[2])

    def test_original_checkpoint_id_is_not_resubmitted_by_recheck_or_restart(self):
        self.point()
        runner = self.runner()
        self.assertEqual([row["status"] for row in runner.step(self.now)], ["submitted"])
        self.wake.assert_called_once()
        self.assertEqual(runner.step(self.now + timedelta(minutes=1), request_id="RECHECK"), [])
        self.assertEqual(self.runner().step(self.now + timedelta(minutes=2), request_id="RECHECK-2"), [])
        self.wake.assert_called_once()

    def test_idle_step_stays_quiet(self):
        self.put([dict(id="RUN", title="No timer", state="doing")])
        before = read_todo(self.path / "TODO.md")
        runner = self.runner()
        self.assertEqual(runner.step(self.now, monotonic=10), [])
        self.wake.assert_not_called()
        self.assertIsNone(runner.next_tick)
        self.assertEqual(read_todo(self.path / "TODO.md"), before)

    def test_one_changed_home_refreshes_only_that_home(self):
        runner = self.runner()
        runner.refresh()
        other_doc = runner.docs["3002-s001"]
        todo = self.path / "TODO.md"
        todo.write_text(todo.read_text(encoding="utf8").replace("Real responsibility", "Changed title"),
                        encoding="utf8")
        with patch("paos_mint_closeout.observer_snapshot", wraps=observer_snapshot) as snapshot, \
                patch("paos_mint.registered_homes", side_effect=AssertionError("full inventory scan")):
            runner.changed(todo)
            runner.refresh()
        self.assertEqual([call.args[1]["home_id"] for call in snapshot.call_args_list], [self.HOME])
        self.assertIs(runner.docs["3002-s001"], other_doc)
        self.assertEqual(runner.docs[self.HOME]["tasks"][0]["title"], "Changed title")


if __name__ == "__main__":
    unittest.main()
