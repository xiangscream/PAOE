"""Installation-scoped Windows content observer, sharing stage-delivery versions."""

from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
import errno
import math
import os
import sqlite3
import time

from paos_content import (JournalBusy, changes_db, mint_journal_wait, observer_notifications,
                          observer_seq, record_version, original_version)
from paos_agents_common import project_roots
from paos_registry import ProjectRegistry
from paos_installation import effective_data_root, load_installation_descriptor
from paos_library import load_library_roots
from paos_workstation import posix_windows_drive_locator
from paos_content_watch_win32 import (
    DirectorySubscription, Overflow, close_event, create_manual_event, set_event, wait_any,
)


EXCLUDED = frozenset({"data", "workstations", "mailbox", "history", "archive", "archives",
                      "private-data", "node_modules", "__pycache__", ".git", ".obsidian",
                      ".paos", ".venv", "venv"})
TEMP_SUFFIXES = (".tmp", ".temp", ".swp", ".swo", "~")


def local(raw):
    return Path(posix_windows_drive_locator(str(raw))).expanduser().resolve()


class ContentScope:
    def __init__(self, installation):
        self.installation = Path(installation).resolve()
        descriptor = load_installation_descriptor(self.installation)
        self.data = effective_data_root(descriptor).resolve()
        config = descriptor.get("library_roots_config")
        self.config_files = {self.installation}
        self.registry_dir = self.data / "project-registry" / "projects"
        if config:
            self.config_files.add(local(config))
        self.blocked = [self.data]
        if descriptor.get("rooter_home"):
            self.blocked.append(local(descriptor["rooter_home"]))
        projects, _ = project_roots(Path(installation), descriptor)
        self.projects = projects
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
        # A Home is private. Subscribe through the existing recursive project
        # stream, but admit only the exact registered TODO, even on rescan.
        registry = ProjectRegistry(self.installation)
        self.todos = {}
        for pid, root in projects.items():
            if root in self.roots:
                for who in registry.read_record(pid)["homes"]:
                    self.todos[root / "Workstations" / who / "TODO.md"] = (pid, who)
        if descriptor.get("rooter_home"):
            self.todos[local(descriptor["rooter_home"]) / "TODO.md"] = ("", "rooter-001")
        self.files.update(self.todos)
        self.watch_roots = sorted(self.roots | {f.parent for f in self.files})
        self.watch_roots = [r for r in self.watch_roots
                            if not any(r != other and r.is_relative_to(other) for other in self.watch_roots)]

    def allows(self, path):
        path = Path(path).absolute()
        if path.is_relative_to(self.data):
            return False
        if path in self.files:
            return path.resolve() == path and not path.is_symlink()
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
        # os.walk deliberately prunes Workstations. Check named exceptions
        # directly, without ever walking a private Home or following a junction.
        for file in self.files:
            if file.is_relative_to(selected):
                try:
                    if self.allows(file) and file.is_file():
                        yield file
                except OSError as exc:
                    if not defer or not defer(file, exc):
                        raise
        if selected not in self.roots and not self.allows(selected):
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
        self.streams, self.parents, self.pending, self.retry_at = {}, {}, {}, {}
        self.read_delays = {}
        # A scan can be replayed from the file. A submitted reminder cannot.
        # Keep the two retry deadlines independent, including the native wait.
        self.deferred_writes = set()
        self.file_retry = 0.0
        self.mint_retry = 0.0
        self.stop = None
        self._stop_proxy = None
        self.identities = {}
        # Compatibility hook for an explicit replacement check; never periodic.
        self.next_health = math.inf
        self.rules = rules
        self.mint = mint
        self.rules_due = None
        self.last_rules = None
        self.rules_ok = True
        self.content_roots = set(scope.watch_roots)
        self.data_root = getattr(scope, 'data', None)
        self.config_files = set(getattr(scope, 'config_files', ()))
        self.scope_due = None
        self.scope_retry_at = None
        self.subscriptions_due = None
        self.mint_event = False
        self.mint_event_roots = set()
        self.content_signal_seen = 0
        self.watch_runtime = False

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

    def scan_timeout(self):
        """Let SQLite absorb short contention only until the next known appointment."""
        # A changed TODO can contain an immediately due timer. Evaluate it
        # before spending the normal write budget on a replayable scan.
        if getattr(self.mint, 'dirty', False):
            return 0
        tick = getattr(self.mint, 'next_tick', None)
        if tick is None:
            return 5
        return min(5, max(0, tick - time.monotonic()))

    def reconcile(self, paths, *, final=False):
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
                        timeout = 5 if final else self.scan_timeout()
                        with changes_db(self.scope.data, notify=False, timeout=timeout) as db:
                            record_version(db, str(file), version, "original", "watcher")
                    except sqlite3.OperationalError as error:
                        if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                            raise
                        # A failed directory scan also owns its unvisited children.
                        # Replay the original selection, never the stale bytes.
                        self.file_retry = time.monotonic() + 1
                        for path in (selected, *remaining):
                            self.pending.setdefault(path, 0)
                            self.deferred_writes.add(path)
                        self.emit({"event": "journal_deferred", "path": str(file),
                                   "error": str(error), "retry_seconds": 1})
                        return
                    if self.read_delays.pop(file, None):
                        self.emit({"event": "read_recovered", "path": str(file)})
            except FileNotFoundError:
                continue  # Removed directory; any replacement is subscribed already.

    def connect(self, root):
        identity = root.stat().st_ino
        mail_root = self.data_root / "mail" if self.data_root is not None else None
        if root in self.content_roots or root == mail_root:
            self.streams[root] = self.subscription(root)
        else:
            self.streams[root] = DirectorySubscription(root, recursive=False)
        self.identities[root] = identity

    def extra_directories(self):
        directories = set()
        if self.rules is not None:
            directories.update(self.rules.directories())
        if self.mint is not None:
            directories.update(self.mint.directories())
            if self.watch_runtime:
                directories.update(getattr(self.mint, "event_directories", lambda: set())())
        if self.watch_runtime and self.data_root is not None and self.data_root.is_dir():
            # Watch the parent only while a runtime subdirectory is still missing;
            # otherwise unrelated children (tmp/logs) would wake the observer.
            required = {self.data_root / name for name in ("content", "mail", "contact", "mint-paused")}
            if not all(directory.is_dir() for directory in required):
                directories.add(self.data_root)
        registration = getattr(self.scope, "registry_dir", None)
        if registration is not None and registration.is_dir():
            directories.add(registration)
        for config in self.config_files:
            if config.parent.is_dir():
                directories.add(config.parent)
        # Directories inside a watched content root are already observed there.
        return {directory for directory in directories
                if not any(directory == root or directory.is_relative_to(root) for root in self.content_roots)}

    def subscribe_rules(self, now):
        extra = self.extra_directories()
        event_dirs = set()
        if self.mint is not None and self.watch_runtime:
            event_dirs.update(getattr(self.mint, "event_directories", lambda: set())())
        self.mint_event_roots = {root for root in extra if root in event_dirs}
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

    def sync_parents(self, now):
        """Watch each content root's parent so replacement/deletion is an event."""
        desired = {root.parent for root in self.content_roots
                   if root.parent != root and root.parent not in self.content_roots}
        errors = []
        for parent in list(self.parents):
            if parent not in desired:
                stream = self.parents.pop(parent)
                try:
                    stream.close()
                except OSError as exc:
                    errors.append(str(exc))
        for parent in sorted(desired - self.parents.keys()):
            try:
                self.parents[parent] = DirectorySubscription(parent, recursive=False)
            except OSError as exc:
                self.emit({"event": "parent_unwatched", "parent": str(parent), "error": str(exc)})
        for error in errors:
            self.emit({"event": "parent_close_error", "error": error})

    def poll_mint(self, now, *, refresh=False):
        if now < self.mint_retry:
            return False
        timers_only = bool(self.deferred_writes) and not refresh
        earliest_retry = time.monotonic() + 1

        def wait_for_journal(error):
            nonlocal earliest_retry
            # An independent timer must still reserve before sending. Count
            # SQLite's own busy wait toward the one-second retry interval.
            # The connection retries only the blocked statement, never send().
            delay = max(0, earliest_retry - time.monotonic()) if timers_only and self.stop is not None else 1
            self.emit({"event": "mint_deferred", "error": str(error), "retry_seconds": delay})
            if self.stop is None or self.stop.wait(delay):
                return False
            earliest_retry = time.monotonic() + 1
            return True

        try:
            with mint_journal_wait(wait_for_journal):
                if refresh:
                    self.mint.refresh()
                elif timers_only:
                    # Each returned row is a committed receipt in the same
                    # database. Retry the scan on the next pass, respecting
                    # any newer editor settle or per-file read deadlines.
                    if self.mint.step(monotonic=now, timers_only=True):
                        self.file_retry = 0
                else:
                    self.mint.step(monotonic=now)
        except JournalBusy:
            # Stop or a single nonresident step. Preserve existing reservations.
            self.mint.invalidate()
            self.mint_retry = time.monotonic() + 1
            return False
        else:
            self.mint_retry = 0
            return True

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
        registration = getattr(self.scope, "registry_dir", None)
        if registration and registration.is_relative_to(root):
            self.scope_due = now
        if self.mint is not None:
            self.mint.invalidate()
        if root in self.content_roots:
            self.pending[root] = now
        self.schedule_rules_for_root(root, now)

    def schedule_rules_for_root(self, root, now):
        if self.rules is not None and any(path.is_relative_to(root) for path in self.rules.directories()):
            self.rules_due = now

    def root_identity_changed(self, root):
        try:
            return root.stat().st_ino != self.identities.get(root)
        except OSError:
            return True

    def root_changed(self, root, now):
        stream = self.streams.pop(root, None)
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
        self.identities.pop(root, None)
        self.retry_at[root] = now
        self.emit({"event": "disconnected", "root": str(root),
                   "error": "Registered directory changed or was replaced"})

    def refresh_scope(self, now):
        if not hasattr(self.scope, "installation"):
            self.scope_due = self.scope_retry_at = None
            return False
        try:
            scope = ContentScope(self.scope.installation)
        except (OSError, ValueError) as exc:
            self.scope_due = None
            self.scope_retry_at = now + 1
            self.emit({"event": "config_error", "error": str(exc), "retry_seconds": 1})
            return False
        old_roots, new_roots = self.content_roots, set(scope.watch_roots)
        added_files = scope.files - self.scope.files
        self.scope, self.content_roots = scope, new_roots
        self.config_files = set(getattr(scope, "config_files", ()))
        previous_data = self.data_root
        self.data_root = getattr(scope, "data", self.data_root)
        if self.data_root != previous_data and self.data_root is not None:
            self.content_signal_seen = observer_seq(self.data_root)
        for root in old_roots - new_roots:
            stream = self.streams.pop(root, None)
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
            self.identities.pop(root, None)
            self.retry_at.pop(root, None)
        self.pending = {path: due for path, due in self.pending.items()
                        if not any(path == root or path.is_relative_to(root) for root in old_roots - new_roots)}
        self.read_delays = {path: delay for path, delay in self.read_delays.items()
                            if not any(path == root or path.is_relative_to(root) for root in old_roots - new_roots)}
        # Registering a seat can leave the project root unchanged.
        for file in added_files:
            self.pending[file] = now + self.settle_seconds
        for root in sorted(new_roots - old_roots):
            try:
                self.connect(root)
            except OSError as exc:
                self.retry_at[root] = now + 1
                self.emit({"event": "disconnected", "root": str(root), "error": str(exc)})
            else:
                self.reconcile_root_event(root, now)
        self.sync_parents(now)
        self.subscribe_rules(now)
        if self.mint is not None:
            self.mint.invalidate()
        self.scope_due = self.scope_retry_at = None
        self.emit({"event": "config_reloaded", "roots": [str(root) for root in sorted(new_roots)]})
        return True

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
            self.sync_parents(now)
            if self.rules is not None or self.mint is not None:
                # Queue notifications before taking the first snapshot.
                self.subscribe_rules(now)
                self.refresh_rules(now)
            self.emit({"event": "subscribed", "roots": [str(r) for r in self.streams]})
            if self.rules is not None:
                self.sync_rules(time.monotonic())
            self.reconcile(sorted(self.content_roots & self.streams.keys()))
            # Finish startup Mint snapshots before subscribing runtime directories;
            # their writes are internal, while the final Mint step below reads all
            # current state. Subscribe runtime inputs before that step so a commit
            # concurrent with or after its read keeps its event.
            if self.mint is not None and getattr(self.mint, "dirty", False):
                self.poll_mint(time.monotonic(), refresh=True)
            self.watch_runtime = True
            self.subscribe_rules(time.monotonic())
            if self.data_root is not None:
                self.content_signal_seen = observer_seq(self.data_root)
            if self.mint is not None:
                self.poll_mint(time.monotonic())
            self.subscriptions_due = None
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
        content_db_event = False
        for parent, stream in list(self.parents.items()):
            try:
                for path in stream.poll():
                    if path in self.content_roots and self.root_identity_changed(path):
                        self.root_changed(path, now)
            except Overflow:
                self.emit({"event": "overflow", "root": str(parent), "scope": "parent"})
                for root in list(self.content_roots):
                    if root.parent == parent:
                        self.root_changed(root, now)
            except OSError as exc:
                self.parents.pop(parent, None)
                try:
                    stream.close()
                except OSError:
                    pass
                self.emit({"event": "disconnected", "root": str(parent), "error": str(exc),
                           "scope": "parent"})
        for root, stream in list(self.streams.items()):
            try:
                for path in stream.poll():
                    if path in self.config_files or (
                            self.data_root is not None
                            and path.parent == self.data_root / "project-registry" / "projects"
                            and path.suffix.lower() == ".json"):
                        self.scope_due = now
                        if self.rules is not None:
                            self.rules_due = now + self.settle_seconds
                    if path in self.content_roots and path != root:
                        if self.root_identity_changed(path):
                            self.root_changed(path, now)
                        continue
                    if self.mint is not None:
                        self.mint.changed(path)
                    if self.rules is not None and self.rules.accepts(path):
                        self.rules_due = now + self.settle_seconds
                    data_event = self.data_root is not None and (
                        path == self.data_root or path.is_relative_to(self.data_root))
                    if root in self.mint_event_roots and not data_event:
                        self.mint_event = True
                    if data_event:
                        if path.parent == self.data_root:
                            if path.name in {"content", "mail", "contact", "mint-paused"}:
                                if (path not in self.streams
                                        and not any(path == root or path.is_relative_to(root)
                                                    for root in self.content_roots)):
                                    self.subscriptions_due = now
                                if path.name == "content":
                                    content_db_event = True
                                else:
                                    self.mint_event = True
                        else:
                            parts = path.relative_to(self.data_root).parts
                            if parts and parts[0] == "content":
                                content_db_event = True
                            elif parts and parts[0] in {"mail", "contact", "mint-paused"}:
                                self.mint_event = True
                    if root in self.content_roots and path not in self.read_delays:
                        try:
                            if self.scope.allows(path):
                                self.pending[path] = now + self.settle_seconds
                        except OSError as exc:
                            if path == root or not self.defer_read(path, exc):
                                raise
                if (now >= self.next_health and root in self.content_roots
                        and root.stat().st_ino != self.identities[root]):
                    raise OSError("Registered directory was replaced")
            except Overflow:
                if root in self.content_roots:
                    self.reconcile_root_event(root, now)
                else:
                    if self.mint is not None and (root in self.mint_event_roots
                            or (self.data_root is not None and root.is_relative_to(self.data_root))):
                        self.mint.invalidate()
                        self.mint_event = True
                    if (root == getattr(self.scope, "registry_dir", None) or
                            any(config.is_relative_to(root) for config in self.config_files)):
                        self.scope_due = now
                    self.subscriptions_due = now
                    self.schedule_rules_for_root(root, now)
                self.emit({"event": "overflow", "root": str(root)})
            except OSError as exc:
                self.disconnected(root, exc, now)
                if root in self.content_roots:
                    self.schedule_rules_for_root(root, now)
                elif root in self.mint_event_roots and self.mint is not None:
                    self.mint.invalidate()
        if content_db_event and self.data_root is not None:
            seq = observer_seq(self.data_root)
            if seq != self.content_signal_seen:
                self.content_signal_seen = seq
                self.mint_event = True
        if now >= self.next_health:
            self.next_health = math.inf
        if ((self.scope_due is not None and self.scope_due <= now)
                or (self.scope_retry_at is not None and self.scope_retry_at <= now)):
            self.refresh_scope(now)
        if self.subscriptions_due is not None and self.subscriptions_due <= now:
            self.subscriptions_due = None
            self.subscribe_rules(now)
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
            if self.mint is not None:
                self.mint_event = True
        can_scan = now >= self.file_retry
        due = [p for p, deadline in self.pending.items() if can_scan and deadline <= now]
        for path in due:
            del self.pending[path]
        self.reconcile(due)
        if self.deferred_writes:
            self.deferred_writes.intersection_update(self.pending)
            if not self.deferred_writes:
                # A timer-only pass may have consumed the notification. Re-read
                # CAT, stages and dependent work exactly once after recovery.
                self.mint_event = True
        for path in due:
            if path not in self.pending:
                self.read_delays.pop(path, None)
        if self.mint is not None and now >= self.mint_retry:
            tick = getattr(self.mint, "next_tick", None)
            due_mint = self.mint_event or getattr(self.mint, "dirty", False) or bool(getattr(self.mint, "changed_homes", None))
            if isinstance(tick, (int, float)):
                due_mint = due_mint or now >= tick
            if due_mint:
                # A registered TODO edit needs no registry resubscription.
                if getattr(self.mint, "dirty", False) and not getattr(self.mint, "changed_homes", None):
                    self.refresh_rules(now)
                if self.poll_mint(now):
                    self.mint_event = False

    def close(self):
        errors = []
        for streams in (self.streams, self.parents):
            for stream in streams.values():
                try:
                    stream.close()
                except OSError as exc:
                    errors.append(str(exc))
            streams.clear()
        if errors:
            raise OSError("; ".join(errors))

    def next_wait(self):
        """Seconds to the nearest real deadline, or None to wait for an event."""
        now = time.monotonic()
        mint_gate = self.mint_retry if self.mint_retry > now else 0
        deadlines = []
        if math.isfinite(self.next_health):
            deadlines.append(self.next_health)
        deadlines.extend(max(deadline, self.file_retry) for deadline in self.pending.values())
        deadlines.extend(self.retry_at.values())
        if self.rules_due is not None:
            deadlines.append(self.rules_due)
        if self.scope_due is not None:
            deadlines.append(self.scope_due)
        if self.scope_retry_at is not None:
            deadlines.append(self.scope_retry_at)
        if self.subscriptions_due is not None:
            deadlines.append(self.subscriptions_due)
        if mint_gate:
            deadlines.append(mint_gate)
        if self.mint is not None:
            mint_tick = getattr(self.mint, "next_tick", None)
            if isinstance(mint_tick, (int, float)) and math.isfinite(mint_tick):
                deadlines.append(max(mint_tick, mint_gate))
        return max(0.0, min(deadlines) - now) if deadlines else None

    def wait(self, timeout):
        """Block on native events and the stop signal until an event or deadline."""
        if timeout is not None and timeout <= 0:
            return False
        streams = [*self.streams.values(), *self.parents.values()]
        if self._stop_proxy is not None:
            streams.append(self._stop_proxy)
        return wait_any(streams, timeout)

    @contextmanager
    def _stop_signal(self, stop):
        """Release the native wait handle even when startup or draining fails."""
        self.stop = stop
        handle = create_manual_event()
        self._stop_proxy = SimpleNamespace(event=handle)
        bridge = Thread(target=lambda: (stop.wait(), set_event(handle)), daemon=True)
        try:
            bridge.start()
            yield
        finally:
            stop.set()
            if bridge.ident is not None:
                bridge.join()
            close_event(handle)
            self._stop_proxy = None

    def run(self, stop):
        with single_watcher(self.scope.data), self._stop_signal(stop):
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
            self.reconcile(final_roots, final=True)
            result = {"ok": not self.retry_at and not self.pending and self.rules_ok,
                      "event": "stopped", "disconnected": [str(r) for r in self.retry_at],
                      "unsettled": [str(p) for p in self.pending]}
            if self.rules is not None:
                result["rules_ok"] = self.rules_ok
            self.emit(result)
            return result
