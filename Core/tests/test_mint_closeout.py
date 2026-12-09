"""TODO completion through public commands and the resident observer."""

from hashlib import sha256
import unittest
from unittest.mock import Mock, patch

import test_default_completion_cleanup as mail_fixture
import test_phase_stage as stage_fixture
from paos_mint import MintRunner
from paos_presence import report
from paos_stage import render
from paos_todo import read_todo


class MintCloseoutTests(unittest.TestCase):
    def setUp(self):
        self.f = stage_fixture.StageCliTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.wake = Mock(return_value={"accepted": True, "state": "accepted"})
        self.runner = MintRunner(self.f.install, wake=self.wake)
        self.session = patch("paos_presence.bound_target", return_value={"session_id": "original"})
        self.session.start()
        self.addCleanup(self.session.stop)

    def state(self, state, *, cli=False):
        todo = self.f.todo
        doc = read_todo(todo)
        doc["tasks"][0]["state"] = state
        body = render(doc)
        self.runner.changed(todo)
        if cli:
            draft = self.f.root / "candidate.md"
            draft.write_text(body, encoding="utf-8")
            return self.f.cli("attention", "todo-write", "3002", "S010", "--body", "@" + str(draft),
                              "--expected-fingerprint", sha256(todo.read_bytes()).hexdigest())
        todo.write_text(body, encoding="utf-8")

    def presence(self, state, *, generation=None):
        return report(self.f.data, "S010", "original", "original", state, generation=generation)

    def events(self):
        return self.f.cli("mint", "closeout-status", "S010")["events"]

    def test_full_write_shares_event_with_observer_and_reopen_gets_new_event(self):
        doc = read_todo(self.f.todo)
        doc["tasks"][0]["source_refs"] = ["work-group:alpha"]
        doc["tasks"].append(dict(id="PEER", title="Ongoing work", state="waiting",
                                 waiting="Approval", source_refs=["work-group:alpha"]))
        self.f.todo.write_text(render(doc), encoding="utf-8")
        result = self.state("done", cli=True)
        hint, = result["closeout_hints"]
        self.assertEqual(hint["scope"], "section")
        self.assertEqual(hint["open_tasks"], ["PEER"])
        self.assertTrue(hint["excerpt"])
        self.assertNotIn("closeout_hints", self.state("done", cli=True))
        self.runner.step()
        self.wake.assert_not_called()
        self.state("doing", cli=True)
        second, = self.state("done", cli=True)["closeout_hints"]
        self.assertNotEqual(second["event_id"], hint["event_id"])
        self.assertEqual([(r["status"], r["generation"]) for r in self.events()],
                         [("presented", 2), ("presented", 1)])

    def test_initial_done_and_cancelled_are_not_transitions(self):
        self.state("done")
        self.runner.step()
        self.assertEqual(self.events(), [])
        self.state("doing")
        self.runner.step()
        self.state("cancelled")
        self.runner.step()
        self.assertEqual(self.events(), [])
        self.wake.assert_not_called()

    def test_direct_edit_wakes_original_sleeping_session_once_across_restart(self):
        active = self.presence("active")
        self.runner.step()
        self.state("done")
        self.runner.step()
        self.wake.assert_not_called()
        self.assertEqual(self.events()[0]["status"], "pending")
        self.presence("sleeping", generation=active["generation"])
        self.runner.step()
        self.assertEqual(self.events()[0]["status"], "submitted")
        self.assertEqual(self.wake.call_args.args[1]["home_id"], "S010")
        self.assertIn("EX", self.wake.call_args.args[2])
        self.assertIn(str(self.f.todo), self.wake.call_args.args[2])
        MintRunner(self.f.install, wake=self.wake).step()
        self.wake.assert_called_once()

    def test_busy_delivery_is_available_at_next_resume_once(self):
        self.wake.return_value = {"accepted": False, "state": "busy"}
        active = self.presence("active")
        self.runner.step()
        self.state("done")
        self.presence("sleeping", generation=active["generation"])
        self.runner.step()
        self.assertEqual(self.events()[0]["status"], "pending")
        MintRunner(self.f.install, wake=self.wake).step()
        self.wake.assert_called_once()
        self.presence("active")
        resume = ("context", "read", "S010", "--reason", "resume")
        resumed = self.f.cli(*resume)
        self.assertEqual(resumed["closeout_hints"][0]["task_id"], "EX")
        self.assertNotIn("closeout_hints", self.f.cli(*resume))
        self.assertEqual(self.events()[0]["status"], "presented")

    def test_unknown_delivery_is_not_repeated(self):
        self.wake.return_value = {"accepted": None, "state": "uncertain"}
        active = self.presence("active")
        self.runner.step()
        self.state("done")
        self.presence("sleeping", generation=active["generation"])
        self.runner.step()
        self.assertEqual(self.events()[0]["status"], "uncertain")
        second = self.presence("active")
        self.presence("sleeping", generation=second["generation"])
        MintRunner(self.f.install, wake=self.wake).step()
        self.wake.assert_called_once()

    def test_observed_completion_survives_removal_but_removal_alone_stays_quiet(self):
        self.presence("active")
        doc = read_todo(self.f.todo)
        doc["tasks"].append(dict(id="OTHER", title="Removed without completion", state="todo"))
        self.f.todo.write_text(render(doc), encoding="utf-8")
        self.runner.step()
        self.state("done")
        self.runner.step()
        doc["tasks"].clear()
        self.f.todo.write_text(render(doc), encoding="utf-8")
        self.runner.changed(self.f.todo)
        self.runner.step()
        event, = self.events()
        self.assertEqual(event["status"], "pending")
        hint, = self.f.cli("context", "read", "S010", "--reason", "resume")["closeout_hints"]
        self.assertEqual(hint["task_id"], "EX")
        self.assertTrue(hint["removed"])
        self.wake.assert_not_called()

    def test_task_accept_presents_once(self):
        command = ("task", "accept", "S010", "--task", "EX", "--artifact", "out.md",
                   "--basis", "original.md", "--remaining", "none")
        hint, = self.f.cli(*command)["closeout_hints"]
        self.assertEqual(hint["scope"], "neutral")
        self.assertEqual(hint["artifact"], "out.md")
        self.assertNotIn("closeout_hints", self.f.cli(*command))

    def test_completed_group_switches_to_scope_check(self):
        doc = read_todo(self.f.todo)
        doc["tasks"][0]["source_refs"] = ["work-group:alpha"]
        doc["tasks"].append(dict(id="PEER", title="Completed work", state="done",
                                 source_refs=["work-group:alpha"]))
        self.f.todo.write_text(render(doc), encoding="utf-8")
        hint, = self.state("done", cli=True)["closeout_hints"]
        self.assertEqual(hint["scope"], "group_done")

    def test_mail_result_presents_only_on_actual_completion(self):
        fixture = mail_fixture.DefaultCompletionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        task_id = fixture.claim()
        result = fixture.finish("--artifact-ref", "out.md")
        self.assertTrue(result["cleanup"]["complete"])
        hint, = result["closeout_hints"]
        self.assertEqual(hint["task_id"], task_id)
        self.assertEqual(fixture.f.call("mint", "closeout-status", "S002")[1]["events"][0]["status"],
                         "presented")
