"""Incremental board signal log: cursors, snapshots and human annotations."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CORE / "tests/board"))
from verify import fixture
sys.path.insert(0, str(CORE / "obsidian/system-board"))


class BoardSignalTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = fixture(Path(temp.name))
        from reader import Reader
        from reader import layout
        self.Reader = Reader
        self.layout = layout
        self.reader = Reader(self.root / ".paos/installation.json")
        self.a = self.root / "项目 2101"

    def test_first_snapshot_is_baseline_and_closed_changes_are_net_diff(self):
        r = self.reader
        r.snapshot()
        self.assertEqual(r.signals.read()["events"], [])
        self.assertTrue(r.signals.path.is_relative_to(self.root / "data"))
        self.assertFalse(r.signals.path.is_relative_to(self.a))

        path = self.a / "Workstations/S901/TODO.md"
        text = path.read_text(encoding="utf8")
        text = text.replace("- [/] **copy**", "- [?] **copy**")
        text = text.replace("  - **Plan:** 检查原稿", "  - **Plan:** 检查原稿\n  - **Waiting:** 等校对")
        text = text.replace("assign:S902/copy", "assign:S911/copy")
        path.write_text(text, encoding="utf8")
        r.snapshot(["S901"])
        events = r.signals.read()["events"]
        self.assertEqual([event["kind"] for event in events], ["task"])
        task = events[0]
        self.assertEqual(task["action"], "changed")
        self.assertEqual(task["home"], "S901")
        self.assertEqual(task["task"], "copy")
        self.assertIn("state", task["changes"])
        self.assertIn("waiting", task["changes"])
        self.assertEqual(task["changes"]["links"]["added"][0]["home"], "S911")
        self.assertEqual(task["occurred_basis"], "todo_mtime")
        self.assertTrue(task["occurred_at"])

        reopened = self.Reader(self.root / ".paos/installation.json")
        reopened.snapshot()
        self.assertEqual(len(reopened.signals.read()["events"]), 1)

        text = text.replace("  - **Present:** Works/topic.md", "  - **Present:** Works/other.md")
        path.write_text(text, encoding="utf8")
        hidden = self.Reader(self.root / ".paos/installation.json")
        hidden.snapshot()
        later = hidden.signals.read(after=events[0]["seq"])["events"]
        self.assertEqual(len(later), 1)
        self.assertEqual(later[0]["changes"]["present"]["after"], "Works/other.md")

    def test_partial_view_does_not_reverse_another_views_changes(self):
        first = self.reader
        first.snapshot()
        other = self.Reader(self.root / ".paos/installation.json")
        other.snapshot()
        path = self.a / "Workstations/S902/TODO.md"
        path.write_text(path.read_text("utf8").replace("检查标点", "校阅"), encoding="utf8")
        other.snapshot(["S902"])
        events = first.signals.read()["events"]
        self.assertEqual([e["home"] for e in events], ["S902"])
        with patch.object(first.signals, "_collect_annotations", wraps=first.signals._collect_annotations) as collect:
            first.snapshot(["S901"])
            collect.assert_not_called()
            self.assertEqual(first.signals.read()["events"], events)
            first.snapshot()
            collect.assert_called_once()
            self.assertEqual(first.signals.read()["events"], events)

    def test_intent_entry_and_member_time_rules(self):
        from paos_todo import parse_todo, render_todo

        r = self.reader
        r.snapshot()
        path = self.a / "Workstations/S901/TODO.md"
        doc = parse_todo(path.read_text(encoding="utf8"))
        doc["tasks"][0]["body"] = "[意图稿](Works/intent.md)\n"
        doc["tasks"][0]["source_refs"].append("stage:review-1")
        path.write_text(render_todo(
            home_kind=doc["home_kind"], home_id=doc["home_id"],
            project_id=doc["project_id"], pinned=doc["pinned"],
            tasks=doc["tasks"], **doc["current"],
        ), encoding="utf8")
        r.snapshot(["S901"])
        events = r.signals.read()["events"]
        task = next(event for event in events if event["kind"] == "task")
        self.assertEqual(task["changes"]["intent"]["after"], {
            "links": ["Works/intent.md"], "stages": ["stage:review-1"],
        })
        self.assertIn("todo_mtime", task["occurred_basis"])
        state_before = r.signals.state_path.read_bytes()
        state_mtime = r.signals.state_path.stat().st_mtime_ns
        r.snapshot(["S901"])
        self.assertEqual(r.signals.state_path.read_bytes(), state_before)
        self.assertEqual(r.signals.state_path.stat().st_mtime_ns, state_mtime)

        # Focus is a member field. Its occurrence time is unknown, not TODO time.
        current = "  - task:copy"
        path.write_text(path.read_text(encoding="utf8").replace(current, "  - task:other"), encoding="utf8")
        r.snapshot(["S901"])
        member = next(event for event in r.signals.read()["events"] if event["kind"] == "member")
        self.assertIsNone(member["occurred_at"])
        self.assertEqual(member["occurred_basis"], "unknown")

    def test_annotation_signal_failure_does_not_block_delivery(self):
        r = self.reader
        r.snapshot()
        (self.a / "Workstations/S902/mailbox").mkdir(parents=True)
        target = dict(pid="2101", ref="Works/topic.md")
        op = dict(
            pid="2101", id="board-" + "c" * 32, work="2101/Works/topic.md",
            note="Works/作品意图.md", anchor="00:02",
            version=r.preview(target)["version"], kind="意见",
            tasks=[], text="保留原话", to=["S902"], notify=[], target=target,
        )
        with patch.object(self.layout, "FILE", self.root / "layout.json"), \
                patch.object(r.signals, "annotation", side_effect=OSError("disk full")):
            result = r.request("feedback", op)
        self.assertEqual(result["deliveries"][0]["state"], "delivered")
        self.assertIn("信号日志未写入", result["signal_error"])
        self.assertEqual(len(r.signals.read()["events"]), 0)

    def test_annotation_log_keeps_text_target_kind_and_dedupes_by_id(self):
        r = self.reader
        r.snapshot()
        (self.a / "Workstations/S902/mailbox").mkdir(parents=True)
        target = dict(pid="2101", ref="Works/topic.md")
        op = dict(
            pid="2101", id="board-" + "a" * 32, work="2101/Works/topic.md",
            note="Works/作品意图.md", anchor="00:08",
            version=r.preview(target)["version"], kind="意见",
            tasks=["S901/copy"], text="保留转弯\n不要提前切镜",
            to=["S902"], notify=[], target=target,
        )
        with patch.object(self.layout, "FILE", self.root / "layout.json"):
            r.request("feedback", op)
        events = r.signals.read()["events"]
        self.assertEqual(len(events), 1)
        item = events[0]
        self.assertEqual(item["kind"], "annotation")
        self.assertEqual(item["id"], op["id"])
        self.assertEqual(item["text"], op["text"])
        self.assertEqual(item["to"], ["S902"])
        self.assertEqual(item["work"], op["work"])
        self.assertEqual(item["anchor"], "00:08")
        self.assertEqual(item["annotation_kind"], "意见")
        self.assertEqual(item["occurred_at"], r.request("history", op)[0]["at"])
        self.assertTrue(item["observed_at"])
        r.signals.annotation("2101", r.request("history", op)[0], r.roots)
        self.assertEqual(len(r.signals.read()["events"]), 1)

        withdraw = dict(
            op, id="board-" + "b" * 32, kind="撤回意见",
            previous=op["id"], text="暂缓修改，保留开场", to=[], tasks=[],
        )
        with patch.object(self.layout, "FILE", self.root / "layout.json"):
            r.request("feedback", withdraw)
        events = r.signals.read(after=item["seq"])["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["annotation_kind"], "撤回意见")
        self.assertEqual(events[0]["previous"], op["id"])
        self.assertEqual(events[0]["text"], "暂缓修改，保留开场")

    def test_cli_reads_by_cursor_time_and_limit(self):
        r = self.reader
        r.snapshot()
        path = self.a / "Workstations/S901/TODO.md"
        path.write_text(path.read_text(encoding="utf8").replace(
            "  - **Plan:** 检查原稿", "  - **Plan:** 新计划"), encoding="utf8")
        r.snapshot(["S901"])
        first = r.signals.read()["events"][0]
        path.write_text(path.read_text(encoding="utf8").replace(
            "  - **Plan:** 新计划", "  - **Plan:** 又改计划"), encoding="utf8")
        r.snapshot(["S901"])
        cursor = r.signals.read()["next_cursor"]
        p = subprocess.run(
            [sys.executable, "-B", "-X", "utf8",
             str(CORE / "obsidian/system-board/board_signals.py"),
             "--installation-file", str(r.install), "read", "--after", str(first["seq"])],
            capture_output=True, text=True, encoding="utf8",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual([event["seq"] for event in result["events"]], [cursor])
        since = result["events"][0]["observed_at"]
        p = subprocess.run(
            [sys.executable, "-B", "-X", "utf8",
             str(CORE / "obsidian/system-board/board_signals.py"),
             "--installation-file", str(r.install), "read", "--since", since,
             "--time-field", "observed", "--limit", "1"],
            capture_output=True, text=True, encoding="utf8",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["count"], 1)


if __name__ == "__main__":
    unittest.main()
