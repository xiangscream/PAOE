"""TODO completion through public commands and the resident observer."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_default_completion_cleanup as mail_fixture
import test_headless as rooter_fixture
import test_phase_stage as stage_fixture
from paos_attention_service import resolve_home_by_registry
from paos_mint import MintRunner
from paos_mint_closeout import observer_snapshot
from paos_presence import report
from paos_stage import render
from paos_todo import read_todo, render_todo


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
        result = fixture.finish("--close-task", "--artifact-ref", "out.md")
        self.assertTrue(result["cleanup"]["complete"])
        hint, = result["closeout_hints"]
        self.assertEqual(hint["task_id"], task_id)
        self.assertEqual(fixture.f.call("mint", "closeout-status", "S002")[1]["events"][0]["status"],
                         "presented")


class RooterCloseoutTests(unittest.TestCase):
    def test_normal_rooter_resume_returns_closeout_and_read_only_show_does_not(self):
        fixture = rooter_fixture.HeadlessTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        home = resolve_home_by_registry("rooter-001", installation_file=str(fixture.install))
        todo = Path(home["home_path"]) / "TODO.md"
        show = ("attention", "rooter-show")
        status = ("mint", "closeout-status", "rooter-001")
        for output_format in ("json", "plain"):
            with self.subTest(output_format=output_format):
                task_id = "T-" + output_format
                todo.write_text(render_todo(home_kind="rooter", home_id="rooter-001",
                    project_id="", objective="Review", next_action="Read report",
                    tasks=[dict(id=task_id, title="Finish report", state="doing")]),
                    encoding="utf-8")
                observer_snapshot(fixture.data, home)
                doc = read_todo(todo)
                doc["tasks"][0]["state"] = "done"
                todo.write_text(render(doc), encoding="utf-8")
                observer_snapshot(fixture.data, home)
                before_todo = todo.read_bytes()
                self.assertNotIn("closeout_hints", fixture.call(*show)[1])
                self.assertEqual(fixture.call(*status)[1]["events"][0]["status"], "pending")
                with patch("codex_receiver_session_start.prepare_current",
                           return_value="receiver_prepare_unavailable: fixture"):
                    failed = fixture.call(*show, "--resume")[1]
                    self.assertFalse(failed["receiver_preparation"]["ok"])
                    self.assertNotIn("closeout_hints", failed)
                self.assertEqual(fixture.call(*status)[1]["events"][0]["status"], "pending")
                with patch("codex_receiver_session_start.prepare_current",
                           return_value="receiver_prepare_reused: fixture"):
                    if output_format == "json":
                        result = fixture.call(*show, "--resume")[1]
                        self.assertTrue(result["receiver_preparation"]["ok"])
                        hint, = result["closeout_hints"]
                        self.assertEqual(hint["task_id"], task_id)
                        self.assertEqual(hint["todo"], str(todo))
                        self.assertTrue(hint["excerpt"])
                    else:
                        out, err = StringIO(), StringIO()
                        with redirect_stdout(out), redirect_stderr(err):
                            code = rooter_fixture.paos.main(["--installation-file", str(fixture.install),
                                                           *show, "--resume"])
                        self.assertEqual(code, 0, err.getvalue())
                        self.assertIn("closeout_hints", out.getvalue())
                        self.assertIn(task_id, out.getvalue())
                        self.assertIn("查看本段收尾", out.getvalue())
                    self.assertNotIn("closeout_hints", fixture.call(*show, "--resume")[1])
                self.assertEqual(fixture.call(*status)[1]["events"][0]["status"], "presented")
                self.assertEqual(todo.read_bytes(), before_todo)
