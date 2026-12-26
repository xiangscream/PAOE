"""Dispatch storage stays in one SQLite file per project with legacy read/export support."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
from paos_mail import (
    DISPATCH_SCHEMA, _dispatch_db_path, read_dispatch, _render_mail, _sha256_text,
    dispatch_status, send_mail,
)


from paos_dispatch_migrate import export_dispatch_files, import_dispatch_files


class DispatchStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "project"
        self.root.mkdir()
        self.project = {"id": "1001", "homes": ["a001", "b002"], "sessions": [
            {"id": "a001"}, {"id": "b002"},
        ]}
        for who in ("a001", "b002"):
            (self.root / "Workstations" / who / "mailbox").mkdir(parents=True)

    def send(self, mid, *, recipients=("a001",), broadcast=False, body="body"):
        return send_mail(
            root=self.root, project=self.project, subject="subject", body=body,
            recipients=None if recipients is None else list(recipients), broadcast=broadcast,
            sender_kind="human", sender_id="human", message_id=mid,
        )

    def record(self, mid, recipients=("a001",), project_id="1001"):
        expected = {}
        for who in recipients:
            rendered = _render_mail(
                message_id=mid, project_id=project_id, recipient_id=who,
                created_at="2026-12-26T00:00:00Z", sender_kind="human", sender_id="human",
                subject="subject", body="body", audience="targeted",
            )
            expected[who] = {
                "relative_path": f"Workstations/{who}/mailbox/{mid}.md",
                "sha256": _sha256_text(rendered),
            }
        return {
            "schema": DISPATCH_SCHEMA, "message_id": mid, "project_id": project_id,
            "created_at": "2026-12-26T00:00:00Z", "sender_kind": "human", "sender_id": "human",
            "audience": "targeted", "subject": "subject", "body_sha256": _sha256_text("body"),
            "recipients": list(recipients), "expected_files": expected,
        }

    def test_new_send_uses_one_sqlite_file_and_no_dispatch_json(self):
        result = self.send("first-01")
        db = self.root / ".paos/mail/dispatch.sqlite3"
        self.assertTrue(db.is_file())
        self.assertEqual(result["dispatch_path"], str(db))
        self.assertFalse((self.root / ".paos/mail/dispatch").exists())
        self.assertTrue((self.root / "Workstations/a001/mailbox/first-01.md").is_file())
        self.assertEqual(read_dispatch(self.root, "first-01")["message_id"], "first-01")
        replay = self.send("first-01")
        self.assertEqual(replay["counts"], {"already_delivered": 1})
        self.assertEqual(dispatch_status(self.root, "first-01")["deliveries"][0]["state"], "delivered")

    def test_first_delivery_renders_once_and_a_retry_reuses_the_same_text(self):
        from unittest.mock import patch

        with patch("paos_mail._render_mail", wraps=_render_mail) as render:
            self.send("one-letter", recipients=iter(["a001", "b002"]))
            self.assertEqual(render.call_count, 2)
            self.send("one-letter", recipients=["a001", "b002"])
            self.assertEqual(render.call_count, 2)

    def test_first_sender_can_finish_a_concurrent_empty_database(self):
        import sqlite3
        from contextlib import closing
        db = _dispatch_db_path(self.root)
        db.parent.mkdir(parents=True)
        with closing(sqlite3.connect(db)) as other:
            other.execute("PRAGMA journal_mode=WAL")
            self.assertEqual(self.send("first-open")["counts"], {"delivered": 1})
            self.assertEqual(other.execute("SELECT count(*) FROM dispatches").fetchone()[0], 1)

    def test_import_rejects_wrong_source_before_moving_anything(self):
        from paos_mail import MailProblem
        source = self.root / "old"
        source.mkdir()
        db = self.root / "project-1001" / "dispatch.sqlite3"
        path = source / "old-01.json"
        for record in (self.record("other-name"), dict(self.record("old-01"), project_id="2001")):
            path.write_text(json.dumps(record), encoding="utf8")
            with self.assertRaises(MailProblem):
                import_dispatch_files(source, db)
            self.assertTrue(path.exists())
            self.assertFalse(db.exists())

    def test_same_id_concurrent_first_send_keeps_one_row(self):
        def one(_):
            return send_mail(
                root=self.root, project=self.project, subject="subject", body="body",
                recipients=["a001"], sender_kind="human", sender_id="human",
                message_id="concurrent-01",
            )
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(one, range(2)))
        self.assertEqual({item["message_id"] for item in results}, {"concurrent-01"})
        self.assertEqual(len({item["created_at"] for item in results}), 1)
        db = _dispatch_db_path(self.root)
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM dispatches").fetchone()[0], 1)

    def test_broadcast_recipient_change_does_not_expand_frozen_list(self):
        self.send("freeze-01", recipients=None, broadcast=True)
        self.project["homes"].append("c003")
        self.project["sessions"].append({"id": "c003"})
        (self.root / "Workstations/c003/mailbox").mkdir(parents=True)
        replay = self.send("freeze-01", recipients=None, broadcast=True)
        self.assertEqual(replay["recipients"], ["a001", "b002"])
        self.assertFalse((self.root / "Workstations/c003/mailbox/freeze-01.md").exists())
        self.assertEqual(replay["counts"], {"already_delivered": 2})

    def test_partial_delivery_retries_only_the_missing_recipient(self):
        (self.root / "Workstations/b002/mailbox").rmdir()
        first = self.send("partial-01", recipients=("a001", "b002"))
        self.assertEqual(first["counts"], {"delivered": 1, "workstation_missing": 1})
        (self.root / "Workstations/b002/mailbox").mkdir()
        replay = self.send("partial-01", recipients=("a001", "b002"))
        self.assertEqual(replay["counts"], {"already_delivered": 1, "delivered": 1})
        self.assertTrue((self.root / "Workstations/b002/mailbox/partial-01.md").is_file())

    def test_cleanup_marker_suppresses_redelivery(self):
        self.send("clean-01")
        home = self.root / "Workstations/a001"
        (home / "mailbox/clean-01.md").unlink()
        marker = home / "mailbox/.deleted/clean-01.json"
        marker.parent.mkdir()
        marker.write_text(json.dumps({
            "schema": "paoe-input-deleted/v1", "source_kind": "mail",
            "source_ref": "clean-01", "home_id": "a001",
        }), encoding="utf-8")
        result = self.send("clean-01")
        self.assertEqual(result["counts"], {"deleted": 1})
        self.assertFalse((home / "mailbox/clean-01.md").exists())

    def test_legacy_json_is_still_readable_and_not_rewritten(self):
        legacy_dir = self.root / ".paos/mail/dispatch"
        legacy_dir.mkdir(parents=True)
        legacy = legacy_dir / "legacy-01.json"
        record = self.record("legacy-01")
        legacy.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        before = legacy.read_bytes()
        from paos_mail import MailProblem
        with self.assertRaises(MailProblem):
            self.send("legacy-01")
        import_dispatch_files(legacy_dir, _dispatch_db_path(self.root))
        self.assertEqual(dispatch_status(self.root, "legacy-01")["subject"], "subject")
        replay = self.send("legacy-01")
        self.assertEqual(replay["message_id"], "legacy-01")
        self.assertEqual(legacy.read_bytes(), before)
        self.assertTrue(_dispatch_db_path(self.root).exists())

    def test_import_export_preserves_records_and_includes_new_ids(self):
        source = self.root / "old-json"
        source.mkdir()
        for mid in ("old-01", "old-02"):
            (source / f"{mid}.json").write_text(
                json.dumps(self.record(mid), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        db = self.root / ".paos/mail/dispatch.sqlite3"
        before = {p.name: p.read_bytes() for p in source.iterdir()}
        imported = import_dispatch_files(source, db)
        self.assertEqual((imported["files"], imported["imported"]), (2, 2))
        self.assertEqual({p.name: p.read_bytes() for p in source.iterdir()}, before)
        self.assertEqual(import_dispatch_files(source, db)["existing"], 2)
        self.send("new-03")
        target = self.root / "rollback-json"
        exported = export_dispatch_files(db, target)
        self.assertEqual((exported["total"], exported["exported"]), (3, 3))
        for mid in ("old-01", "old-02", "new-03"):
            self.assertTrue((target / f"{mid}.json").is_file())

    def test_conflicting_import_rolls_back_all_new_ids(self):
        from paos_mail import MailProblem
        self.send("frozen-id")
        source = self.root / "old"
        source.mkdir()
        for mid in ("added-id", "frozen-id"):
            (source / (mid + ".json")).write_text(json.dumps(self.record(mid)), encoding="utf8")
        with self.assertRaises(MailProblem):
            import_dispatch_files(source, _dispatch_db_path(self.root))
        with self.assertRaises(MailProblem):
            read_dispatch(self.root, "added-id")


if __name__ == "__main__":
    unittest.main()
