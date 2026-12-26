"""Closed-board task links, using real CLI + registered temporary Homes."""
from pathlib import Path
import hashlib
import sys
import unittest
from unittest.mock import Mock, patch
from datetime import datetime, timezone

import test_headless
from paos_todo import read_todo
from paos_stage import render, deliver
from paos_phase_stop import executable_tasks
from paos_mint import MintRunner

A, B, ROOT = '3002-s001', '3002-s002', 'rooter-001'


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.f = test_headless.HeadlessTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.root.joinpath('numbers.json').write_text('{}', encoding='utf8')
        self.paths = {who: (self.f.vault / 'Workstations' / who if who != ROOT else self.f.rooter)
                      / 'TODO.md' for who in (A, B, ROOT)}
        for who, path in self.paths.items():
            doc = read_todo(path)
            doc['current'].update(context_refs=['task:Y'], next_action='Other plan', doing='Other action')
            doc['tasks'] = [dict(id=k, title='Title ' + k, state='doing') for k in ['X', 'Y']]
            path.write_bytes(render(doc).encode())
        (self.f.vault / 'proof.md').write_text('Verified', encoding='utf8')
        self.wake = Mock(return_value={'accepted': True})

    def call(self, *args, ok=True):
        code, result = self.f.call(*args, ok=ok)
        self.assertEqual(code, 0 if ok else 1, result)
        return result

    def view(self, home=A, task='X', **kwargs):
        return self.call('mail', 'task-status', '3002', home, task, '--links', **kwargs)

    def change(self, flag, target=B+'/X', home=A, task='X', *, remove=False, condition='', ok=True):
        return self.call('task', 'unlink' if remove else 'link', home, task, flag, target,
                         *(['--condition', condition] if condition else []), ok=ok)

    def write(self, home, edit, ok=True):
        path = self.paths[home]
        before = path.read_bytes()
        doc = read_todo(path)
        edit(doc['tasks'])
        candidate = self.f.root/'draft.md'
        candidate.write_bytes(render(doc).encode())
        args = ['todo-write','3002',home] if home!=ROOT else ['rooter-todo-write']
        result = self.call('attention',*args,'--body','@'+str(candidate),
                           '--expected-fingerprint', hashlib.sha256(before).hexdigest(),ok=ok)
        if not ok:
            self.assertEqual(path.read_bytes(), before)
        return result

    def finish(self, home, index=0):
        self.write(home, lambda rows: rows[index].update(state='done', result='Finished', artifact_ref='proof.md'))

    def lines(self, body):
        index = self.f.vault / "INDEX.md"
        index.write_text(body, encoding="utf8")
        with patch("paos_task_links.mail_record", side_effect=AssertionError("must not read mail")), \
             patch("paos_task_links.registered_docs", side_effect=AssertionError("must not scan other projects")):
            return self.call("task", "lines", "3002")

    def test_addressed_mail_does_not_claim_for_recipient_or_borrow_sender_task(self):
        before = self.paths[B].read_bytes()
        self.call("agent", "send", "3002", "--to", B, "--sender-kind", "agent", "--sender-id", A,
                  "--message-id", "addressed", "--subject", "Check chapter", "--task", "X",
                  "--body", f"请接 {B}/Y，核对第四章。")
        self.assertEqual(before, self.paths[B].read_bytes())
        self.assertIn("sent-mail:3002:addressed", read_todo(self.paths[A])["tasks"][0]["source_refs"])
        mail = self.call("mail", "read", "3002", B, "addressed")
        self.assertIn(B+"/Y",mail["markdown"])
        self.call("mail", "claim", "3002", B, "addressed", "--task", "Y")
        x,y = read_todo(self.paths[B])["tasks"]
        self.assertNotIn("mail:addressed",x["source_refs"])
        self.assertIn("mail:addressed",y["source_refs"])

    def test_task_update_reads_latest_unrelated_edit_inside_writer(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        from paos_todo import todo_lock
        path = self.paths[A]
        @contextmanager
        def wait_and_edit(target):
            doc = read_todo(path)
            next(t for t in doc["tasks"] if t["id"] == "Y")["title"] = "Human revised Y"
            path.write_text(render(doc), encoding="utf8")
            with todo_lock(target):
                yield
        with patch("paos_todo.todo_lock", wait_and_edit):
            self.call("task", "update", A, "X", "--plan", "Revised X")
        doc = read_todo(path)
        self.assertEqual(next(t for t in doc["tasks"] if t["id"] == "Y")["title"], "Human revised Y")
        self.assertEqual(next(t for t in doc["tasks"] if t["id"] == "X")["plan"], "Revised X")

    def test_same_field_conflict_shows_both_values_and_retains_the_latest_text(self):
        from contextlib import contextmanager
        from paos_todo import todo_lock
        path = self.paths[A]
        @contextmanager
        def wait_and_edit(target):
            doc = read_todo(path)
            doc["tasks"][0]["plan"] = "Human changed X"
            path.write_text(render(doc), encoding="utf8")
            with todo_lock(target):
                yield
        with patch("paos_todo.todo_lock", wait_and_edit):
            error = self.call("task", "update", A, "X", "--plan", "Proposed X", ok=False)
        self.assertEqual(error["error_code"], "todo_field_conflict")
        self.assertEqual(error["details"]["current"], "Human changed X")
        self.assertEqual(error["details"]["proposed"], "Proposed X")
        self.assertEqual(read_todo(path)["tasks"][0]["plan"], "Human changed X")

    def test_focus_compares_task_pointers_only_and_preserves_new_context(self):
        from contextlib import contextmanager
        from paos_todo import todo_lock

        @contextmanager
        def add_context(path):
            doc = read_todo(path)
            doc["current"]["context_refs"].append("Works/source.md")
            path.write_bytes(render(doc).encode())
            with todo_lock(path):
                yield

        with patch("paos_todo.todo_lock", add_context):
            self.call("task", "update", A, "X", "--focus")
        self.assertEqual(read_todo(self.paths[A])["current"]["context_refs"], ["task:X", "Works/source.md"])

    def test_focus_and_plan_cannot_overwrite_a_concurrent_next_action(self):
        from contextlib import contextmanager
        from paos_todo import todo_lock

        @contextmanager
        def revise_next(path):
            doc = read_todo(path)
            doc["current"]["next_action"] = "Human revised the next step"
            path.write_bytes(render(doc).encode())
            with todo_lock(path):
                yield

        with patch("paos_todo.todo_lock", revise_next):
            error = self.call("task", "update", A, "Y", "--focus", "--plan", "Proposed Y", ok=False)
        self.assertEqual(error["error_code"], "todo_field_conflict")
        self.assertEqual(error["details"]["field"], "next_action")
        self.assertEqual(error["details"]["proposed"], "Proposed Y")
        self.assertEqual(read_todo(self.paths[A])["current"]["next_action"], "Human revised the next step")

    def test_task_update_moves_only_owned_wait_preserves_plan_and_entrance(self):
        path = self.paths[B]
        doc = read_todo(path)
        doc["current"].update(waiting="review Y", inflight="upload in progress")
        path.write_bytes(render(doc).encode())
        self.call("task", "update", B, "X", "--plan", "write X", "--present", "Works/notes.md#X", "--focus")
        changed = read_todo(path)
        x, y = changed["tasks"]
        self.assertEqual((y["waiting"], y["plan"]), ("review Y", "Other plan"))
        self.assertEqual(changed["current"]["inflight"], "upload in progress")
        self.assertEqual([row["id"] for row in executable_tasks(changed)], ["X"])
        self.assertEqual(x["present"], "Works/notes.md#X")
        self.assertFalse(self.call("task", "update", B, "X", "--focus", "--plan", "write X")["changed"])
        self.call("task", "update", B, "Y", "--focus")
        lines = self.lines(f"## 当前主线\n- **{B}/X** · First\n- **{B}/Y** · Second")["lines"]
        self.assertEqual(lines[0]["task"]["plan"], "write X")
        self.assertEqual(lines[0]["task"]["objective"], "")
        self.assertEqual(lines[1]["task"]["objective"], "Title Y")
        self.assertEqual([r["id"] for r in executable_tasks(read_todo(path))], ["X"])

    def test_ambiguous_wait_and_external_path_fail_before_write(self):
        doc = read_todo(self.paths[A])
        doc["current"].update(waiting="which task?", context_refs=["task:Y", "task:X"])
        before = render(doc).encode()
        self.paths[A].write_bytes(before)
        self.call("task", "update", A, "X", "--focus", ok=False)
        self.call("task", "update", A, "X", "--present", "../other.md", ok=False)
        self.assertEqual(self.paths[A].read_bytes(), before)

    def test_local_claim_and_result_keep_handwritten_body_and_other_task_bytes(self):
        path = self.paths[B]
        body = "  - Keep this   \n    - nested\n- [Draft](Works/draft.md)\n- [[Draft]]\n  - **Decision** Ch.4\n\n> Speaker correction\n"
        text = path.read_text("utf8").replace("Title Y\n", "Title Y\n"+body).replace("Title X", "Title X   ")
        raw = text.replace("\n", "\r\n").encode("utf-8-sig")
        path.write_bytes(raw)
        self.f.send("handwritten")
        for action in (("claim",), ("result", "--result", "Input received")):
            self.call("mail", action[0], "3002", B, "handwritten", "--task", "Y", *action[1:])
            self.assertTrue(path.read_bytes().startswith(raw.rstrip(b"\r\n")))
            self.assertEqual(read_todo(path)["tasks"][1]["body"], body.rstrip("\n"))

    def test_lines_multiple_focus_waits_and_no_mail(self):
        self.f.send("unclaimed", "--task", "X")
        self.change("--assign", B+"/Y")
        self.change("--wait-for", B+"/Y", condition="Return proof")
        self.change("--wait-for", B+"/X", condition="Next stage")
        docs = {who: p.read_bytes() for who,p in self.paths.items()}
        body = f"## 当前主线\n- **{A}/X** · First\n- **{B}/X** · Second\n- **{A}/X** · Again"
        first, second = self.lines(body)["lines"]
        self.assertEqual(first["owner"], A)
        self.assertEqual(second["owner"], B)
        self.assertEqual(first["task"]["plan"], "")
        linked, waiting = first["links"]
        self.assertEqual(linked["kinds"],["assign","wait"])
        self.assertEqual(linked["member"]["plan"],"Other plan")
        self.assertEqual(linked["conditions"], ["Return proof"])
        self.assertEqual(waiting["kinds"],["wait"])
        self.assertEqual(waiting["member"]["doing"],"")
        self.assertNotIn("unclaimed",str(first))
        self.assertEqual(docs,{who:p.read_bytes() for who,p in self.paths.items()})

    def test_lines_index_scoped_rooter_and_removed_pointer(self):
        import json
        (self.f.root/'numbers.json').write_text(json.dumps({ROOT:'S035'}),encoding='utf8')
        outside = self.register_other_project()
        index = f"## 当前主线\n- **S035/X** · Pilot\n- **{outside}/W** · Wrong"
        self.change("--assign",outside+"/W",home=ROOT)
        self.assertEqual(self.lines(index)["lines"],[])
        self.change("--assign",A+"/Y",home=ROOT)
        line, = self.lines(index)["lines"]
        self.assertEqual(line["locator"],"S035/X")
        self.assertEqual(line["owner"],ROOT)
        self.assertNotIn(outside,str(line))
        self.assertEqual(len(line["links"]),1)
        self.finish(ROOT)
        self.assertEqual(self.lines(index)["lines"],[])
        self.assertEqual(self.lines(f"## 当前主线\n## 历史\n- **{A}/X** · Past")["lines"],[])

    def test_cross_project_lines_keep_three_distinct_projects_and_do_not_load_the_file(self):
        import json
        lead = self.register_other_project()
        index = self.f.root / "another" / "INDEX.md"
        index.write_text(f"## 当前主线\n- **{lead}/W** · Draft", encoding="utf8")
        media_root = self.f.root / "media"
        (media_root / "Works").mkdir(parents=True)
        file = media_root / "Works" / "cut one.html"
        file.write_text('<a href="ignored.html">Other</a>', encoding="utf8")
        registration = dict(self.f.project, id="3003", homes=["S090"],
                            coordinator_home_id="S090", root_path=str(media_root))
        (self.f.records / "3003.json").write_text(json.dumps(registration), encoding="utf8")
        self.change("--assign", A+"/X", home=lead, task="W")
        self.change("--wait-for", A+"/X", home=lead, task="W", condition="Read this cut")
        locator = "project:3003/Works/cut%20one.html?mode=show#scene-2"
        self.call("task", "update", A, "X", "--present", locator)
        self.assertEqual(self.call("task", "lines", "2001")["lines"][0]["links"], [])
        original_open = Path.open

        def checked_open(path, *args, **kwargs):
            if path == file:
                raise AssertionError("Summary must not open media")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", checked_open), patch("paos_task_links.mail_record",
                side_effect=AssertionError("Must not derive assignments from mail")):
            line, = self.call("task", "lines", "2001", "--cross-project")["lines"]
        self.assertEqual(line["task"]["project"], "2001")
        edge, = line["links"]
        self.assertEqual((edge["project"], edge["kinds"], edge["conditions"]),
                         ("3002", ["assign", "wait"], ["Read this cut"]))
        self.assertEqual(edge["member"]["present"], locator)
        self.assertEqual(edge["member"]["present_target"],
                         dict(state="local", project="3003", path="Works/cut one.html",
                              query="mode=show", fragment="scene-2"))
        file.unlink()
        (self.f.vault / "Works").mkdir(exist_ok=True)
        (self.f.vault / "Works" / file.name).write_text("Wrong project", encoding="utf8")
        line, = self.call("task", "lines", "2001", "--cross-project")["lines"]
        self.assertEqual(line["links"][0]["member"]["present_target"]["state"], "unavailable")

    def test_cross_project_unavailable_peer_does_not_hide_a_local_assignment(self):
        outside = self.register_other_project()
        self.change("--assign", outside+"/W")
        self.change("--assign", B+"/X")
        (self.f.vault / "INDEX.md").write_text(f"## 当前主线\n- **{A}/X** · Main", encoding="utf8")
        (self.f.root / "another").rename(self.f.root / "offline")
        line, = self.call("task", "lines", "3002", "--cross-project")["lines"]
        self.assertEqual([(edge["home"], edge["state"]) for edge in line["links"]],
                         [(outside, "unverified"), (B, "linked")])

    def test_cross_project_present_keeps_anchors_and_rejects_ambiguous_roots(self):
        from paos_task_links import present_target
        for value in ("project:3002/../out", "project:3003/%2e%2e%5cout", "project:3002/" + "C:" + "/out",
                      "project://3003/demo", "project:3003//out", "project:3003", "project:9999/file"):
            self.call("task", "update", A, "X", "--present", value, ok=False)
        for fragment in ("chapter-one", "chapter-two"):
            item = present_target(self.f.install, "3002", "proof.md#" + fragment)
            self.assertEqual((item["state"], item["project"], item["fragment"]), ("local", "3002", fragment))
        url = "https://example.org/file?x=1#cut"
        self.assertEqual(present_target(self.f.install, "3002", url), dict(state="external", url=url))
        self.assertEqual(present_target(self.f.install, "3002", "project:3003/proof.md")["state"], "unavailable")

    def test_lines_and_single_update_use_the_host_path_without_rewriting_registration(self):
        import json
        import os
        # A portable locator whose registered spelling differs from the disk path.
        project = dict(self.f.project, root_path="~/" + self.f.vault.name)
        original = json.dumps(project, ensure_ascii=False).encode()
        self.f.record.write_bytes(original)
        untouched = self.paths[B].read_bytes()
        with patch.dict(os.environ, HOME=str(self.f.root), USERPROFILE=str(self.f.root)):
            self.call("task", "update", A, "X", "--plan", "Check the original")
            line, = self.lines(f"## 当前主线\n- **{A}/X** · Draft")["lines"]
            self.assertEqual(line["task"]["plan"], "Check the original")
            self.assertEqual(self.call("project", "show", "3002")["project"]["root_path"], project["root_path"])
        self.assertEqual(self.f.record.read_bytes(), original)
        self.assertEqual(self.paths[B].read_bytes(), untouched)

    def test_empty_index_and_renamed_heading_are_distinct(self):
        empty = self.lines("## 当前主线\n")
        self.assertEqual((empty["lines"], empty["issues"]), ([], []))
        renamed = self.lines("~~~\n## 当前主线\n~~~\n## 现在的主线\n")
        self.assertEqual(renamed["issues"][0]["state"], "section_missing")

    def test_lines_bad_one_does_not_hide_another(self):
        self.change("--assign", B+"/X")
        self.paths[B].write_text("not a TODO",encoding="utf8")
        body = f"## 当前主线\n- **bad**\n- **{A}/X** · Good\n~~~\n- **{B}/X** · Example\n~~~"
        result = self.lines(body)
        self.assertEqual(len(result["issues"]),1)
        line, = result["lines"]
        self.assertEqual(line["links"][0]["state"],"unverified")
        self.assertNotIn("member",line["links"][0])

    def transfer(self, who, mid, key="Y", text="核对原件后给出逐页建议", *, ok=True):
        return self.call("input-cleanup", who, "--message-id", mid, "--preserved-ref", "task:"+key,
                         "--disposition", "transferred", "--takeaway", text, ok=ok)

    def test_unclaimed_note_transfer_needs_read_and_unique_saved_block(self):
        note = self.f.vault / "shared.md"
        self.f.send("letter")
        args = ("input-cleanup", B, "--message-id", "letter", "--disposition", "transferred",
                "--preserved-ref", str(note) + "#^part")
        before = self.paths[B].read_bytes()
        note.write_text("Saved\n^part\n", encoding="utf8")
        self.call(*args, ok=False)
        notice = self.call("mail", "read", "3002", B, "letter")["notice"]
        self.call("attention", "read", "3002", B, notice["notice_id"])
        for count in (0, 2):
            note.write_text("Saved\n" + "^part\n" * count, encoding="utf8")
            self.call(*args, ok=False)
        note.write_text("Saved\n^part\n", encoding="utf8")
        with patch("paos_inbox.remove", side_effect=OSError("busy")):
            self.call(*args, ok=False)
        self.assertTrue(self.call(*args)["replayed"])
        self.assertEqual(self.call(*args)["state"], "deleted")
        from paos_input_cleanup import read_deleted
        marker = read_deleted(self.paths[B].parent, "mail", "letter")
        self.assertEqual(marker["claim_task_ref"], "")
        self.assertNotIn("claimed_by_home_id", marker)
        self.assertEqual(before, self.paths[B].read_bytes())
        self.assertEqual(note.read_bytes().splitlines(), [b"Saved", b"^part"])
        receipt = self.call("mail", "status", "3002", "letter")["deliveries"][0]["handoff"]
        self.assertEqual(receipt["state"], "transferred")
        self.assertFalse(receipt["task_id"])

    def test_unclaimed_note_cannot_retire_pending_assignment(self):
        self.f.send("assigned", "--task", "X")
        notice = self.call("mail", "read", "3002", B, "assigned")["notice"]
        self.call("attention", "read", "3002", B, notice["notice_id"])
        note = self.f.vault / "shared.md"
        note.write_text("Saved\n^part", encoding="utf8")
        self.call("input-cleanup", B, "--message-id", "assigned", "--disposition", "transferred",
                  "--preserved-ref", str(note) + "#^part", ok=False)
        self.assertEqual(self.call("mail", "status", "3002", "assigned")["deliveries"][0]["state"], "delivered")

    def test_completed_letter_releases_only_its_locator_on_linked_task(self):
        self.change("--assign", B+"/Y")
        self.change("--assign", ROOT+"/X", home=B, task="Y")
        for mid in ("one", "two"):
            self.f.send(mid)
            self.write(B, lambda rows: rows[1]["source_refs"].append("mail:" + mid))
        notice = self.call("mail", "read", "3002", B, "one")["notice"]
        self.call("attention", "read", "3002", B, notice["notice_id"])
        args = ("input-cleanup", B, "--message-id", "one", "--disposition", "consumed_deleted",
                "--preserved-ref", "task:Y")
        self.call(*args, ok=False)
        self.call("attention", "handle", "3002", B, notice["notice_id"],
                  "--resolution", "done", "--action-ref", "Y")
        lead = self.paths[A].read_bytes()
        with patch("paos_task_links.registered_docs", side_effect=AssertionError("full scan")), \
             patch("paos_todo.write_todo", side_effect=ValueError("interrupted")):
            self.call(*args, ok=False)
        self.assertTrue(self.call(*args)["replayed"])
        self.assertEqual(lead, self.paths[A].read_bytes())
        self.assertEqual(read_todo(self.paths[B])["tasks"][1]["source_refs"],
                         ["assign:" + ROOT + "/X", "mail:two"])

    def test_completed_letter_still_held_by_sender_assignment(self):
        self.f.send("assigned", "--task", "X")
        self.call("mail", "claim", "3002", B, "assigned", "--task", "Y")
        notice = self.call("mail", "read", "3002", B, "assigned")["notice"]
        self.call("attention", "handle", "3002", B, notice["notice_id"],
                  "--resolution", "done", "--action-ref", "Y")
        with patch("paos_task_links.registered_docs", side_effect=AssertionError("full scan")):
            self.call("input-cleanup", B, "--message-id", "assigned", "--disposition",
                      "consumed_deleted", "--preserved-ref", "task:Y", ok=False)
        self.assertIn("mail:assigned", read_todo(self.paths[B])["tasks"][1]["source_refs"])
        self.assertEqual(self.call("mail", "status", "3002", "assigned")["deliveries"][0]["state"], "delivered")

    def test_handwritten_tail_survives_same_task_update(self):
        self.write(B, lambda rows: rows[1].update(plan="prior"))
        path = self.paths[B]
        prose = "  - **Completion:** 文字  \n    继续\n  - **手写想法:** 下一页"
        path.write_bytes(path.read_bytes().rstrip() + b"\n" + prose.encode() + b"\n")
        self.call("task", "update", B, "Y", "--plan", "next")
        self.assertEqual(read_todo(path)["tasks"][1]["body"], prose)
        self.assertEqual(path.read_text("utf8").count(prose), 1)

    def test_compact_scoped_to_one_mid(self):
        from paos_task_links import mail_record
        for mid in ("current", "separate"):
            self.f.send(mid)
            self.call("mail","track","3002",A,mid,"--task","X")
        notice = self.call("mail","read","3002",B,"current")["notice"]
        self.call("attention","read","3002",B,notice["notice_id"])
        self.call("input-cleanup",B,"--message-id","current","--disposition","read_only")
        with patch("paos_task_links.mail_record", wraps=mail_record) as track:
            r = self.call("task","compact",A,"X","--mail","3002:current","--apply")
        self.assertEqual(track.call_count,1)
        self.assertEqual(r["remove"],["sent-mail:3002:current"])
        self.assertIn("sent-mail:3002:separate",self.paths[A].read_text("utf8"))

    def test_transfer_one_job_and_read_only_fyi(self):
        from paos_inbox_migrate import migrate
        from paos_inbox import connect
        db = self.f.root/'inbox.sqlite3'
        migrate(self.paths[B].parent, db, "apply")
        self.f.send("brief-job")
        self.call("mail","track","3002",A,"brief-job","--task","X")
        self.transfer(B,"brief-job",ok=False)
        self.call("mail","claim","3002",B,"brief-job","--task","Y")
        self.transfer(B,"brief-job","X",ok=False)
        self.transfer(B,"brief-job",text=" ",ok=False)
        self.assertEqual(self.transfer(B,"brief-job")["state"],"deleted")
        self.assertTrue(self.transfer(B,"brief-job")["replayed"])
        self.assertEqual(self.compact()["remove"],["sent-mail:3002:brief-job"])
        self.assertEqual(self.call("mail","status","3002","brief-job")["deliveries"][0]["handoff"]["state"],"transferred")
        doc = read_todo(self.paths[B])
        self.assertEqual(doc["tasks"][1]["state"],"doing")
        self.assertEqual(doc["tasks"][1]["source_refs"],["交接要点 · 核对原件后给出逐页建议"])
        with connect(self.paths[B].parent, db) as conn:
            raw, = [r[0] for r in conn.execute("SELECT content FROM facts")]
        self.assertNotIn("原件已保存".encode(), raw)
        self.assertNotIn("逐页建议".encode(), raw)
        self.assertEqual(self.view(B,"Y")["task"]["plan"],"Other plan")
        self.f.send("read-note")
        fyi=("input-cleanup",B,"--message-id","read-note","--preserved-ref","仅供知悉","--disposition","read_only")
        self.call(*fyi,ok=False)
        self.call("attention","read","3002",B,self.call("mail","read","3002",B,"read-note")["notice"]["notice_id"])
        self.call(*fyi)
        receipt=self.call("mail","status","3002","read-note")["deliveries"][0]["handoff"]
        self.assertEqual(receipt["state"],"read_only")
        self.assertFalse(receipt["task_id"])

    def test_transfer_keeps_sole_source_on_failed_todo_write_or_other_dependency(self):
        self.f.send("protected")
        self.call("mail","claim","3002",B,"protected","--task","Y")
        before = self.paths[B].read_bytes()
        with patch("paos_todo.write_todo",side_effect=ValueError("write failed")):
            self.transfer(B,"protected",ok=False)
        self.assertEqual(self.paths[B].read_bytes(),before)
        self.write(B,lambda rows: rows[0]["source_refs"].append("mail:protected"))
        self.transfer(B,"protected",ok=False)
        self.assertEqual(self.call("mail","status","3002","protected")["deliveries"][0]["state"],"delivered")

    def test_transfer_unfinished_team_keeps_proof_until_all_direct(self):
        self.call("agent","send","3002","--to",A,"--to",B,"--sender-kind","agent",
                  "--sender-id",ROOT,"--message-id","group-job","--subject","Group","--body","Two","--task","X")
        self.call("mail","claim","3002",B,"group-job","--task","Y")
        self.transfer(B,"group-job",ok=False)
        self.change("--assign", B+"/Y", home=ROOT)
        self.transfer(B,"group-job")
        self.assertFalse(self.compact(owner=ROOT)["applied"])
        first = self.call("mail","status","3002","group-job")["deliveries"]
        self.assertEqual({r["recipient_agent_id"]:r["state"] for r in first},{A:"delivered", B:"deleted"})
        self.call("attention","read","3002",A,self.call("mail","read","3002",A,"group-job")["notice"]["notice_id"])
        self.call("input-cleanup",A,"--message-id","group-job","--disposition","read_only",ok=False)
        self.call("mail","claim","3002",A,"group-job","--task","Y")
        self.assertFalse(self.compact(owner=ROOT)["applied"])
        self.transfer(A,"group-job",ok=False)
        self.call("agent","send","3002","--to",A,"--to",B,"--sender-kind","agent",
                  "--sender-id",ROOT,"--message-id","group-job","--subject","Group","--body","Two","--task","X")
        self.assertFalse(self.compact(owner=ROOT)["applied"])
        self.change("--assign", A+"/Y", home=ROOT)
        self.transfer(A,"group-job")
        self.assertEqual(self.compact(owner=ROOT)["remove"],
                         ["assign-mail:3002:group-job","sent-mail:3002:group-job"])
        self.call("agent","send","3002","--to",A,"--to",B,"--sender-kind","agent",
                  "--sender-id",ROOT,"--message-id","group-job","--subject","Group","--body","Two","--task","X")
        self.assertFalse(any(s.startswith(("assign-mail:","sent-mail:")) for s in
                             read_todo(self.paths[ROOT])["tasks"][0]["source_refs"]))
        links = self.view(ROOT)["links"]
        self.assertEqual({r["home"] for r in links},{A,B})
        self.assertTrue(all(r["member"]["plan"]=="Other plan" for r in links))
        self.assertEqual(self.view(ROOT)["task"]["state"],"doing")
        self.call("task","accept",A,"--task","Y","--artifact","proof.md","--basis","proof.md","--remaining","None")
        member=next(r["member"] for r in self.view(ROOT)["links"] if r["home"]==A)
        self.assertEqual((member["artifact_ref"],member["delivery_state"]),("proof.md","accepted"))
        self.assertEqual(self.view(ROOT)["task"]["state"],"doing")

    def compact(self, apply=True, owner=A):
        return self.call('task', 'compact', owner, 'X', *(['--apply'] if apply else []))

    def test_compact_replaces_claim_without_changing_inbox_or_losing_task(self):
        self.f.send('job', '--task', 'X')
        self.assertFalse(self.compact()['applied'])
        self.call('mail','claim','3002',B,'job','--task','Y')
        before = {k: p.read_bytes() for k,p in self.paths.items()}
        self.assertFalse(self.compact(False)['applied'])
        self.assertEqual(before, {k: p.read_bytes() for k,p in self.paths.items()})
        self.assertFalse(self.compact()['applied'])  # no equivalent pointer yet
        self.change('--assign', B+'/Y')
        result = self.compact()
        self.assertEqual(result['remove'], ['assign-mail:3002:job'])
        self.assertEqual(self.paths[B].read_bytes(),before[B])
        self.assertIn('sent-mail:3002:job', self.paths[A].read_text('utf8'))
        self.assertFalse(self.compact()['applied'])
        self.call('mail','result','3002',B,'job','--result','handled')
        self.finish(B,1)
        self.call('input-cleanup', B, '--task','Y','--preserved-ref','proof.md')
        status = self.call('mail','status','3002','job')
        self.assertEqual(status['deliveries'][0]['state'],'deleted')
        self.assertEqual(self.compact()['remove'], ['sent-mail:3002:job'])
        self.assertEqual(self.view()['links'][0]['task'], 'Y')
        self.assertEqual(self.call('mail','status','3002','job'),status)
        self.assertFalse(self.compact()['applied'])
        self.write(B, lambda rows: rows.pop(1), ok=False)

    def test_compact_multicast_waits_for_all_and_preserves_ordinary_tracking(self):
        self.call('agent','send','3002','--to',A,'--to',B,'--sender-kind','agent',
                  '--sender-id',ROOT,'--message-id','two','--subject','Task','--body','Two','--task','X')
        self.call('mail','claim','3002',B,'two','--task','X')
        self.change('--assign', B+'/X',home=ROOT)
        self.assertFalse(self.compact(owner=ROOT)['applied'])
        self.call('mail','claim','3002',A,'two','--task','Y')
        self.assertFalse(self.compact(owner=ROOT)['applied'])
        self.change('--assign', A+'/Y',home=ROOT)
        self.assertEqual(self.compact(owner=ROOT)['remove'],['assign-mail:3002:two'])
        self.assertEqual(len(self.view(ROOT)['links']),2)
        self.assertFalse(self.compact(owner=ROOT)['applied'])

    def test_compact_plain_mail_never_assigns_or_writes_a_receipt(self):
        self.f.send('plain')
        self.call('mail','track','3002',A,'plain','--task','X')
        self.call('mail','claim','3002',B,'plain','--task','Y')
        self.assertFalse(self.compact()['applied'])
        self.call('attention','handle','3002',B,
                  self.call('mail','read','3002',B,'plain')['notice']['notice_id'],
                  '--resolution','Returned','--action-ref','Y')
        with patch('paos_task_links.mail_record', side_effect=OSError('unavailable')):
            self.assertFalse(self.compact()['applied'])
        self.assertEqual(self.compact()['remove'], ['sent-mail:3002:plain'])
        self.assertFalse(self.view()['links'])
        self.assertEqual(self.call('mail','status','3002','plain')['deliveries'][0]['state'],'delivered')

    def test_accept_compacts_only_resolved_outgoing_references(self):
        for mid in ("done-job", "still-open"):
            self.f.send(mid)
            self.call("mail", "track", "3002", A, mid, "--task", "X")
        notice = self.call("mail", "read", "3002", B, "done-job")["notice"]
        self.call("attention", "handle", "3002", B, notice["notice_id"],
                  "--resolution", "Returned", "--action-ref", "Y")
        other = self.paths[B].read_bytes()
        self.call("task", "accept", A, "--task", "X", "--artifact", "proof.md",
                  "--basis", "proof.md", "--remaining", "Waiting separately on Y")
        self.assertEqual(read_todo(self.paths[A])["tasks"][0]["source_refs"], ["sent-mail:3002:still-open"])
        self.assertEqual(self.paths[B].read_bytes(), other)

    def accept_lead(self):
        self.call("task", "accept", A, "--task", "X", "--artifact", "proof.md",
                  "--basis", "proof.md", "--remaining", "None")

    def test_accepted_lead_keeps_history_as_each_member_retires(self):
        for who in (B, ROOT):
            self.change("--assign", who + "/X")
            self.finish(who)
        self.accept_lead()
        original = self.paths[A].read_bytes()
        for who in (B, ROOT):
            edge, = self.view(who)["incoming"]
            self.assertFalse(edge["protected"])
            self.write(who, lambda rows: rows.pop(0))
            self.assertEqual(self.paths[A].read_bytes(), original)

    def test_accepted_lead_never_releases_other_assignments_or_waits(self):
        self.change("--assign")
        self.accept_lead()
        self.assertTrue(self.view(B)["incoming"][0]["protected"])
        self.change("--wait-for", home=ROOT, condition="review")
        self.finish(B)
        self.assertIn("incoming_dependency", str(self.write(B, lambda rows: rows.pop(0), ok=False)))
        self.change("--wait-for", home=ROOT, condition="review", remove=True)
        self.change("--assign", home=ROOT)
        self.assertIn("incoming_dependency", str(self.write(B, lambda rows: rows.pop(0), ok=False)))
        self.finish(ROOT)
        self.assertIn("incoming_dependency", str(self.write(B, lambda rows: rows.pop(0), ok=False)))

    def test_accepted_lead_releases_completed_claim_after_mail_delivery(self):
        mid = "past-brief"
        self.f.send(mid, "--task", "X")
        self.call("mail", "claim", "3002", B, mid, "--task", "X")
        self.call("mail", "result", "3002", B, mid, "--result", "handled")
        self.finish(B)
        self.accept_lead()
        before = self.paths[A].read_bytes()
        self.call("input-cleanup", B, "--task", "X", "--preserved-ref", "proof.md")
        self.write(B, lambda rows: rows.pop(0))
        self.assertEqual(self.paths[A].read_bytes(), before)

    def test_assignment_claim_and_tracking_have_separate_meanings(self):
        self.f.send('tracked')
        self.call('mail', 'track', '3002', A, 'tracked', '--task','X')
        self.call('mail', 'claim','3002', B, 'tracked','--task','X')
        self.assertEqual(self.view()['links'][0]['kinds'], ['tracked'])
        self.assertEqual(self.view(B)['incoming'], [])
        for mid in ('first','second'):
            receipt = self.f.send(mid, '--task','X')
            self.assertTrue(receipt['assignment']['linked'])
            self.assertIn('invited',[r['state'] for r in self.view()['links']])
            self.call('mail','claim','3002',B,mid,'--task','X')
        self.assertFalse(self.f.send('second','--task','X')['assignment']['changed'])
        row, = self.view()['links']
        self.assertEqual(row['messages'], ['tracked','first','second'])
        self.assertEqual(row['member']['plan'], '')
        self.assertEqual(self.view(B,'Y')['task']['plan'], 'Other plan')
        self.assertEqual(len(self.view(B)['incoming']), 2)
        for mid in ('tracked','first','second'):
            self.call('mail','result','3002',B,mid,'--result','handled')
        self.finish(B)
        block = self.call('input-cleanup', B, '--task','X','--preserved-ref','proof.md',ok=False)
        self.assertIn('active_dependency',str(block))
        self.write(B,lambda rows: rows.pop(0),ok=False)
        self.finish(A)
        for mid in ('first','second'):
            self.change('--assignment-mail','3002:'+mid,remove=True)
        self.call('input-cleanup',B,'--task','X','--preserved-ref','proof.md')
        self.write(B,lambda rows: rows.pop(0))

    def test_cleanup_preserves_recipient_claim_but_only_direct_links_pin_task(self):
        from paos_inbox_migrate import migrate
        from paos_inbox import connect
        import json
        mid = "receipt-only"
        base = self.paths[B].parent
        db = self.f.root / "inbox.sqlite3"
        migrate(base, db, "apply")
        self.call("agent", "send", "3002", "--to", A, "--to", B,
                  "--sender-kind", "agent", "--sender-id", ROOT, "--message-id", mid,
                  "--subject", "Ordinary", "--body", "DO_NOT_RETAIN")
        for who in (A, B):
            self.call("mail", "claim", "3002", who, mid, "--task", "Y")
        self.call("mail", "track", "3002", ROOT, mid, "--task", "X")
        self.assertEqual(self.view(B, "Y")["incoming"], [])
        for who in (A, ROOT):
            self.change("--assign", B + "/Y", home=who)
        self.finish(B, 1)
        self.call("attention", "handle", "3002", B,
                  self.call("mail", "read", "3002", B, mid)["notice"]["notice_id"],
                  "--resolution", "NOT_FOR_HISTORY", "--action-ref", "Y")
        before = set(base.rglob("*"))
        clean = ("input-cleanup", B, "--message-id", mid, "--preserved-ref", "proof.md")
        self.call(*clean)
        self.call(*clean)
        self.assertEqual(set(base.rglob("*")), before)
        with connect(base, db) as conn:
            rows = conn.execute("SELECT content FROM facts").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertNotIn(b"DO_NOT_RETAIN", rows[0][0])
        self.assertNotIn(b"NOT_FOR_HISTORY", rows[0][0])
        record = json.loads(rows[0][0])
        self.assertEqual((record["claimed_by_home_id"], record["claim_task_ref"]), (B, "Y"))
        report = self.call("mail", "status", "3002", mid)
        a, b = (next(r for r in report["deliveries"] if r["recipient_agent_id"] == h) for h in (A, B))
        self.assertEqual((a["state"], a["handoff"]["state"]), ("delivered", "claimed"))
        self.assertEqual(b["state"], "deleted")
        self.assertEqual((b["handoff"]["claimed_by"], b["handoff"]["task_id"]), (B, "Y"))
        self.assertEqual(b["handoff"]["preserved_ref"], "proof.md")
        self.assertEqual(b["handoff"]["state"], "resolved")
        waiting = self.call("mail", "task-status", "3002", ROOT, "X")["mail_waiting"]
        self.assertEqual([r["recipient"] for r in waiting], [A])
        self.assertEqual(len(self.view(B,"Y")["incoming"]), 2)
        for who in (A, ROOT):
            member, = [r["member"] for r in self.view(who)["links"] if "assign" in r["kinds"]]
            self.assertEqual(member["artifact_ref"], "proof.md")
            self.assertIn("incoming_dependency",str(self.write(B, lambda rows: rows.pop(1), ok=False)))
            self.finish(who)
            self.change("--assign", B + "/Y", home=who, remove=True)
        self.assertEqual(self.view(B,"Y")["incoming"], [])
        self.write(B, lambda rows: rows.pop(1))
        after = self.call("mail", "status", "3002", mid)
        self.assertEqual(after["deliveries"], report["deliveries"])

    def test_retired_receipts_do_not_invent_claims_or_new_assignments(self):
        from paos_input_cleanup import deletion_path
        import json
        for disposition in ("withdrawn", "superseded", "consumed_deleted"):
            mid = "retire-" + disposition
            self.f.send(mid)
            self.call("mail", "track", "3002", A, mid, "--task", "X")
            flags = []
            if disposition == "consumed_deleted":
                notice = self.call("mail", "read", "3002", B, mid)["notice"]
                self.call("attention", "read", "3002", B, notice["notice_id"])
                self.call("attention", "handle", "3002", B, notice["notice_id"],
                          "--resolution", "done", "--action-ref", "X")
            else:
                flags = ["--disposition", disposition, "--decided-by", A, "--decision-ref", "decision"]
            self.call("input-cleanup", B, "--message-id", mid, "--preserved-ref", "proof.md", *flags)
            marker = deletion_path(self.paths[B].parent, "mail", mid)
            raw = marker.read_bytes()
            self.assertNotIn("claim_task_ref", json.loads(raw))
            delivery, = self.call("mail","status","3002",mid)["deliveries"]
            receipt = delivery["handoff"]
            self.assertEqual(receipt["state"], "resolved" if not flags else disposition)
            self.assertFalse(receipt["claimed_by"] or receipt["task_id"])
            self.assertEqual(marker.read_bytes(), raw)
        self.assertFalse(self.call("mail","task-status","3002",A,"X")["mail_waiting"])
        self.assertFalse(self.view(B)["incoming"])
        self.assertTrue(all(row["state"] == "retired" and "member" not in row
                            for row in self.view()["links"]))

    def test_read_delivery_and_acceptance_only_from_explicit_actions(self):
        from paos_task_links import lookup
        self.change("--assign")
        def state():
            return self.view()["links"][0]["member"]["delivery_state"]
        self.write(B, lambda rows: rows[0].update(source_refs=["stage:fake"], result="accepted"))
        self.assertEqual(state(), "unconfirmed")
        self.write(B, lambda rows: rows[0].update(acceptance_refs=["accepted-task:X"], state="done"), ok=False)
        deliver(self.f.data, lookup(self.f.install, B), task_id="X", operation="real-stage",
                artifacts=["proof.md"], intents=["proof.md"], result="delivered",
                next_action="next", waiting="", current=False)
        self.assertEqual(state(), "delivered")
        self.call("task", "accept", B, "--task", "X", "--artifact", "proof.md",
                  "--basis", "proof.md", "--remaining", "none")
        self.assertEqual(state(), "accepted")
        self.finish(A, 1)
        self.assertEqual(self.view(A,"Y")["task"]["delivery_state"], "unconfirmed")

    def test_retracted_claim_is_history_only_and_legacy_evidence_is_not_guessed(self):
        from paos_input_cleanup import deletion_path
        import json
        mid = "historic-claim"
        self.f.send(mid)
        self.call("mail", "track", "3002", A, mid, "--task", "X")
        self.call("mail", "claim", "3002", B, mid, "--task", "X")
        self.write(B, lambda rows: rows[0].update(state="cancelled"))
        self.call("input-cleanup", B, "--message-id", mid, "--preserved-ref", "proof.md",
                  "--disposition", "withdrawn", "--decided-by", A, "--decision-ref", "decision")
        delivery, = self.call("mail", "status", "3002", mid)["deliveries"]
        self.assertEqual(delivery["handoff"], dict(state="withdrawn", claimed_by=B,
                                                   task_id="X", preserved_ref="proof.md"))
        row, = self.view()["links"]
        self.assertNotIn("member", row)
        self.assertEqual(row["state"], "retired")
        self.assertFalse(self.view(B)["incoming"])
        marker = deletion_path(self.paths[B].parent, "mail", mid)
        record = json.loads(marker.read_bytes())
        del record["claimed_by_home_id"], record["claim_task_ref"]
        record.update(disposition="consumed_deleted", was_read=True, was_handled=True)
        legacy = json.dumps(record).encode()
        marker.write_bytes(legacy)
        old, = self.call("mail", "status", "3002", mid)["deliveries"]
        self.assertEqual(old["handoff"]["state"], "resolved")
        self.assertFalse(old["handoff"]["task_id"] or old["handoff"]["claimed_by"])
        self.assertEqual(marker.read_bytes(), legacy)

    def test_multiple_roots_and_reference_only(self):
        self.change('--assign')
        self.change('--assign',home=ROOT)
        self.change('--reference','proof.md')
        self.change('--wait-for',condition='review')
        row, = self.view()['links']
        self.assertEqual(set(row['kinds']), {'assign','wait'})
        self.assertEqual(self.view()['references'], ['proof.md'])
        self.change('--wait-for',condition='review',remove=True)
        self.finish(B)
        self.write(B,lambda rows: rows.pop(0),ok=False)
        self.change('--assign',remove=True,ok=False)
        self.change('--assign',B+'/Y')
        self.call('task','unlink',A,'X','--assign',B+'/X','--replaced-by',B+'/Y')
        self.assertEqual(self.view()['task']['state'], 'doing')
        self.assertIn('assign:'+B+'/Y', read_todo(self.paths[A])['tasks'][0]['source_refs'])
        self.finish(A)
        self.write(B,lambda rows: rows.pop(0),ok=False)
        self.finish(ROOT)
        self.change('--assign',home=ROOT,remove=True)
        self.write(B,lambda rows: rows.pop(0))
        self.assertTrue((self.f.vault / 'proof.md').exists())

    def test_wait_cycle_and_condition_specific_clear(self):
        self.change('--wait-for',condition='input')
        self.change('--wait-for',condition='approval')
        self.change('--wait-for',A+'/X',home=B,condition='cycle',ok=False)
        self.change('--wait-for',remove=True,condition='input')
        self.assertEqual(self.view()['links'][0]['conditions'],['approval'])
        self.assertEqual([t['id'] for t in executable_tasks(read_todo(self.paths[A]))],['Y'])
        self.change('--wait-for',remove=True,condition='approval')
        self.assertEqual(len(executable_tasks(read_todo(self.paths[A]))),2)
        self.finish(A)
        self.assertEqual([t['id'] for t in executable_tasks(read_todo(self.paths[A]))],['Y'])

    def test_missing_and_edited_target(self):
        self.change('--assign',B+'/unknown',ok=False)
        self.change('--assign')
        path = self.paths[B]
        doc = read_todo(path)
        doc['tasks'].pop(0)
        path.write_bytes(render(doc).encode())
        self.assertEqual(self.view()['issues'][0]['state'],'unverified')
        self.assertNotIn('member',self.view()['links'][0])

    def test_busy_writer_keeps_author_edit(self):
        import paos_task_links as links
        original = links.write_todo
        def concurrent(path,*args,**kwargs):
            current = path.read_text('utf8').replace('Title X','Author revision')
            path.write_bytes(current.encode())
            return original(path,*args,**kwargs)
        with patch.object(links,'write_todo',side_effect=concurrent):
            self.change('--assign',ok=False)
        self.assertIn('Author revision',self.paths[A].read_text('utf8'))
        self.assertFalse(self.view()['links'])

    def test_board_can_call_same_read_without_mutations(self):
        self.change('--assign')
        before = {k: p.read_bytes() for k,p in self.paths.items()}
        a = self.view()
        with patch.object(sys,'path',[str(Path(__file__).resolve().parents[1]/'front'), *sys.path]):
            from paos_front_server import Board
            via_board = Board(self.f.install).run_paos(['mail','task-status','3002',A,'X','--links'])
        self.assertEqual(a, via_board)
        self.assertEqual(a, self.view())
        self.assertEqual(a['links'][0]['task'], 'X')
        self.assertEqual(before, {k: p.read_bytes() for k,p in self.paths.items()})
        self.view(ROOT,ok=False)

    def test_active_target_gets_stage_once_after_sleep_not_on_another_session(self):
        from paos_task_links import lookup
        from paos_presence import report
        session = "active-chapter-review"
        self.call("wake","bind","3002",A,"--driver","opencode","--native-session-id",session)
        active = report(self.f.data, A, session, session, "active")
        notify = [dict(to=A, when="stage_delivered", source_ref="stage:chapter")]
        self.write(B, lambda rows: rows[0].update(notify_after=notify))
        self.write(A, lambda rows: [item.update(waiting="original", state="waiting") for item in rows])
        runner = MintRunner(self.f.install, wake=self.wake)
        runner.refresh()
        deliver(self.f.data, lookup(self.f.install,B), task_id="X",operation="chapter",
                artifacts=["proof.md"],intents=["proof.md"],result="ready",next_action="next",
                waiting="",current=False)
        runner.changed(self.paths[B])
        self.assertEqual(runner.step(), [])
        self.wake.assert_not_called()
        report(self.f.data, A, session, session, "sleeping", generation=active["generation"])
        runner.step()
        self.wake.assert_called_once()
        self.assertIn("chapter", self.wake.call_args.args[2])
        self.assertEqual(MintRunner(self.f.install, wake=self.wake).step(), [])
        self.assertEqual(executable_tasks(read_todo(self.paths[A])), [])

    def test_stage_notifications_are_targeted_without_unlocking_waiters(self):
        from paos_task_links import lookup
        self.call("task", "update", B, "X", "--present", "Works/course.md")
        events = [("chapter", A), ("complete", ROOT)]
        self.write(B, lambda rows: rows[0].update(notify_after=[
            dict(to=target, when="stage_delivered", source_ref="stage:" + op) for op, target in events]))
        for op, target in events:
            self.write(target, lambda rows: rows[0].update(state="waiting", waiting="verify " + op))
        runner = MintRunner(self.f.install, wake=self.wake)
        self.assertEqual(runner.step(), [])
        for op, target in events:
            deliver(self.f.data, lookup(self.f.install, B), task_id="X", operation=op,
                    artifacts=["proof.md"], intents=["proof.md"], result="ready",
                    next_action="next", waiting="", current=False)
            runner.changed(self.paths[B])
            runner.step()
            self.wake.assert_called_once()
            self.assertEqual(self.wake.call_args.args[1]["home_id"], target)
            self.assertEqual(read_todo(self.paths[target])["tasks"][0]["waiting"], "verify " + op)
            self.wake.reset_mock()
            runner = MintRunner(self.f.install, wake=self.wake)
            self.assertEqual(runner.step(), [])
            self.wake.assert_not_called()
        task = read_todo(self.paths[B])["tasks"][0]
        self.assertEqual((task["present"], task["artifact_ref"]), ("Works/course.md", ""))
        self.assertIn("proof.md", task["source_refs"])

    def test_member_only_refresh_reaches_unedited_waiter_and_deduplicates_after_restart(self):
        from paos_task_links import lookup
        self.change("--wait-for", condition="check chapter")
        now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        runner = MintRunner(self.f.install, wake=self.wake)
        self.assertEqual(runner.step(now), [])
        waiting_bytes = self.paths[A].read_bytes()
        deliver(self.f.data, lookup(self.f.install, B), task_id="X", operation="chapter",
                artifacts=["proof.md"], intents=["proof.md"], result="ready",
                next_action="next", waiting="", current=False)
        runner.changed(self.paths[B])
        runner.step(now)
        self.wake.assert_called_once()
        self.assertEqual(self.wake.call_args.args[1]["home_id"], A)
        self.assertEqual(self.paths[A].read_bytes(), waiting_bytes)
        self.assertEqual(MintRunner(self.f.install, wake=self.wake).step(now), [])

    def test_wait_uses_only_new_stages_and_completion(self):
        from paos_task_links import lookup
        now = datetime(2030,1,1,tzinfo=timezone.utc)
        def step():
            return MintRunner(self.f.install,wake=self.wake).step(now)
        def stage(op):
            deliver(self.f.data,lookup(self.f.install,B),task_id='X',operation=op,artifacts=['proof.md'],
                    intents=['proof.md'],result='delivered',next_action='next',waiting='',current=False)
        stage('past')
        self.change('--wait-for',condition='sample')
        self.change('--wait-for',condition='documents')
        self.assertEqual(step(), [])
        self.write(B,lambda rows: rows[0].update(result='progress only'))
        self.assertEqual(step(), [])
        stage('sample')
        step()
        self.wake.assert_called_once()
        self.assertEqual(step(), [])
        self.assertEqual(len(self.view()['links'][0]['conditions']), 2)
        self.change('--wait-for',condition='sample',remove=True)
        self.assertEqual(step(), [])
        self.finish(B)
        step()
        self.assertEqual(self.wake.call_count, 2)
        self.assertEqual(step(), [])
        self.change('--wait-for',condition='documents',remove=True)
        self.assertEqual(step(), [])

    def test_owner_mail_multiple_members_and_unknown_delivery(self):
        sent = self.call('agent','send','3002','--to',A,'--to',B,'--sender-kind','agent',
                         '--sender-id',ROOT,'--message-id','lead-both','--subject','Brief',
                         '--task','X','--body','Same original')
        self.assertTrue(sent['assignment']['linked'])
        self.call('mail','claim','3002',A,'lead-both','--task','Y')
        rows = self.view(ROOT)['links']
        self.assertEqual({r['state'] for r in rows},{'invited','linked'})
        self.assertEqual(next(r for r in rows if r['task'])['member']['plan'],'Other plan')
        self.assertEqual(self.view(A,'Y')['incoming'][0]['home'],ROOT)
        for home in [A,B]:
            self.assertIn('Same original',(self.paths[home].parent/'mailbox/lead-both.md').read_text('utf8'))
        self.call('agent','send','3002','--to',B,'--sender-kind','human','--sender-id','human',
                  '--message-id','no-agent','--subject','Brief','--body','Original','--task','X',ok=False)
        self.assertFalse((self.paths[B].parent/'mailbox/no-agent.md').exists())

    def test_unrelated_legacy_links_and_unfocused_tasks(self):
        refs=['[[3002-s002/X]]','3002-s002/X','work-group:alpha','proof.md']
        self.write(A,lambda rows:rows[0].update(source_refs=refs))
        self.assertEqual(self.view()['links'],[])
        self.change('--assign')
        self.change('--assign',B+'/Y')
        self.assertEqual([r['member']['plan'] for r in self.view()['links']],['','Other plan'])
        self.assertEqual(read_todo(self.paths[A])['tasks'][0]['source_refs'][:4],refs)
        self.assertEqual(len(executable_tasks(read_todo(self.paths[A]))),2)

    def test_reference_survives_retirement_via_single_intent(self):
        vault = self.f.vault
        for name,body in [('INDEX.md','[Topic](topic.md)'),('topic.md','[Intent](intent.md)'),
                          ('intent.md','[Outcome](proof.md) · EXM: no new experience · handoffs cleared')]:
            (vault/name).write_text(body,encoding='utf8')
        self.change('--assign')
        self.finish(B)
        self.finish(A)
        self.change('--assign',remove=True)
        for who in [B,A]:
            self.write(who,lambda rows:rows.pop(0))
        import re
        page=vault/'INDEX.md'
        for target in ('topic.md','intent.md','proof.md'):
            content=page.read_text('utf8')
            if page.name=='intent.md':
                self.assertIn('EXM: no new experience',content)
                self.assertIn('handoffs cleared',content)
            page=page.parent/re.search(r'\]\(([^)]+)\)',content)[1]
            self.assertEqual(page.name,target)
        self.assertEqual(page.read_text('utf8'),'Verified')

    def test_human_original_once_and_existing_assignment(self):
        body = 'Keep the approved draft and verify the date.'
        args = ('agent','send','3002','--sender-kind','human','--sender-id','human',
                '--subject','Brief','--body',body,'--message-id','direct-human','--to',A,'--to',B)
        self.call(*args)
        self.call(*args)
        for home in (A, B):
            self.call('mail','claim','3002',home,'direct-human','--task','X')
            source = self.paths[home].parent / 'mailbox/direct-human.md'
            self.assertEqual(source.read_text('utf8').count(body),1)
        self.call('mail','track','3002',A,'direct-human','--task','X','--assign',ok=False)
        self.change('--assign')
        receipt = self.call('mail','status','3002','direct-human')
        self.assertEqual([(r['recipient_agent_id'],r['handoff']['task_id'])
                          for r in receipt['deliveries']], [(A,'X'),(B,'X')])
        for home in (A, B):
            self.assertEqual(len(list((self.paths[home].parent/'mailbox').glob('*.md'))),1)
        self.assertEqual(self.view()['links'][0]['home'], B)

    def test_failed_link_after_delivery_can_be_repaired_without_resending(self):
        from paos_todo import TodoProblem
        with patch('paos_mail_tracking.write_todo',side_effect=TodoProblem('todo_fingerprint_conflict','changed')):
            failed = self.call('agent','send','3002','--sender-kind','agent','--sender-id',A,'--to',B,
                               '--subject','Brief','--body','Read','--message-id','repair','--task','X',ok=False)
        self.assertEqual(failed['error_code'],'assignment_link_pending')
        self.assertEqual(failed['home_deliveries'], [B])
        self.assertEqual(len(failed['reminders']), 1)
        mail = self.paths[B].parent/'mailbox/repair.md'
        before = mail.read_bytes()
        self.call('mail','track','3002',A,'repair','--task','X','--assign')
        self.call('mail','claim','3002',B,'repair','--task','X')
        self.assertEqual(mail.read_bytes(),before)
        self.assertEqual(self.view(B)['incoming'][0]['kind'],'assign')

    def test_link_failure_respects_native_reminder_choice_through_repair(self):
        """Count actual submissions, not the number of reminder receipts."""
        from paos_todo import TodoProblem
        self.call('wake', 'bind', '3002', B, '--driver', 'opencode',
                  '--native-session-id', 'test-only')
        for mode in ('--silent', '--remind-now'):
            with self.subTest(mode=mode), patch("paos_cli_wake.native_inject", return_value={'accepted': True}) as native:
                mid = mode[2:]
                conflict = TodoProblem('todo_fingerprint_conflict', 'changed')
                with patch('paos_mail_tracking.write_todo', side_effect=conflict):
                    failed = self.call('agent', 'send', '3002', '--sender-kind', 'agent',
                                       '--sender-id', A, '--to', B, '--subject', 'Brief',
                                       '--body', 'Read', '--task', 'X', '--message-id', mid, mode, ok=False)
                self.assertEqual(failed['error_code'], 'assignment_link_pending')
                expected = 1 if mode == '--remind-now' else 0
                self.assertEqual(native.call_count, expected)
                self.call('mail', 'track', '3002', A, mid, '--task', 'X', '--assign')
                self.assertEqual(native.call_count, expected)

    def test_member_only_retirement_does_not_silently_delete_proof(self):
        self.f.send('retain','--task','X')
        self.call('mail','claim','3002',B,'retain','--task','X')
        self.finish(B)
        result = self.call('input-cleanup',B,'--message-id','retain','--preserved-ref','proof.md',ok=False)
        self.assertIn('active_dependency',str(result))
        self.assertTrue((self.paths[B].parent/'mailbox/retain.md').exists())
        self.write(B,lambda tasks:tasks[0]['source_refs'].clear(),ok=False)

    def test_active_wait_does_not_start_a_timer_or_close_a_sibling(self):
        from paos_task_links import lookup
        from paos_mint import arrange
        now = datetime(2030,1,1,tzinfo=timezone.utc)
        for key in ['X','Y']:
            arrange(lookup(self.f.install,A),key,ident='probe',at=now.isoformat(),source='proof.md')
        self.change('--wait-for',condition='data')
        run = MintRunner(self.f.install,wake=self.wake)
        rows = run.step(now)
        self.assertEqual(len(rows),1)
        self.assertIn('Y',rows[0]['checkpoint_id'])
        self.assertEqual(run.step(now),[])
        self.wake.assert_called_once()

    def test_root_wait_visible_as_protection_only(self):
        self.change('--wait-for',home=ROOT,condition='private-root-note')
        self.finish(B)
        view = self.view(B)
        self.assertEqual(view['incoming'],[dict(home=ROOT,task='X',kind='wait',protected=True)])
        cleanup = self.call('input-cleanup',B,'--task','X','--preserved-ref','proof.md',ok=False)
        self.assertIn('incoming_dependency',str(cleanup))
        self.assertNotIn('private-root-note',str([view,cleanup]))
        self.change('--wait-for',home=ROOT,condition='private-root-note',remove=True)
        self.write(B,lambda rows: rows.pop(0))

    def test_upstream_cancellation_requests_review_once_without_clearing_wait(self):
        self.change('--wait-for',condition='sample')
        self.change('--wait-for',condition='approval')
        self.write(B,lambda rows: rows[0].update(state='cancelled',result='Superseded'))
        result = self.view()
        self.assertEqual([issue['state'] for issue in result['issues']],['wait_source_cancelled'])
        link, = result['links']
        self.assertEqual(link['state'],'needs_review')
        self.assertEqual(link['conditions'],['sample','approval'])
        for _ in range(2):
            MintRunner(self.f.install,wake=self.wake).step()
        self.wake.assert_called_once()
        self.assertIn('已取消',str(self.wake.call_args))
        self.assertEqual([t['id'] for t in executable_tasks(read_todo(self.paths[A]))],['Y'])
        self.write(B,lambda rows:rows.pop(0),ok=False)
        self.change('--wait-for',condition='sample',remove=True)
        self.assertEqual(self.view()['links'][0]['conditions'],['approval'])
        self.write(B,lambda rows:rows.pop(0),ok=False)
        self.change('--wait-for',condition='approval',remove=True)
        self.write(B,lambda rows:rows.pop(0))

    def test_unrelated_broken_todo_without_edges_does_not_block(self):
        self.finish(B)
        self.paths[ROOT].write_text('draft only',encoding='utf8')
        self.write(B,lambda rows:rows.pop(0))
        self.paths[ROOT].write_text('draft assign:'+B+'/Y',encoding='utf8')
        result = self.write(B,lambda rows:rows.pop(0),ok=False)
        self.assertIn('dependency_check_incomplete',str(result))

    def test_input_locator_protected_through_last_main(self):
        from paos_notice import create_notice,mark_notice_read,handle_notice
        base = self.paths[B].parent
        ident = create_notice(home_path=base,home_kind='project_agent',home_id=B,project_id='3002',
                              source_kind='cat',source_ref='old-cat-event',summary='Original')['notice_id']
        mark_notice_read(home_path=base,notice_id=ident,reader_home_kind='project_agent',
                         reader_home_id=B,reader_project_id='3002')
        handle_notice(home_path=base,notice_id=ident,resolution='Done',action_ref='proof.md')
        path = base/'notices'/(ident+'.md')
        refs = ['notice:'+ident, path.as_posix(), path.relative_to(self.f.vault).as_posix()+'#old']
        self.write(B,lambda rows: rows[0].update(source_refs=refs))
        self.change('--assign')
        self.change('--assign',home=ROOT)
        self.finish(B)
        args = ('input-cleanup',B,'--notice-id',ident,'--preserved-ref','proof.md')
        for home in (A,ROOT):
            for ref in refs:
                denied = self.write(B,lambda rows:rows[0]['source_refs'].remove(ref),ok=False)
                self.assertIn('incoming_dependency',str(denied))
            self.assertIn('active_dependency',str(self.call(*args,ok=False)))
            self.assertTrue(path.exists())
            self.finish(home)
            self.change('--assign',home=home,remove=True)
        self.write(B,lambda rows:rows[0]['source_refs'].clear())
        self.call(*args)
        self.assertFalse(path.exists())

    def test_cross_project_cleanup_only_exposes_restricted_protection(self):
        import json
        other, who = self.f.root/'other','2001-s009'
        self.f.make_home(other/'Workstations'/who,who,'2001')
        record = dict(self.f.project,id='2001',homes=[who],coordinator_home_id=who,root_path=str(other))
        (self.f.records/'2001.json').write_text(json.dumps(record),encoding='utf8')
        path = other/'Workstations'/who/'TODO.md'
        doc = read_todo(path)
        doc['tasks'] = [dict(id='W',title='Remote title',state='doing')]
        path.write_bytes(render(doc).encode())
        (other/'out.md').write_text('Done',encoding='utf8')
        self.change('--wait-for',who+'/W',condition='private-condition')
        doc['tasks'][0].update(state='done',result='Finished',artifact_ref='out.md')
        path.write_bytes(render(doc).encode())
        self.assertEqual(self.view()['issues'][0]['state'],'out_of_scope')
        remote = self.call('mail','task-status','2001',who,'W','--links')
        self.assertEqual(remote['issues'],[dict(state='restricted_dependency',protected=True)])
        denied = self.call('input-cleanup',who,'--task','W','--preserved-ref','out.md',ok=False)
        self.assertIn('incoming_dependency',str(denied))
        for hidden in [A,'private-condition']:
            self.assertNotIn(hidden,str([denied,remote]))

    def test_same_done_event_across_subscription_changes_and_restarts(self):
        self.change('--wait-for',condition='x')
        self.change('--wait-for',B+'/Y',condition='y')
        notify = [dict(when='task_done',to=A,source_ref='proof.md')]
        for i in (0,1):
            self.write(B,lambda rows:rows[i].update(notify_after=notify if i==0 else []))
            self.finish(B,i)
            MintRunner(self.f.install,wake=self.wake).step()
            self.assertEqual(self.wake.call_count,i+1)
            self.write(B,lambda rows:rows[i].update(notify_after=notify if i else []))
            MintRunner(self.f.install,wake=self.wake).step()
            self.assertEqual(self.wake.call_count,i+1)

    def test_one_delegation_cannot_attach_another_owner_task(self):
        self.f.send('one-task','--task','X')
        rejected = self.call('mail','track','3002',A,'one-task','--task','Y','--assign',ok=False)
        self.assertEqual(rejected['error_code'],'assignment_conflict')

    def register_other_project(self):
        import json
        root, who = self.f.root/'another', '2001-s009'
        self.f.make_home(root/'Workstations'/who,who,'2001')
        item = dict(self.f.project,id='2001',homes=[who],coordinator_home_id=who,root_path=str(root))
        (self.f.records/'2001.json').write_text(json.dumps(item),encoding='utf8')
        path = root/'Workstations'/who/'TODO.md'
        doc = read_todo(path)
        doc['tasks'] = [dict(id='W',title='Other responsibility',state='doing')]
        path.write_bytes(render(doc).encode())
        return who

    def test_installation_rooter_can_consult_two_rosters_without_membership(self):
        import json
        other = self.register_other_project()
        (self.f.root/'numbers.json').write_text(json.dumps({ROOT:'S035'}),encoding='utf8')
        paths = [*self.f.records.glob('*.json'),self.paths[ROOT]]
        before = {p:p.read_bytes() for p in paths}
        for cmd,field in [('team','agents'),('peers','peers')]:
            for project,expected,who in [('3002',[A,B],'S035'),('2001',[other],ROOT)]:
                data = self.call(cmd,project,who,'--summary')
                self.assertEqual(data['agent_id'],ROOT)
                self.assertEqual([r['agent_id'] for r in data[field]],expected)
                self.assertNotIn(ROOT,[r['agent_id'] for r in data[field]])
                self.assertEqual(data['installation_support'][0]['agent_id'],ROOT)
                self.assertNotIn('Other plan',str(data['installation_support']))
            self.call(cmd,'3002',other,ok=False)
            self.call(cmd,'3002',ROOT,'--root',str(self.f.root/'another'),ok=False)
        self.call('inbox','3002','S035',ok=False)
        self.assertEqual(before,{p:p.read_bytes() for p in paths})

    def test_unconfigured_rooter_cannot_read_as_installation(self):
        import json
        raw=json.loads(self.f.install.read_text('utf8'))
        for path in ['',str(self.f.root/'absent')]:
            raw['rooter_home']=path
            self.f.install.write_text(json.dumps(raw),encoding='utf8')
            for cmd in ('team','peers'):
                self.call(cmd,'3002',ROOT,ok=False)

    def test_rooter_member_is_not_a_roster_or_global_grant(self):
        import json
        other=self.register_other_project()
        (self.f.root/'numbers.json').write_text(json.dumps({ROOT:'S035'}),encoding='utf8')
        self.change('--assign','S035/X')
        self.change('--assign',other+'/W')
        self.change('--assign',other+'/W',home=ROOT,task='Y')
        self.view(ROOT,'Y',ok=False)
        self.call('mail','task-status','2001','S035','X','--links',ok=False)
        self.call('mail','task-status','2001',A,'X','--links',ok=False)
        data = self.view()
        member, = data['links']
        self.assertEqual((member['home'],member['staff'],member['task'],member['state']),
                         (ROOT,'S035','X','linked'))
        self.assertEqual(data['issues'],[dict(state='out_of_scope')])
        self.assertNotIn('Other plan',str(data))
        self.assertNotIn(other,str(data))
        inbound = self.view('S035','X')
        self.assertEqual(inbound['incoming'][0]['home'],A)
        self.assertNotIn('Other plan',str(inbound))
        self.assertEqual(self.call('mail','task-status','2001','S035','Y','--links')['links'][0]['home'],other)
        self.finish(A)
        self.change('--assign','S035/X',remove=True)
        self.view(ROOT,ok=False)

    def test_tracking_rooter_alone_never_opens_private_task(self):
        args=('agent','send','3002','--to',ROOT,'--sender-kind','agent','--sender-id',A,
              '--subject','Question','--body','Read this','--message-id','support')
        self.call(*args)
        self.call('mail','track','3002',A,'support','--task','X')
        self.call('mail','rooter-claim','support','--task','X')
        self.assertFalse(self.view()['links'])
        self.view(ROOT,ok=False)
        self.call('mail','track','3002',A,'support','--task','X','--assign')
        row, = self.view()['links']
        self.assertEqual((row['home'],row['member']['id']),(ROOT,'X'))
        self.assertNotIn('Other plan',str(row))

    def test_rooter_tracking_member_alone_does_not_open_rooter_task(self):
        self.call('agent','send','3002','--to',A,'--sender-kind','agent','--sender-id',ROOT,
                  '--subject','FYI','--body','For review','--message-id','tracked-only')
        self.call('mail','track','3002',ROOT,'tracked-only','--task','X')
        self.call('mail','claim','3002',A,'tracked-only','--task','X')
        self.view(ROOT,ok=False)
        self.change('--wait-for',ROOT+'/X',condition='Need review')
        self.assertEqual(self.view()['links'][0]['conditions'],['Need review'])
        self.assertEqual(self.view(ROOT)['incoming'][0]['kind'],'wait')
        self.change('--wait-for',ROOT+'/X',condition='Need review',remove=True)
        self.view(ROOT,ok=False)
