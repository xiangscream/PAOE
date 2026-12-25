"""Event-driven idle wait and no-change read checks for the Windows watcher."""
from pathlib import Path
import sys
import time
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_content_watch import ContentWatchTests
from paos_content_watch import ContentWatcher


class WatchEventTests(ContentWatchTests):
    def test_reconcile_skips_unchanged_reads(self):
        self.write("Works/one.md", "one")
        self.write("Works/two.md", "two")
        watcher = ContentWatcher(self.scope)
        calls = []
        original = __import__("paos_content_watch").snapshot_original

        def read(path):
            calls.append(path)
            return original(path)

        with patch("paos_content_watch.snapshot_original", side_effect=read):
            watcher.reconcile(self.scope.watch_roots)
            first = len(calls)
            self.assertGreater(first, 0)
            watcher.reconcile(self.scope.watch_roots)
            self.assertEqual(len(calls), first)

    def test_idle_wait_uses_deadlines_not_fifty_ms_spin(self):
        watcher = ContentWatcher(self.scope)
        now = time.monotonic()
        watcher.next_health = now + 0.8
        watcher.mint = SimpleNamespace(next_tick=now + 0.2)
        self.assertGreater(watcher.next_wait(), 0.1)
        self.assertLessEqual(watcher.next_wait(), 0.3)
        watcher.mint = None
        self.assertGreater(watcher.next_wait(), 0.5)

    @unittest.skipUnless(__import__("os").name == "nt", "Windows native wait")
    def test_mint_deadline_wakes_without_file_changes(self):
        class FakeMint:
            def __init__(self):
                self.next_tick = 0
                self.dirty = False
                self.changed_homes = set()
                self.calls = 0

            def directories(self):
                return set()

            def refresh(self):
                pass

            def invalidate(self):
                pass

            def changed(self, path):
                pass

            def step(self, monotonic=None):
                self.calls += 1
                self.next_tick = (monotonic or time.monotonic()) + 0.15
                return []

        mint = FakeMint()
        watcher = ContentWatcher(self.scope, mint=mint)
        stop = Event()
        thread = Thread(target=lambda: watcher.run(stop))
        thread.start()
        try:
            time.sleep(0.45)
        finally:
            stop.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertGreaterEqual(mint.calls, 2)

    @unittest.skipUnless(__import__("os").name == "nt", "Windows native wait")
    def test_run_does_not_poll_step_while_idle(self):
        watcher = ContentWatcher(self.scope)
        calls = []
        original = watcher.step

        def step():
            calls.append(1)
            return original()

        watcher.step = step
        stop = Event()
        thread = Thread(target=lambda: watcher.run(stop))
        thread.start()
        try:
            time.sleep(0.25)
        finally:
            stop.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertLessEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
