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
    def test_same_size_and_mtime_event_reads_new_content(self):
        import os
        file = self.write("Works/same.md", "first")
        watcher = ContentWatcher(self.scope)
        watcher.reconcile([file])
        stat = file.stat()
        file.write_text("other", encoding="utf8")
        os.utime(file, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(file.stat().st_size, stat.st_size)
        self.assertEqual(file.stat().st_mtime_ns, stat.st_mtime_ns)
        watcher.pending[file] = 0
        watcher.step()
        versions = [r["version"] for r in self.rows() if r["locator"] == str(file)]
        self.assertEqual(len(versions), 2)

    def test_idle_wait_uses_deadlines_not_fifty_ms_spin(self):
        watcher = ContentWatcher(self.scope)
        now = time.monotonic()
        watcher.next_health = now + 0.8
        watcher.mint = SimpleNamespace(next_tick=now + 0.2)
        self.assertGreater(watcher.next_wait(), 0.1)
        self.assertLessEqual(watcher.next_wait(), 0.3)
        watcher.mint = None
        self.assertGreater(watcher.next_wait(), 0.5)

    def test_mint_and_content_have_independent_retry_deadlines(self):
        watcher = ContentWatcher(self.scope)
        now = time.monotonic()
        watcher.next_health = now + 10
        watcher.pending[self.write("Works/wait.md", "wait")] = now - 1
        watcher.mint_retry = now + 5
        watcher.mint = SimpleNamespace(next_tick=now - 1)

        class FakeMint:
            def __init__(self):
                self.next_tick = now - 1
                self.dirty = False
                self.changed_homes = set()

            def directories(self):
                return set()

            def refresh(self):
                pass

            def invalidate(self):
                pass

            def step(self, monotonic=None):
                self.next_tick = (monotonic or time.monotonic()) + 10
                return []

        watcher.mint = FakeMint()
        # Mint is waiting. A due file can still be processed.
        self.assertEqual(watcher.next_wait(), 0)
        watcher.pending.clear()
        self.assertGreaterEqual(watcher.next_wait(), 4.0)
        watcher.mint_retry = now - 1
        watcher.poll_mint(now)
        self.assertEqual(watcher.mint_retry, 0)
        self.assertGreater(watcher.next_wait(), 4.0)
        # Conversely a file backing off cannot mask an earlier timer.
        path = self.write("Works/another.md", "pending")
        watcher.file_retry = now + 5
        watcher.pending[path] = 0
        watcher.deferred_writes.add(path)
        watcher.mint.next_tick = now
        self.assertEqual(watcher.next_wait(), 0)

    @unittest.skipUnless(__import__("os").name == "nt", "Windows native wait")
    def test_mint_deadline_wakes_without_file_changes(self):
        # Startup reads the workspace before scheduling the first deadline.
        # Measure the deadline from that first tick, not from thread creation.
        armed, fired = Event(), Event()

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
                (armed if self.calls == 1 else fired).set()
                return []

        mint = FakeMint()
        watcher = ContentWatcher(self.scope, mint=mint)
        stop = Event()
        thread = Thread(target=lambda: watcher.run(stop))
        thread.start()
        try:
            self.assertTrue(armed.wait(5), "initial Mint step did not run")
            self.assertTrue(fired.wait(0.45), "Mint deadline did not wake the idle watcher")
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
