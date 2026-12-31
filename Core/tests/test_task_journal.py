"""Exercise original task files, a real local inbox and the public CLI with no live network."""
from datetime import date, timedelta
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_headless
from paos_todo import parse_todo, read_todo, write_todo, next_number
from paos_note import intent_link

A, B = "3002-s001", "3002-s002"


class Journal(unittest.TestCase):
    def setUp(self):
        self.f = test_headless.HeadlessTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.path = self.f.vault / "Workstations" / B / "TODO.md"

    def call(self, *args, ok=True):
        code, result = self.f.call("task", *args, ok=ok)
        if not ok:
            self.assertNotEqual(code, 0, result)
        return result

    def start(self, *more):
        return self.call("new", B, "--title", "整理讲稿", "--next", "读开场", *more)

    def test_new_keeps_both_wait_notes_on_original_task(self):
        self.assertNotIn('guidance_hint', self.start())
        doc = read_todo(self.path)
        doc['tasks'][0].update(state='waiting', waiting='等作者')
        doc['current']['waiting'] = '等原稿链接'
        from paos_todo import fingerprint_todo
        write_todo(self.path, doc, expected_fingerprint=fingerprint_todo(self.path))
        self.assertEqual(self.start()['task_id'], 'T2')
        doc = read_todo(self.path)
        self.assertEqual(doc['tasks'][0]['waiting'], '等作者（切换前补充：等原稿链接）')
        self.assertEqual(doc['tasks'][0]['state'], 'waiting')
        self.assertFalse(doc['current']['waiting'])
        self.assertEqual(doc['current']['context_refs'], ['task:T2'])

    def test_focus_releases_only_a_preserved_wait_mirror(self):
        from paos_todo import fingerprint_todo
        self.start()
        self.start()
        doc = read_todo(self.path)
        doc['tasks'][0].update(state='waiting', waiting='等送审')
        doc['current'].update(context_refs=[], waiting='唯一线索')
        write_todo(self.path, doc, expected_fingerprint=fingerprint_todo(self.path))
        before = self.path.read_bytes()
        self.call('update', B, 'T2', '--focus', '--plan', '下一步', ok=False)
        self.assertEqual(before,self.path.read_bytes())
        doc['current']['waiting']='等送审'
        write_todo(self.path, doc, expected_fingerprint=fingerprint_todo(self.path))
        self.call('update', B, 'T2', '--focus', '--plan', '下一步')
        doc = read_todo(self.path)
        self.assertEqual(doc['current']['context_refs'],['task:T2'])
        self.assertEqual(doc['current']['next_action'],'下一步')
        self.assertFalse(doc['current']['waiting'])
        self.assertEqual([t['waiting'] for t in doc['tasks']],['等送审',''])

    def test_new_cannot_guess_which_task_owns_a_wait(self):
        from paos_todo import fingerprint_todo
        self.start()
        self.start()
        doc = read_todo(self.path)
        doc['current'].update(context_refs=['task:T1', 'task:T2'], waiting='等回复')
        write_todo(self.path, doc, expected_fingerprint=fingerprint_todo(self.path))
        before = self.path.read_bytes()
        result = self.call('new', B, '--title', '第三项', '--next', '读信', ok=False)
        self.assertIn('等待归属不清', str(result))
        self.assertEqual(self.path.read_bytes(), before)

    def test_number_survives_retirement_and_handwritten_ids(self):
        self.assertEqual(self.start()["task_id"], "T1")
        raw = self.path.read_text(encoding="utf8")
        self.assertIn("## T1\n- [/] 整理讲稿", raw)
        self.path.write_text(raw.replace("## T1", "## T21"), encoding="utf8")
        self.assertEqual(self.start()["task_id"], "T22")
        new = self.path.read_text(encoding="utf8")
        self.path.write_text(new.split("## T22")[0],encoding="utf8")
        self.assertEqual(next_number(read_todo(self.path)),23)

    def test_new_task_and_old_commands_share_same_file(self):
        text = self.path.read_text(encoding="utf8")
        self.path.write_text(text+"\n- [/] **T-011** · 原稿\n手写的进度\n",encoding="utf8")
        self.start("--quote", "保留原话\n## T17\n- [ ] 样例")
        self.call("update",B,"T1","--plan","改完开头","--present","https://example.org/draft")
        doc = read_todo(self.path)
        self.assertEqual([t["id"] for t in doc["tasks"]],["T-011","T1"])
        self.assertEqual(doc["tasks"][0]["body"],"手写的进度")
        self.assertEqual(doc["current"]["next_action"],"改完开头")
        self.assertEqual(self.call("resume",B)["present"],"https://example.org/draft")
        self.assertEqual(parse_todo(self.path.read_text(encoding="utf8"))["counts"]["total"],2)

    def test_letter_is_logged_before_filing_and_replay_preserves_next(self):
        self.start()
        self.f.send("letter")
        args = ("log", B,"T1","--mail","letter","--body","已改第二段","--next","先问作者")
        result = self.call(*args)
        self.assertEqual(result["mail"],"deleted")
        self.call("update",B,"T1","--plan","新安排")
        self.assertTrue(self.call(*args)["replayed"])
        doc = read_todo(self.path)
        self.assertEqual(len(doc["tasks"]),1)
        self.assertEqual(doc["tasks"][0]["plan"],"新安排")
        self.assertEqual(doc["tasks"][0]["body"].count("原件已保存"),1)
        self.assertEqual(doc["tasks"][0]["source_refs"],[])
        self.assertIn("已改第二段",self.call("resume",B,"--at",result["location"])["text"])

    def test_interruption_after_shared_note_does_not_lose_or_repeat_letter(self):
        note = self.f.vault/"合稿.md"
        note.write_text("# 草稿\n",encoding="utf8")
        self.start("--note","合稿.md")
        self.f.send("interrupt")
        args = ("log",B,"--mail","interrupt","--body","这段保留")
        with patch("paos_input_cleanup.delete_input",side_effect=OSError("中断")):
            self.call(*args,ok=False)
        result=self.call(*args)
        self.assertEqual(result["mail"],"deleted")
        self.assertTrue(result["replayed"])
        self.assertEqual(note.read_text(encoding="utf8").count("这段保留"),1)
        self.assertNotIn("这段保留",self.path.read_text(encoding="utf8"))

    def test_resume_sees_latest_two_and_can_jump_to_something_earlier(self):
        self.start("--quote","发起时")
        for n in range(3):
            self.call("log",B,"--body",f"第{n}次","--id",f"turn-{n}")
        result=self.call("resume",B)
        self.assertIn("发起时",result["text"])
        self.assertNotIn("第0次",result["text"])
        self.assertIn("第2次",result["text"])
        self.assertIn("第0次",self.call("resume",B,"--at","#^turn-0")["text"])
        self.assertEqual(read_todo(self.path)["counts"]["total"],1)

    def test_automatic_resume_returns_original_request_and_latest_turns_only(self):
        note=self.f.vault/"Works/共同稿.md"
        note.parent.mkdir(exist_ok=True)
        note.write_text("# 本次交接\n", encoding="utf-8")
        self.start("--note",str(note))
        for i in range(5):
            self.call("log",B,"--quote",f"反馈第{i}次","--body",f"原处理{i}")
        from paos_context import read_context
        home=dict(home_id=B,home_kind="project_agent",home_path=str(self.path.parent),
                  project_id="3002",project_root=str(self.f.vault))
        def body(**kwargs):
            result=read_context(home,staff_number="S002",reason="resume",**kwargs)
            pieces=[d["body"] for d in result["documents"] if Path(d["path"])==note]
            self.assertEqual(len(pieces),1)
            return pieces[0]
        brief=body()
        self.assertIn("反馈第0次",brief)
        self.assertNotIn("反馈第2次",brief)
        self.assertIn("原处理4",brief)
        self.assertIn("原处理2",body(full_journal=True))
        self.assertIn("原处理2",body(sources=[note.as_posix()]))

    def test_only_authored_links_are_working_targets(self):
        sample="[意图稿](<one.md>)"
        self.assertTrue(intent_link("详见"+sample))
        for text in ["> "+sample,"~~~\n"+sample+"\n~~~","    "+sample,chr(96)+sample+chr(96)]:
            self.assertIsNone(intent_link(text))

    def test_weekly_note_is_not_a_new_task(self):
        original=self.path.read_bytes()
        self.call("friction",B,"--body","同一稿重复提审")
        self.assertIn("重复提审",self.call("week",A)["text"])
        self.assertEqual(self.path.read_bytes(), original)

    def test_week_includes_dated_handwriting_without_rewriting_linked_headings(self):
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        note = self.f.rooter / "FRICTIONS.md"
        body = (f"## {monday} · 周一\n\n原稿\n\n## 原题\n\n{today}，补记\n\n"
                f"## {monday - timedelta(days=1)}\n\n后来提及 {today}\n\n"
                f"## 未标日期\n\n引用 {today}\n\n## 2026-02-31\n\n手误\n")
        note.write_text(body, encoding="utf8")
        result = self.call("week")
        self.assertEqual(result["count"], 2)
        self.assertIn("补记", result["text"])
        self.assertNotIn("后来提及", result["text"])
        self.assertEqual(note.read_text(encoding="utf8"), body)

    def test_week_before_and_after_assigning_an_owner(self):
        config = json.loads(self.f.install.read_text(encoding="utf8"))
        config.update(system_root=str(self.f.vault), rooter_home="")
        self.f.install.write_text(json.dumps(config), encoding="utf8")
        self.assertEqual(self.call("week")["count"], 0)
        self.call("friction", B, "--body", "开始共用")
        config["rooter_home"] = str(self.f.rooter)
        self.f.install.write_text(json.dumps(config), encoding="utf8")
        self.call("friction", A, "--body", "仍用同一份")
        self.assertEqual(self.call("week", A)["count"], 2)
        self.assertFalse((self.f.rooter / "FRICTIONS.md").exists())

    def test_same_heading_after_focus_and_legacy_write(self):
        self.start()
        self.start()
        self.call("update",B,"T1","--focus")
        self.assertEqual(self.call("resume",B)["task_id"],"T1")
        self.assertEqual(self.path.read_text(encoding="utf8").count("## T1\n"),1)
        self.assertEqual(list(self.path.parent.glob(".TODO*.lock*")),[])
