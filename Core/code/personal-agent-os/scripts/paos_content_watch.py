"""Installation-scoped Windows content observer, sharing stage-delivery versions."""

from contextlib import contextmanager
from pathlib import Path
import errno
import os
import sqlite3
import time

from paos_content import JournalBusy, changes_db, mint_journal_wait, record_version, original_version
from paos_agents_common import project_roots
from paos_installation import effective_data_root, load_installation_descriptor
from paos_library import load_library_roots
from paos_workstation import posix_windows_drive_locator
from paos_content_watch_win32 import DirectorySubscription, Overflow, wait_any


EXCLUDED = frozenset({"data", "workstations", "mailbox", "history", "archive", "archives",
                      "private-data", "node_modules", "__pycache__", ".git", ".obsidian",
                      ".paos", ".venv", "venv"})
TEMP_SUFFIXES = (".tmp", ".temp", ".swp", ".swo", "~")


def local(raw):
    return Path(posix_windows_drive_locator(str(raw))).expanduser().resolve()


class ContentScope:
    def __init__(self, installation):
        descriptor = load_installation_descriptor(Path(installation))
        self.data = effective_data_root(descriptor).resolve()
        self.blocked = [self.data]
        if descriptor.get("rooter_home"):
            self.blocked.append(local(descriptor["rooter_home"]))
        projects, _ = project_roots(Path(installation), descriptor)
        self.roots = {root for root in projects.values()
                      if not any(root.is_relative_to(blocked) for blocked in self.blocked)}
        libraries = load_library_roots(local(descriptor["library_roots_config"]), validate_roots=False)
        if libraries["registered"]:
            for key in ("workflow_root", "skill_root"):
                root = local(libraries[key])
                if not root.is_dir() or any(root.is_relative_to(b) for b in self.blocked):
                    raise ValueError(f"Invalid business content root: {root}")
                self.roots.add(root)
        self.files = {local(libraries["tool_catalog"])} if libraries.get("tool_catalog") else set()
        # Tool catalog is an explicitly registered original, not its surrounding Home.
        for file in self.files:
            if not file.is_file() or file.is_relative_to(self.data):
                raise ValueError(f"Invalid registered tool catalog: {file}")
        self.watch_roots = sorted(self.roots | {f.parent for f in self.files})
        self.watch_roots = [r for r in self.watch_roots
                            if not any(r != other and r.is_relative_to(other) for other in self.watch_roots)]

    def allows(self, path):
        path = Path(path).absolute()
        if path.is_relative_to(self.data):
            return False
        if path in self.files:
            return not path.is_symlink()
        if any(path.is_relative_to(b) for b in self.blocked):
            return False
        for root in self.roots:
            if path.is_relative_to(root):
                parts = path.relative_to(root).parts
                if any(p.casefold() in EXCLUDED or p.startswith(".") for p in parts):
                    return False
                if path.name.casefold().endswith(TEMP_SUFFIXES):
                    return False
                # Never follow a junction/symlink out of the registered originals.
                for candidate in (path, *path.parents):
                    if candidate == root:
                        break
                    try:
                        attributes = candidate.lstat()
                    except FileNotFoundError:
                        continue
                    if candidate.is_symlink() or getattr(attributes, "st_file_attributes", 0) & 0x400:
                        return False
                return True
        return False

    def originals(self, selected, *, defer=None):
        selected = Path(selected)
        if selected not in self.watch_roots:
            try:
                if selected.is_file():
                    if self.allows(selected):
                        yield selected.resolve()
                    return
            except OSError as exc:
                if defer and defer(selected, exc):
                    return
                raise
        # A file-only tool catalog subscription must not walk its containing Home.
        if selected not in self.roots and not self.allows(selected):
            for file in self.files:
                if file.is_relative_to(selected):
                    try:
                        if file.is_file():
                            yield file
                    except OSError as exc:
                        if not defer or not defer(file, exc):
                            raise
            return
        def fail(error):
            raise error
        for directory, dirs, files in os.walk(selected, onerror=fail, followlinks=False):
            base = Path(directory)
            dirs[:] = [d for d in dirs if self.allows(base / d)]
            for name in files:
                file = base / name
                try:
                    if self.allows(file):
                        yield file.resolve()
                except OSError as exc:
                    if not defer or not defer(file, exc):
                        raise


