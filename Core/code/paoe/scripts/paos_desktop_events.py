"""One Windows change subscription set shared by the open desktop views.

SSE carries invalidations and small deltas only. Nothing in this layer writes
a task, starts a worker or updates a reader's business consumption cursor.
"""
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
from queue import Empty, Full, Queue
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import quote

from paos_content_watch_win32 import (
    DirectorySubscription, Overflow, close_event, create_manual_event, set_event, wait_any,
)
from paos_content import db_path
from paos_activity import paths as activity_paths
from paos_contact import load_native_targets
from paos_workstation import WorkstationProblem
from paos_data_paths import contact_store_path
from paos_installation import effective_data_root, load_installation_descriptor
from paos_desktop_setup import records


def frame(event, value):
    return ('event: ' + event + '\ndata: ' + json.dumps(value, ensure_ascii=False,
            separators=(',', ':')) + '\n\n').encode('utf8')


def _end(queue):
    """Always enqueue the sentinel, even if a slow tab filled its buffer."""
    if queue.full():
        try:
            queue.get_nowait()
        except Empty:
            # The HTTP writer drained the buffer between full() and get_nowait().
            pass
    queue.put_nowait(None)


class Events:
    def __init__(self, app):
        self.app = app
        self.clients = set()
        self.activity = {}
        self.watches = {}
        self.lock = Lock()
        self.ready = Event()
        self.closed = False
        self.event = create_manual_event()
        self.thread = Thread(target=self._watch, name='PAOE desktop directory events', daemon=True)
        self.thread.start()

    @contextmanager
    def subscribe(self):
        queue = Queue(maxsize=128)
        with self.lock:
            if self.closed:
                raise ValueError('服务正在关闭')
            if not self.clients:
                self.ready.clear()
                set_event(self.event)
            self.clients.add(queue)
        try:
            if not self.ready.wait(10):
                raise TimeoutError('文件变化监听未就绪')
            yield queue
        finally:
            with self.lock:
                self.clients.discard(queue)
                if not self.clients and not self.closed:
                    set_event(self.event)

    def publish(self, event, value):
        data = frame(event, value)
        with self.lock:
            for queue in self.clients.copy():
                try:
                    queue.put_nowait(data)
                except Full:
                    # A stalled window must not stall writers or other windows.
                    # Closing this stream causes EventSource to re-open with a full snapshot.
                    self.clients.remove(queue)
                    _end(queue)

    def watch_file(self, path, event, read):
        """Share the Data subscription. No timer or new worker per plugin."""
        with self.lock:
            self.watches[event] = (path, read)

    def unwatch(self, prefix):
        with self.lock:
            self.watches = {k: v for k, v in self.watches.items() if not k.startswith(prefix)}

    def reconfigure(self):
        with self.lock:
            if self.closed or not self.clients:
                return
            self.ready.clear()
            set_event(self.event)
        if not self.ready.wait(10):
            raise TimeoutError('项目已登记，目录监听未就绪')

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            for queue in self.clients:
                _end(queue)
            set_event(self.event)
        self.thread.join()
        close_event(self.event)

    def _paths(self):
        install = self.app.installation
        cfg = load_installation_descriptor(install)
        if not cfg['configured']:
            return []
        self.data = effective_data_root(cfg)
        self.roots = {Path(record['root_path']): record['id'] for record in records(install)}
        self.rooter = Path(cfg['rooter_home']) if cfg.get('rooter_home') else None
        self.contacts = contact_store_path(install)
        self.journal = db_path(self.data)
        self.numbers = Path(cfg['agent_numbers_config']) if cfg.get('agent_numbers_config') else None
        paths = {self.data, *self.roots}
        if self.rooter:
            paths.add(self.rooter)
        # Some registered receiver logs live outside both the vault and Data.
        # Match exact local filenames; SSE carries only the changed Home IDs.
        try:
            targets = load_native_targets(self.data, installation_path=install) or {}
        except WorkstationProblem as exc:
            # Keep the Contact directory watched. A repaired file rebuilds the subscriptions.
            self.publish('service', {'error': exc.code})
            targets = {}
        self.activity = {p: who for who, target in targets.items()
                         for p in activity_paths(target, who, self.data) or () if p}
        paths.update(p.parent for p in self.activity if p.parent.is_dir())
        for path in paths:
            if path.is_dir() and not any(path != p and path.is_relative_to(p) for p in paths):
                yield path

    def _watch(self):
        from paos_content_watch_win32 import api
        while True:
            with self.lock:
                if self.closed:
                    self.ready.set()
                    return
                api().ResetEvent(self.event)
                live = bool(self.clients)
            with ExitStack() as stack:
                streams = []
                if live:
                    try:
                        for root in self._paths():
                            stream = DirectorySubscription(root)
                            stack.callback(stream.close)
                            streams.append(stream)
                    except (OSError, ValueError, RuntimeError) as exc:
                        self.publish('service', {'error': str(exc)})
                with self.lock:
                    if not wait_any([self], 0):
                        self.ready.set()
                while True:
                    wait_any([self, *streams], None)
                    if wait_any([self], 0):
                        break
                    try:
                        # Re-arm before combining the rest of the editor's rename
                        # burst. Without this, only the first record is in the buffer.
                        paths = set()
                        until = monotonic() + 0.05
                        while True:
                            paths.update(path for stream in streams for path in stream.poll())
                            left = until - monotonic()
                            if left <= 0 or not wait_any([self, *streams], left):
                                break
                            if wait_any([self], 0):
                                break
                        if wait_any([self], 0):
                            break
                        if self._changed(paths):
                            break
                    except Overflow:
                        self.publish('snapshot', {'changed': None})
                        self.publish('file_changed', {'pid': '', 'ref': ''})
                        break
                    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                        self.publish('service', {'error': str(exc)})
                        break

    def _changed(self, paths):
        data = self.data
        journal = self.journal
        registry = data/'project-registry/projects'
        rebound = self.contacts in paths
        changed = {self.activity[p] for p in paths if p in self.activity}
        rebuild = rebound or any(path.parent == registry and path.suffix == '.json' for path in paths)
        full = rebuild or self.numbers in paths
        if self.rooter and self.rooter/'TODO.md' in paths:
            changed.add('rooter-001')
        for path in paths:
            for root, pid in self.roots.items():
                if not path.is_relative_to(root):
                    continue
                parts = path.relative_to(root).parts
                if path in (root/'TEAM.md', root/'INDEX.md'):
                    full = True
                elif len(parts) == 3 and parts[0] == 'Workstations' and parts[2] == 'TODO.md':
                    changed.add(parts[1])
                elif len(parts) > 1 and parts[0] == 'Works' and not any(p.startswith('.') for p in parts):
                    if path.suffix.lower() in self.app.formats:
                        self.publish('file_changed', dict(pid=pid, ref=quote('/'.join(parts), safe='/')))
        if full or changed:
            self.publish('snapshot', {'changed': None if full else sorted(changed)})
        if rebound or journal in paths or Path(str(journal) + '-wal') in paths:
            delta = self.app.presence(rebound)
            if delta:
                self.publish('presence', delta)
        if data/'runtime/system-board/highlight.json' in paths:
            self.publish('highlight', self.app.highlight())
        if any(p.parent == data/'runtime/plugins' and p.suffix == '.json' for p in paths):
            self.publish('service', {'items': self.app.services.items()})
        with self.lock:
            watches = list(self.watches.items())
        for name, (path, read) in watches:
            if path in paths and path.resolve() == path:
                value = read(path) if path.is_file() else None
                self.publish(name, value)
        return rebuild
