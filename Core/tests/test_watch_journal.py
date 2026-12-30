"""Real SQLite contention on isolated Homes, with a synthetic native sender."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import sqlite3
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'code/paoe/scripts'))

import paos_mint
import test_mint as fixtures
from paos_content import changes_db, db_path, list_changes, mint_journal_wait, original_version
from paos_content_watch import ContentScope, ContentWatcher
from paos_data_paths import contact_store_path
from paos_presence import report_bound


class WatchJournalTests(TestCase):
    def setUp(self):
        f = self.f = fixtures.MintTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.runner = f.runner()
        self.events = []
        self.w = ContentWatcher(ContentScope(f.f.install), mint=self.runner, emit=self.events.append)
        self.runner.refresh()
        self.a = f.f.vault / "first.md"
        self.b = f.f.other_vault / "last.md"
        for p in (self.a, self.b):
            p.write_text("original", encoding="utf8")

    @contextmanager
    def busy(self, mode="IMMEDIATE"):
        # Use the real SQLite result code. Only shorten the wait in these tests.
        connect = sqlite3.connect
        def impatient(*args, **kwargs):
            return connect(*args, **{**kwargs, "timeout": 0.01})
        with closing(connect(db_path(self.f.f.data))) as holder:
            holder.execute("BEGIN " + mode)
            with patch.object(sqlite3, "connect", impatient):
                yield holder

    def resume(self):
        self.w.file_retry = self.w.mint_retry = self.runner.next_tick = 0
        for p in self.w.pending:
            self.w.pending[p] = 0
        self.w.step()

    def test_watcher_step_keeps_todo_edits_local_and_rechecks_new_subscriptions(self):
        from types import SimpleNamespace
        root = self.f.f.vault.parent
        path = self.f.path / "TODO.md"
        watcher = ContentWatcher(SimpleNamespace(watch_roots=[root], allows=lambda path: False),
                                 mint=self.runner)
        watcher.streams[root] = SimpleNamespace(poll=lambda: [path])
        watcher.identities[root] = root.stat().st_ino
        path.write_text(path.read_text("utf8").replace("Real responsibility", "Edited"), encoding="utf8")
        with patch.object(paos_mint, "home_todo", wraps=paos_mint.home_todo) as read, \
             patch.object(paos_mint, "ledger", side_effect=AssertionError("unnecessary write")), \
             patch.object(watcher, "subscribe_rules", side_effect=AssertionError("unnecessary subscription")):
            watcher.step()
        read.assert_called_once_with(self.runner.homes[self.f.ident])
        self.assertEqual(self.runner.docs[self.f.ident]["tasks"][0]["title"], "Edited")
        self.f.wake.assert_not_called()
        for opened in (False, True):
            with patch.object(watcher, "subscribe_rules", return_value=opened):
                watcher.refresh_rules(0)
                self.assertEqual(self.runner.dirty, opened)

    def test_idle_timer_and_claimed_sleep_turn_read_without_a_writer(self):
        f = self.f
        store = contact_store_path(f.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({f.ident: {"runtime": "codex", "session_id": "test"}}))
        turn = report_bound(f.f.install, f.f.data, f.home, "test", "active")
        report_bound(f.f.install, f.f.data, f.home, "test", "sleeping", generation=turn["generation"])
        f.point()
        self.runner.refresh()
        self.runner.step(f.now)
        with self.busy():
            self.assertEqual(self.runner.step(f.now), [])
        f.wake.assert_called_once()

    def test_busy_scan_keeps_directory_and_unvisited_inputs(self):
        self.w.pending = {self.f.f.vault: 0, self.b: 0}
        with self.busy():
            self.w.step()
            self.assertEqual(set(self.w.pending), {self.f.f.vault, self.b})
            self.assertEqual(self.events[-1]["event"], "journal_deferred")
            self.a.write_text("updated while blocked", encoding="utf8")
        self.resume()
        self.assertFalse(self.w.pending)
        self.w.reconcile([self.a, self.b])
        changes = list_changes(self.f.f.data, 0, 500)["changes"]
        for path in (self.a, self.b):
            self.assertEqual([r["version"] for r in changes if r["locator"] == str(path)],
                             [original_version(path)])

    def test_file_budget_uses_time_remaining_until_the_next_check(self):
        # Without a due appointment a short unrelated writer must not turn
        # an ordinary save into a full one-second observation retry.
        import time
        import paos_content_watch as watch
        with patch.object(watch, 'changes_db', wraps=watch.changes_db) as opened:
            def budget():
                self.w.reconcile([self.a])
                return opened.call_args.kwargs['timeout']
            self.runner.next_tick = None
            self.assertEqual(budget(), 5)
            self.runner.next_tick = time.monotonic() + 1
            self.assertGreater(budget(), 0)
            self.assertLessEqual(budget(), 1)
            self.runner.next_tick = 0
            self.assertEqual(budget(), 0)
            self.runner.next_tick = None
            self.runner.invalidate()
            self.assertEqual(budget(), 0)

    def defer_only_file(self):
        # The observation loses the writer slot. Release the slot before
        # Mint runs, with the file still queued for a later re-read.
        self.runner.refresh()
        with self.busy():
            self.w.reconcile([self.a])
        self.assertIn(self.a, self.w.deferred_writes)
        self.assertEqual(self.w.next_wait(), 0)

    def test_manual_timer_does_not_consume_cat_or_file_during_retry(self):
        f = self.f
        f.notification('cat_checkpoint', 'cat:room-one#ready')
        f.point(at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        paos_mint.cat_event(f.f.data, 'room-one', 'M1', 'ready')
        self.defer_only_file()
        # A pending CAT source cannot be joined, acknowledged or suppressed
        # during a timer-only pass. A previous stage cache is not cleared.
        previous = self.runner.stages = {('S001', 'old'): {'task': 'preserve'}}
        self.w.step()
        self.assertIs(self.runner.stages, previous)
        self.assertNotIn('room-one', f.wake.call_args.args[2])
        self.assertIn('P1', f.wake.call_args.args[2])
        # A committed timer receipt means the writer slot was released.
        # Do not charge the original a second SQLite backoff.
        self.assertEqual(self.w.next_wait(), 0)
        self.assertIn(self.a, self.w.pending)
        self.a.write_text('after the contention', encoding='utf8')
        self.w.step()
        self.assertFalse(self.w.deferred_writes)
        self.assertIn('room-one', f.wake.call_args.args[2])
        self.assertEqual(f.runner().step(f.now), [])
        self.assertEqual(f.wake.call_count, 2)
        versions = [v['version'] for v in list_changes(f.f.data, 0, 500)['changes']
                    if v['locator'] == str(self.a)]
        self.assertEqual(versions, [original_version(self.a)])

    def test_receipt_does_not_override_an_editor_settle_deadline(self):
        import time
        self.f.point(at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        self.defer_only_file()
        # Another save superseded the failed observation. It still needs to settle.
        due = time.monotonic() + 10
        self.w.pending[self.a] = due
        self.w.step()
        self.f.wake.assert_called_once()
        self.assertEqual(self.w.pending[self.a], due)
        self.assertGreater(self.w.next_wait(), 5)

    def test_stage_only_replays_after_recovery_even_if_original_event_was_consumed(self):
        f = self.f
        f.notification('stage_delivered', 'stage:READY')
        (f.f.vault / 'out.md').write_text('result', encoding='utf8')
        fixtures.deliver(f.f.data, f.home, task_id='EVENT', operation='READY',
                         artifacts=['out.md'], intents=['out.md'], result='ready',
                         next_action='next', waiting='', current=False)
        self.defer_only_file()
        self.w.mint_event = True
        self.w.step()
        f.wake.assert_not_called()
        self.assertFalse(self.w.mint_event)
        self.assertGreater(self.w.next_wait(), 0)  # No receipt to signal recovery.
        self.w.file_retry = 0
        self.w.step()
        f.wake.assert_called_once()
        self.assertIn('READY', f.wake.call_args.args[2])
        self.assertEqual(f.runner().step(f.now), [])

    def test_still_needs_durable_reservation_and_respects_cancel_before_retry(self):
        f = self.f
        f.point(at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        self.runner.refresh()
        self.w.pending[self.a] = 0
        with self.busy():
            self.w.step()
            self.assertEqual([e['event'] for e in self.events[-2:]], ['journal_deferred', 'mint_deferred'])
            f.wake.assert_not_called()
        paos_mint.arrange(f.home, 'RUN', ident='P1', cancel=True)
        self.resume()
        f.wake.assert_not_called()

    def test_pause_holds_during_file_retry(self):
        f = self.f
        f.point(at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        self.defer_only_file()
        self.runner.paused.add(f.ident)
        self.w.step()
        f.wake.assert_not_called()
        self.resume()
        f.wake.assert_not_called()

    def test_due_before_reservation_recovers_same_point_once(self):
        self.f.point(at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        self.runner.refresh()
        with self.busy():
            self.w.step()
            self.assertEqual(self.events[-1]["event"], "mint_deferred")
            self.f.wake.assert_not_called()
        self.resume()
        self.assertEqual(self.f.runner().step(self.f.now), [])
        self.f.wake.assert_called_once()
        self.assertIn("P1", self.f.wake.call_args.args[2])

    def test_busy_after_native_call_never_replays_the_wake(self):
        self.f.point(at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        self.runner.refresh()
        with closing(sqlite3.connect(db_path(self.f.f.data))) as holder:
            def submitted(*args):
                holder.execute("BEGIN IMMEDIATE")
                return {"accepted": True}
            self.f.wake.side_effect = submitted
            self.w.step()
            self.assertEqual(self.events[-1]["event"], "mint_deferred")
        self.resume()
        self.assertEqual(self.f.runner().step(self.f.now), [])
        self.f.wake.assert_called_once()

    def test_resident_waits_at_blocked_statement_before_and_after_injection(self):
        f = self.f
        f.point(at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        self.runner.wake = None
        self.runner.refresh()
        store = contact_store_path(f.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({f.ident: {"runtime": "codex", "session_id": "test"}}))
        reserve = paos_mint.reserve
        with self.busy() as holder:
            holder.rollback()
            self.w.stop = Mock()
            self.w.stop.wait.side_effect = lambda seconds: holder.rollback()

            def reserved(*args, **kwargs):
                result = reserve(*args, **kwargs)
                if result:
                    holder.execute("BEGIN IMMEDIATE")
                return result

            def native(**kwargs):
                holder.execute("BEGIN IMMEDIATE")
                return {"accepted": True}

            with patch.object(paos_mint, "reserve", reserved), patch(
                    "paos_wake_delivery.inject", side_effect=native) as send:
                self.w.step()
                self.assertEqual(self.w.stop.wait.call_count, 2)
                self.resume()
                self.assertEqual(f.runner().step(f.now), [])
                send.assert_called_once()
                request = send.call_args.kwargs["request_id"]
                state, receipt = holder.execute(
                    "SELECT status,receipt FROM mint_runs WHERE target_home=? AND checkpoint_id=?",
                    (f.ident, '["at","RUN","P1"]')).fetchone()
                self.assertEqual((state, json.loads(receipt)["request_id"]), ("submitted", request))

    def test_reader_blocks_commit_without_repeating_receipt_write(self):
        with self.busy("DEFERRED") as reader:
            reader.execute("SELECT count(*) FROM changes").fetchone()
            def release(error):
                reader.rollback()
                return True
            wait = Mock(side_effect=release)
            with mint_journal_wait(wait), changes_db(self.f.f.data) as writer:
                writer.execute("INSERT INTO stop_events VALUES('sample', 'once')")
            wait.assert_called_once()
            self.assertEqual(reader.execute("SELECT count(*) FROM stop_events WHERE home='sample'").fetchone()[0], 1)

    def test_other_sqlite_failures_are_not_reclassified_by_message(self):
        for code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_IOERR, None):
            error = sqlite3.OperationalError("database is locked")
            error.sqlite_errorcode = code
            if code != sqlite3.SQLITE_BUSY:
                with patch("paos_content_watch.changes_db", side_effect=error):
                    with self.assertRaises(sqlite3.OperationalError) as raised:
                        self.w.reconcile([self.a])
                    self.assertIs(raised.exception, error)
            with patch.object(self.runner, "step", side_effect=error):
                with self.assertRaises(sqlite3.OperationalError) as raised:
                    self.w.step()
                self.assertIs(raised.exception, error)
        self.assertFalse(self.events)
