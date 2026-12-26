"""Exercise the actual SQLite engine with small vaults. No QMD, network or user files."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
import paos_memory as memory


class Recall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.root = self.path / "Journal"
        self.note = self.write(
            "Topics/相机 试验.md", "# 测试\n\n## 实拍\n\n可以改为侧拍，具体要看原件。\n"
        )
        self.day = self.write("Daily/2026-01-03.md", "一个人记录的侧拍\n")
        self.write("Workstations/S001/mail/inbox.md", "侧拍工位私信")
        self.write("Topics/.trash/删掉了.md", "侧拍已删除")
        self.db = sqlite3.connect(self.path / "test.sqlite")
        self.addCleanup(self.db.close)

    def write(self, name, body):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(body.replace("\n", "\r\n").encode("utf-8-sig"))
        return path

    def test_outline_and_literal_need_no_cache_even_for_one_cjk_character(self):
        rows = memory.outline(self.root)
        self.assertEqual(rows, [{"file": "Topics/相机 试验.md", "headings": ["测试", "实拍"]}])
        self.assertEqual(len(memory.literal(self.root, "侧", "all", 10)), 2)
        self.assertEqual(memory.literal(self.root, "私信", "all", 10), [])
        self.assertEqual(memory.literal(self.root, "无此原文", "all", 10), [])
        self.write("Sessions/笔记.md", "柔" * 500 + "相机#1" + "重" * 500)
        text = memory.literal(self.root, "相机#1", "originals", 1)[0]["excerpt"]
        self.assertIn("相机#1", text)
        self.assertLessEqual(len(text), 360)

    def test_index_is_contentless_and_returns_the_original_section(self):
        self.assertEqual(memory.update(self.db, self.root), dict(files=2, read=2, removed=0))
        self.assertEqual(self.db.execute("SELECT count(body) FROM words").fetchone()[0], 0)
        rows = memory.search(self.db, self.root, "侧拍", view="topics")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["heading"], "实拍")
        self.assertEqual(rows[0]["excerpt"], "可以改为侧拍，具体要看原件。")
        self.assertIn("%23", rows[0]["open"])
        self.assertEqual(memory.search(self.db, self.root, "侧拍", exact="不存在"), [])
        self.assertEqual(
            memory.search(self.db, self.root, "侧拍", view="daily")[0]["file"], self.day.as_posix()
        )

    def test_change_remove_rename_and_rebuild_are_local(self):
        memory.update(self.db, self.root)
        with patch.object(
            Path, "read_bytes", side_effect=AssertionError("unchanged note was reindexed")
        ):
            self.assertEqual(memory.update(self.db, self.root)["read"], 0)
        self.note.write_text("新的订单", encoding="utf-8")
        self.day.unlink()
        self.assertEqual(memory.update(self.db, self.root), dict(files=1, read=1, removed=1))
        self.assertEqual(memory.search(self.db, self.root, "侧拍"), [])
        moved = self.note.rename(self.note.with_name("修改文件名.md"))
        self.assertEqual(memory.update(self.db, self.root)["removed"], 1)
        self.assertEqual(memory.search(self.db, self.root, "订单")[0]["file"], moved.as_posix())
        self.assertEqual(memory.update(self.db, self.root, refresh=True)["read"], 1)

    def test_mid_query_change_cannot_be_misquoted_as_the_original(self):
        memory.update(self.db, self.root)
        self.note.write_text("已更改", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "原稿已变化"):
            memory.search(self.db, self.root, "侧拍", view="topics")

    def test_code_fence_is_not_a_heading(self):
        raw = "# 原文\n\n~~~\n## 例子\n~~~\n\n结论\n".encode()
        self.assertTrue(
            all(title == "原文" and not section for _, _, title, section, _ in memory.passages(raw))
        )