class WatcherAlreadyRunning(RuntimeError):
    pass


@contextmanager
def single_watcher(data):
    import msvcrt
    path = data / "content/watch.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        if path.stat().st_size == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise WatcherAlreadyRunning("content watch already owns this installation") from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class ContentWatcher:
    def __init__(self, scope, *, subscription=DirectorySubscription, emit=lambda event: None,
                 settle_seconds=0.3, rules=None, mint=None):
        self.scope, self.subscription, self.emit = scope, subscription, emit
        self.settle_seconds = settle_seconds
        self.streams, self.pending, self.retry_at = {}, {}, {}
        self.read_delays = {}
        self.journal_due = 0.0
        self.stop = None
        self.identities = {}
        self.next_health = 0.0
        self.rules = rules
        self.mint = mint
        self.rules_due = None
        self.last_rules = None
        self.rules_ok = True
        self.content_roots = set(scope.watch_roots)

    def defer_read(self, file, exc):
        winerror = getattr(exc, "winerror", None)
        if winerror not in (32, 33) and exc.errno != errno.EACCES:
            return False
        now = time.monotonic()
        if file in self.read_delays and self.pending.get(file, 0) > now:
            return True
        delay = min(60, self.read_delays.get(file, 0) * 2 or 1)
        self.read_delays[file] = delay
        self.pending[file] = now + delay
        self.emit({"event": "read_deferred", "path": str(file), "errno": exc.errno,
                   "winerror": winerror, "retry_seconds": delay})
        return True

    def reconcile(self, paths):
        seen = set()
        remaining = iter(paths)
        for selected in remaining:
            try:
                for file in self.scope.originals(selected, defer=self.defer_read):
                    if file in seen:
                        continue
                    seen.add(file)
                    # A directory rescan must also respect a file's retry deadline.
                    if file in self.read_delays and self.pending.get(file, 0) > time.monotonic():
                        continue
                    try:
                        before = file.stat()
                        # A save tells readers where to look. Stage delivery
                        # preserves the exact bytes only when someone hands off
                        # this version. A same-size edit must still be noticed.
                        version = original_version(file)
                        after = file.stat()
                    except FileNotFoundError:
                        continue  # Atomic replacement/removal; final path event follows.
                    except OSError as exc:
                        if self.defer_read(file, exc):
                            continue
                        if self.rules is not None and self.rules.accepts(file):
                            self.rules_due = time.monotonic()
                            continue
                        raise
                    if (before.st_mtime_ns, before.st_size, before.st_ino) != (after.st_mtime_ns, after.st_size, after.st_ino):
                        self.pending[file] = time.monotonic() + self.settle_seconds
                        continue
                    try:
                        with changes_db(self.scope.data) as db:
                            record_version(db, str(file), version, "original", "watcher")
                    except sqlite3.OperationalError as error:
                        if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                            raise
                        # A failed directory scan also owns its unvisited children.
                        # Replay the original selection, never the stale bytes.
                        self.journal_due = time.monotonic() + 1
                        self.pending[selected] = self.journal_due
                        self.pending.update(dict.fromkeys(remaining, self.journal_due))
                        self.emit({"event": "journal_deferred", "path": str(file),
                                   "error": str(error), "retry_seconds": 1})
                        return
                    if self.read_delays.pop(file, None):
                        self.emit({"event": "read_recovered", "path": str(file)})
            except FileNotFoundError:
                continue  # Removed directory; any replacement is subscribed already.

    def connect(self, root):
        identity = root.stat().st_ino
        if root in self.content_roots:
            self.streams[root] = self.subscription(root)
        else:
            self.streams[root] = DirectorySubscription(root, recursive=False)
        self.identities[root] = identity

    def subscribe_rules(self, now):
        directories = self.rules.directories() if self.rules is not None else set()
        if self.mint is not None:
            directories = set(directories) | self.mint.directories()
        extra = {directory for directory in directories
                 if not any(directory.is_relative_to(root) for root in self.content_roots)}
        existing = (self.streams.keys() | self.retry_at.keys()) - self.content_roots
        for root in existing - extra:
            if root in self.streams:
                self.streams.pop(root).close()
            self.retry_at.pop(root, None)
            self.identities.pop(root, None)
        opened = False
        for root in sorted(extra - existing):
            try:
                self.connect(root)
                opened = True
            except OSError as exc:
                self.retry_at[root] = now + 1
                self.emit({"event": "disconnected", "root": str(root), "error": str(exc)})
        return opened

    def wait_for_journal(self, error):
        self.emit({"event": "mint_deferred", "error": str(error), "retry_seconds": 1})
        return self.stop is not None and not self.stop.wait(1)

    def poll_mint(self, now, *, refresh=False):
        if now < self.journal_due:
            return
        try:
            with mint_journal_wait(self.wait_for_journal):
                if refresh:
                    self.mint.refresh()
                else:
                    self.mint.step(monotonic=now)
        except JournalBusy:
            # Stop or a single nonresident step. Preserve existing reservations.
            self.mint.invalidate()
            self.journal_due = time.monotonic() + 1
        else:
            self.journal_due = 0

    def refresh_rules(self, now):
        if self.rules is not None:
            self.rules.refresh()
        if self.mint is not None:
            self.poll_mint(now, refresh=True)
        opened = self.subscribe_rules(now)
        if self.mint is not None and opened:
            # Re-read after subscriptions are queued; a save between the first
            # snapshot and opening a directory handle must not be lost.
            self.mint.invalidate()

    def sync_rules(self, now):
        result, retry = self.rules.reconcile(apply=True)
        self.rules_ok = result["ok"]
        self.rules_due = now + 1 if retry else None
        rows = result["targets"]
        signature = [{**row, "status": "in-sync"} if row["status"] == "updated" else row for row in rows]
        if signature != self.last_rules or any(row["status"] == "updated" for row in rows):
            self.emit(result)
        self.last_rules = signature

    def reconcile_root_event(self, root, now):
        if self.mint is not None:
            self.mint.invalidate()
        if root in self.content_roots:
            self.pending[root] = now
        self.schedule_rules_for_root(root, now)

    def schedule_rules_for_root(self, root, now):
        if self.rules is not None and any(path.is_relative_to(root) for path in self.rules.directories()):
            self.rules_due = now

    def start(self):
        started = False
        try:
            if not self.content_roots and self.rules is None and self.mint is None:
                raise ValueError("No registered content roots")
            now = time.monotonic()
            for root in self.scope.watch_roots:
                try:
                    self.connect(root)
                except OSError as exc:
                    self.retry_at[root] = now + 1
                    self.emit({"event": "disconnected", "root": str(root), "error": str(exc)})
            if self.rules is not None or self.mint is not None:
                # Queue registry notifications before taking the first registry snapshot.
                self.subscribe_rules(now)
                self.refresh_rules(now)
            self.emit({"event": "subscribed", "roots": [str(r) for r in self.streams]})
            if self.rules is not None:
                self.sync_rules(time.monotonic())
            self.reconcile(sorted(self.content_roots & self.streams.keys()))
            if self.mint is not None:
                self.poll_mint(time.monotonic())
            self.emit({"event": "ready"})
            started = True
        finally:
            if not started:
                self.close()

    def disconnected(self, root, error, now):
        stream = self.streams.pop(root)
        stream.close()
        self.retry_at[root] = now + 1
        self.emit({"event": "disconnected", "root": str(root), "error": str(error)})

    def step(self):
        now = time.monotonic()
        for root, stream in list(self.streams.items()):
            try:
                for path in stream.poll():
                    if self.mint is not None:
                        self.mint.changed(path)
                    if self.rules is not None and self.rules.accepts(path):
                        self.rules_due = now + self.settle_seconds
                    if root in self.content_roots and path not in self.read_delays:
                        try:
                            if self.scope.allows(path):
                                self.pending[path] = now + self.settle_seconds
                        except OSError as exc:
                            if path == root or not self.defer_read(path, exc):
                                raise
                if now >= self.next_health and root.stat().st_ino != self.identities[root]:
                    raise OSError("Registered directory was replaced")
            except Overflow:
                self.reconcile_root_event(root, now)
                self.emit({"event": "overflow", "root": str(root)})
            except OSError as exc:
                self.disconnected(root, exc, now)
                self.schedule_rules_for_root(root, now)
        if now >= self.next_health:
            self.next_health = now + 1
        for root, due in list(self.retry_at.items()):
            if now < due:
                continue
            try:
                self.connect(root)
            except OSError:
                self.retry_at[root] = now + 1
                continue  # Disconnected status remains visible until actual re-subscription.
            del self.retry_at[root]
            self.reconcile_root_event(root, now)
            self.emit({"event": "reconnected", "root": str(root)})
        if self.rules_due is not None and self.rules_due <= now:
            self.refresh_rules(now)
            self.sync_rules(now)
        due = [p for p, deadline in self.pending.items() if deadline <= now and now >= self.journal_due]
        for path in due:
            del self.pending[path]
        self.reconcile(due)
        for path in due:
            if path not in self.pending:
                self.read_delays.pop(path, None)
        if self.mint is not None and now >= self.journal_due:
            # A registered TODO edit needs no registry or directory resubscription.
            if self.mint.dirty and not self.mint.changed_homes:
                self.refresh_rules(now)
            self.poll_mint(now)

    def close(self):
        errors = []
        for stream in self.streams.values():
            try:
                stream.close()
            except OSError as exc:
                errors.append(str(exc))
        self.streams.clear()
        if errors:
            raise OSError("; ".join(errors))

    def next_wait(self):
        """Time until the next native event deadline, bounded by health/mint ticks."""
        now = time.monotonic()
        journal_gate = self.journal_due if self.journal_due > now else 0
        deadlines = [self.next_health]
        # Pending reads and Mint cannot execute while the journal gate is active.
        deadlines.extend(max(deadline, journal_gate) for deadline in self.pending.values())
        deadlines.extend(self.retry_at.values())
        if self.rules_due is not None:
            deadlines.append(self.rules_due)
        if journal_gate:
            deadlines.append(journal_gate)
        if self.mint is not None:
            deadlines.append(max(getattr(self.mint, "next_tick", 0), journal_gate))
        return max(0.0, min(deadlines) - now)

    def wait(self, timeout):
        """Block on native subscription events until an event or deadline."""
        if timeout <= 0:
            return False
        return wait_any(self.streams.values(), timeout)

    def run(self, stop):
        self.stop = stop
        with single_watcher(self.scope.data):
            self.start()
            try:
                while not stop.is_set():
                    self.step()
                    if stop.is_set():
                        break
                    self.wait(self.next_wait())
            finally:
                final_roots = sorted(self.content_roots & self.streams.keys())
                self.close()
            # After native I/O has completed, record final readable originals.
            # Later changes belong to the next startup reconciliation.
            self.pending.clear()
            if self.rules is not None:
                self.rules.refresh()
                self.sync_rules(time.monotonic())
            self.reconcile(final_roots)
            result = {"ok": not self.retry_at and not self.pending and self.rules_ok,
                      "event": "stopped", "disconnected": [str(r) for r in self.retry_at],
                      "unsettled": [str(p) for p in self.pending]}
            if self.rules is not None:
                result["rules_ok"] = self.rules_ok
            self.emit(result)
            return result
