"""Event-driven idle waits: no periodic root/Mint work, real timers still wake."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from threading import Event, Thread
from unittest import TestCase
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Import fixtures by module so discovery cannot run those TestCases again.
import test_content_watch
import test_mint
import paos_content_watch
from paos_content_watch import ContentScope, ContentWatcher
from paos_content_watch_win32 import DirectorySubscription, wait_any
from paos_data_paths import contact_store_path
from paos_presence import report_bound, set_earliest


class IdleWatchTests(TestCase):
    def make_mint_watch(self, *, emit=None):
        f = self.f = test_mint.MintTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.emit = emit if emit is not None else []
        self.mint = f.runner()
        emit_callback = self.emit if callable(self.emit) else self.emit.append
        self.watcher = ContentWatcher(ContentScope(f.f.install), mint=self.mint,
                                      emit=emit_callback, settle_seconds=0)
        self.addCleanup(self.watcher.close)

    def start_watcher_thread(self):
        ready, stop = Event(), Event()
        events = []
        original_emit = self.watcher.emit

        def emit(event):
            events.append(event)
            if event.get("event") == "ready":
                ready.set()
            original_emit(event)

        self.watcher.emit = emit
        thread = Thread(target=lambda: self.watcher.run(stop))
        thread.start()

        def finish():
            stop.set()
            thread.join(5)
        self.addCleanup(finish)
        self.assertTrue(ready.wait(8), events)
        return thread, stop, events

    def bind_presence(self):
        f = self.f
        store = contact_store_path(f.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({f.ident: {'runtime': 'codex', 'session_id': 'test-session'}}), encoding='utf-8')
        ref = f.home
        active = report_bound(f.f.install, f.f.data, ref, 'test-session', 'active')
        return ref, active

    def test_idle_wait_has_no_periodic_deadline_and_mint_runs_once(self):
        self.make_mint_watch()
        with patch.object(self.mint, "step", wraps=self.mint.step) as step:
            thread, stop, events = self.start_watcher_thread()
            time.sleep(1.2)
            stop.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(step.call_count, 1)
        self.assertIsNone(self.watcher.next_wait())

    def test_future_checkpoint_wakes_without_file_change(self):
        self.make_mint_watch()
        f = self.f
        due = datetime.now(timezone.utc) + timedelta(seconds=0.55)
        f.point(ident="LATER", at=due)
        thread, stop, events = self.start_watcher_thread()
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline and not f.wake.called:
            time.sleep(0.02)
        self.assertTrue(f.wake.called, events)
        self.assertGreaterEqual(datetime.now(timezone.utc), due - timedelta(milliseconds=50))
        self.assertFalse(any(e.get("event") == "disconnected" for e in events))
        stop.set()
        thread.join(5)

    def test_earliest_gate_is_a_real_wake_deadline(self):
        self.make_mint_watch()
        f = self.f
        now = datetime.now(timezone.utc)
        f.point(ident="GATED", at=now)
        gate = now + timedelta(seconds=0.45)
        set_earliest(f.f.data, f.ident, "RUN", gate.isoformat())
        # Startup can cross the gate. Measure delivery itself, not when
        # the test thread happens to resume after the ready event.
        delivered = Event()
        calls = []

        def record_wake(*args, **kwargs):
            calls.append(datetime.now(timezone.utc))
            delivered.set()
            return f.wake.return_value

        f.wake.side_effect = record_wake
        thread, stop, events = self.start_watcher_thread()
        try:
            self.assertTrue(delivered.wait(3), events)
        finally:
            stop.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        f.wake.assert_called_once()
        self.assertGreaterEqual(calls[0], gate)

    def test_startup_due_checkpoint_runs_without_event(self):
        self.make_mint_watch()
        f = self.f
        f.point(ident="DUE", at=datetime.now(timezone.utc) - timedelta(seconds=1))
        thread, stop, events = self.start_watcher_thread()
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline and not f.wake.called:
            time.sleep(0.02)
        self.assertTrue(f.wake.called, events)
        stop.set()
        thread.join(5)

    def test_startup_step_concurrent_sleep_keeps_its_event(self):
        self.make_mint_watch()
        ref, active = self.bind_presence()
        original = self.mint.step
        steps = []

        def step(*args, **kwargs):
            result = original(*args, **kwargs)
            steps.append(1)
            if len(steps) == 1:
                report_bound(self.f.f.install, self.f.f.data, ref, 'test-session', 'sleeping',
                             generation=active['generation'])
            return result

        self.mint.step = step
        thread, stop, events = self.start_watcher_thread()
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline and not self.f.wake.called:
            time.sleep(0.02)
        # The mock is called inside step(). Wait for that step to return
        # before checking the wrapper's completed-step count.
        stop.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(self.f.wake.called, events)
        self.assertGreaterEqual(len(steps), 2)
        self.assertEqual(self.f.wake.call_count, 1)

    def test_external_commit_right_after_watcher_write_is_not_swallowed(self):
        self.make_mint_watch()
        ref, active = self.bind_presence()
        thread, stop, events = self.start_watcher_thread()
        original = paos_content_watch.changes_db
        injected = []

        def racing_changes_db(data, **kwargs):
            @contextmanager
            def wrapper():
                with original(data, **kwargs) as db:
                    yield db
                if not injected:
                    injected.append(1)
                    report_bound(self.f.f.install, self.f.f.data, ref, 'test-session', 'sleeping',
                                 generation=active['generation'])
            return wrapper()

        target = self.f.f.vault / 'Works' / 'race-original.md'
        target.parent.mkdir(parents=True, exist_ok=True)
        with patch.object(paos_content_watch, 'changes_db', racing_changes_db):
            target.write_text('watcher write followed by external commit', encoding='utf8')
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not self.f.wake.called:
                time.sleep(0.02)
        self.assertTrue(injected)
        self.assertTrue(self.f.wake.called, events)
        self.assertEqual(self.f.wake.call_count, 1)
        stop.set()
        thread.join(5)

    def test_presence_sleep_commit_wakes_without_file_change(self):
        self.make_mint_watch()
        ref, active = self.bind_presence()
        thread, stop, events = self.start_watcher_thread()
        time.sleep(0.1)
        report_bound(self.f.f.install, self.f.f.data, ref, 'test-session', 'sleeping',
                     generation=active['generation'])
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not self.f.wake.called:
            time.sleep(0.02)
        self.assertTrue(self.f.wake.called, events)
        stop.set()
        thread.join(5)

    def test_inbox_commit_wakes_runtime_mint_step(self):
        self.make_mint_watch()
        thread, stop, events = self.start_watcher_thread()
        inbox = self.f.f.data / 'mail' / 'project-3002' / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        time.sleep(0.1)
        with patch.object(self.mint, "step", wraps=self.mint.step) as step:
            db = inbox / 'S031.sqlite3'
            import sqlite3
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE facts (locator TEXT PRIMARY KEY, content BLOB NOT NULL, modified INTEGER NOT NULL)")
                conn.execute("INSERT INTO facts VALUES('mailbox/m1.md', ?, ?)", (b'{}', time.time_ns()))
                conn.commit()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not step.called:
                time.sleep(0.02)
        self.assertTrue(step.called, events)
        stop.set()
        thread.join(5)

    def test_contact_and_pause_edits_wake_without_todo_change(self):
        self.make_mint_watch()
        thread, stop, events = self.start_watcher_thread()
        time.sleep(0.1)
        with patch.object(self.mint, "step", wraps=self.mint.step) as step:
            store = contact_store_path(self.f.f.install)
            store.parent.mkdir(parents=True, exist_ok=True)
            store.write_text("{}", encoding='utf-8')
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not step.called:
                time.sleep(0.02)
        self.assertTrue(step.called, events)
        step.reset_mock()
        pause = self.f.f.data / 'mint-paused' / self.f.ident
        with patch.object(self.mint, "step", wraps=self.mint.step) as step:
            pause.parent.mkdir(parents=True, exist_ok=True)
            pause.write_text("hold", encoding='utf-8')
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not step.called:
                time.sleep(0.02)
        self.assertTrue(step.called, events)
        stop.set()
        thread.join(5)

    def test_failed_start_releases_stop_event(self):
        self.make_mint_watch()
        with patch.object(self.watcher, "start", side_effect=RuntimeError("startup")), \
             patch.object(paos_content_watch, "close_event", wraps=paos_content_watch.close_event) as close:
            with self.assertRaisesRegex(RuntimeError, "startup"):
                self.watcher.run(Event())
            close.assert_called_once()
            self.assertIsNone(self.watcher._stop_proxy)

    @unittest.skipUnless(os.name == "nt", "Windows console")
    def test_cli_console_signals_release_the_existing_stop_event(self):
        from paos_content_watch_win32 import console_stop

        stop = Event()
        with patch("paos_content_watch_win32.api") as api:
            register = api.return_value.SetConsoleCtrlHandler
            with console_stop(stop):
                handle, enabled = register.call_args.args
                self.assertTrue(enabled)
                for code in (2, 5, 6):  # window close, logoff, shutdown
                    self.assertFalse(handle(code))
                    self.assertFalse(stop.is_set())
                for code in (0, 1):
                    self.assertTrue(handle(code))
                    self.assertTrue(stop.is_set())
                    stop.clear()
            register.assert_called_with(handle, False)

    def test_stop_interrupts_indefinite_wait(self):
        self.make_mint_watch()
        # Create an observer with no content roots or timers; only the native stop signal can wake it.
        fixtures = test_content_watch.ContentWatchTests(methodName="runTest")
        fixtures.setUp()
        self.addCleanup(fixtures.doCleanups)
        watcher = ContentWatcher(fixtures.scope)
        ready, stop = Event(), Event()
        errors = []

        def emit(event):
            if event.get("event") == "ready":
                ready.set()
        thread = Thread(target=lambda: errors.append(watcher.run(stop)))
        watcher.emit = emit
        thread.start()
        try:
            self.assertTrue(ready.wait(8))
            self.assertIsNone(watcher.next_wait())
            time.sleep(0.15)
            started = time.monotonic()
            stop.set()
            thread.join(2)
            self.assertFalse(thread.is_alive(), errors)
            self.assertLess(time.monotonic() - started, 1.0)
        finally:
            stop.set()
            thread.join(2)


class HandleLimitTests(TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows native wait")
    def test_last_handle_past_64_wakes_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            streams = []
            try:
                for index in range(65):
                    folder = Path(tmp, str(index))
                    folder.mkdir()
                    streams.append(DirectorySubscription(folder))
                # Signal only the last handle after the waiting call has started.
                result = []

                def waiter():
                    result.append(wait_any(streams, 1.5))

                thread = Thread(target=waiter)
                thread.start()
                time.sleep(0.15)
                Path(tmp, '64', 'signal.txt').write_text('signal', encoding='utf8')
                started = time.monotonic()
                thread.join(1.2)
                self.assertFalse(thread.is_alive())
                self.assertTrue(result and result[0])
                self.assertLess(time.monotonic() - started, 0.9)
            finally:
                for stream in streams:
                    stream.close()

    @unittest.skipUnless(os.name == "nt", "Windows native wait")
    def test_timeout_with_more_than_64_handles_is_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            streams = []
            try:
                for index in range(65):
                    folder = Path(tmp, str(index))
                    folder.mkdir()
                    streams.append(DirectorySubscription(folder))
                started = time.monotonic()
                self.assertFalse(wait_any(streams, 0.1))
                self.assertLess(time.monotonic() - started, 0.8)
            finally:
                for stream in streams:
                    stream.close()


class ParentAndConfigTests(TestCase):
    def setUp(self):
        fixtures = self.f = test_content_watch.ContentWatchTests(methodName="runTest")
        fixtures.setUp()
        self.addCleanup(fixtures.doCleanups)
        self.watcher = ContentWatcher(fixtures.scope, settle_seconds=0)
        self.addCleanup(self.watcher.close)

    def test_root_rename_uses_parent_event_without_health_tick(self):
        self.watcher.start()
        away = self.f.root / "workflow-away"
        self.f.workflow.rename(away)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and self.f.workflow not in self.watcher.retry_at:
            self.watcher.step()
            time.sleep(0.02)
        self.assertIn(self.f.workflow, self.watcher.retry_at)
        away.joinpath("offline.md").write_text("while displaced", encoding="utf8")
        away.rename(self.f.workflow)
        self.watcher.retry_at[self.f.workflow] = 0
        self.watcher.step()
        self.assertNotIn(self.f.workflow, self.watcher.retry_at)
        self.assertTrue(any(row["locator"] == str(self.f.workflow / "offline.md")
                            for row in self.f.rows()))

    def test_library_config_change_reloads_scope_and_subscribes_new_root(self):
        self.watcher.start()
        replacement = self.f.root / "workflow-two"
        replacement.mkdir()
        replacement.joinpath("method.md").write_text("new method", encoding="utf8")
        libraries = json.loads((self.f.root / "libraries.json").read_text(encoding="utf8"))
        libraries["workflow_root"] = str(replacement)
        (self.f.root / "libraries.json").write_text(json.dumps(libraries), encoding="utf8")
        self.watcher.step()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self.watcher.step()
            if any(row["locator"] == str(replacement / "method.md") for row in self.f.rows()):
                break
            time.sleep(0.03)
        self.assertIn(replacement, self.watcher.content_roots)
        self.assertTrue(any(row["locator"] == str(replacement / "method.md") for row in self.f.rows()))


if __name__ == "__main__":
    import unittest
    unittest.main()
