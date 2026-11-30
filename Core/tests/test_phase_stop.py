"""Stop decisions must not confuse free text, task waits and room presence."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/personal-agent-os/scripts"))
from paos_phase_stop import executable_tasks, on_stop
from paos_todo import parse_todo, render_todo


class PhaseStopTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.home = self.base / "S010"
        self.home.mkdir()
        self.ref = dict(home_path=str(self.home), home_id="S010")
        self.writes = []
        owner = self
        class Client:
            def request(self, method, path, body=None):
                owner.writes.append((method, path, body))
                return {"rooms": [dict(id="one", status="open", presence="online")]} if method == "GET" else {}
        self.client = Client()

    def todo(self, tasks=None, waiting="", inflight=""):
        (self.home / "TODO.md").write_text(render_todo(
            home_kind="project_agent", home_id="S010", project_id="3002", objective="Current",
            next_action="Continue current", waiting=waiting, inflight=inflight, context_refs=["task:T1"],
            tasks=tasks if tasks is not None else [dict(id="T1", title="Main", state="doing")]), encoding="utf-8")

    def stop(self, **args):
        return on_stop(self.base / "Data", self.ref, staff="S010", event=args.pop("event", "native-1"),
                       task_id="", interrupted=False, reentry=args.pop("reentry", False),
                       waiting_human=False, client=self.client, **args)

    def test_common_stop_never_continues_or_changes_cat(self):
        self.todo()
        before = (self.home / 'TODO.md').read_bytes()
        for event, reentry in [('native-1', False), ('native-1', True), ('native-2', False)]:
            result = self.stop(event=event, reentry=reentry)
            self.assertEqual((result['action'], result['reason']), ('stop', 'automatic_continuation_retired'))
            self.assertEqual(result['rooms_offline'], [])
            self.assertFalse(result['presence_checked'])
        self.assertEqual(self.writes, [])
        self.assertEqual((self.home / 'TODO.md').read_bytes(), before)
        self.assertFalse((self.base / 'Data').exists())

    def test_shared_eligibility_still_skips_waiting_to_independent_task(self):
        self.todo([dict(id="T1", title="Main", state="doing"), dict(id="T2", title="Independent", state="todo")],
                  waiting="Waiting for original author")
        todo = parse_todo((self.home / 'TODO.md').read_text(encoding='utf-8'))
        self.assertEqual([t['id'] for t in executable_tasks(todo)], ['T2'])

    def test_empty_event_is_still_rejected(self):
        with self.assertRaises(ValueError):
            self.stop(event='')


if __name__ == "__main__":
    unittest.main()
