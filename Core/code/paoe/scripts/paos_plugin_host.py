"""Dispatch trusted, installed desktop plugins. No project or UI folder supplies code.

Permissions gate host capabilities, not Python itself. Installing a plugin is
equivalent to installing local code. HTTP clients can only toggle existing IDs.
"""
from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
import json
import os
import re
import secrets
import stat
import sys
from threading import RLock

from paos_desktop_services import preferences, update_preferences
from paos_library import _atomic_write_text
from paos_local_writer import edit_file

ID = r'[a-z][a-z0-9-]{0,63}'
ROUTE = re.compile(r'/api/plugins/(' + ID + r')/([a-z0-9-]+(?:/[a-z0-9-]+)*)')
ORIGIN = re.compile(r'(?:chrome|edge)-extension://[a-p]{32}')
HEADER = 'X-PAOE-Extension-Token'
# Record faults in optional code on that plugin's settings row. An explicit
# SystemExit in a module initializer must not close the desktop.
LOAD_ERRORS = (OSError, ImportError, SyntaxError, ValueError, RuntimeError, LookupError,
               ArithmeticError, AttributeError, TypeError, NameError, AssertionError, SystemExit)


def local_path(path):
    """Reject a redirected file or ancestor, including Windows junctions."""
    # Resolving a missing tail during concurrent mkdir can yield a different
    # Windows spelling. Inspect the actual directory entries without following
    # links. Nothing can be a redirect below the first absent component.
    if not path.is_absolute() or '..' in path.parts:
        raise PermissionError('插件需要本机绝对路径')
    for part in (*reversed(path.parents), path):
        try:
            node = part.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(node.st_mode) or (os.name == 'nt' and node.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT):
            raise PermissionError('插件目录和文件不能重定向')
    return path


def read_json(path):
    """Briefly coordinate Windows readers with the same per-file replacement lock.

    Windows can refuse os.replace while a reader has the old file open. A
    missing file is still a pure read: never create its parent to take a lock.
    """
    if not path.is_file():
        return {}
    if os.name == 'nt':
        with edit_file(path):
            return preferences(path)
    return preferences(path)


def _file(root, name):
    path = root/name
    if path.resolve() != path or not path.is_file():
        raise FileNotFoundError(name)
    return path


def _manifest(folder):
    spec = preferences(_file(folder, 'plugin.json'))
    if not isinstance(spec, dict) or spec.get('id') != folder.name:
        raise ValueError('清单 id 与目录不一致')
    for key in ('name', 'version'):
        if not isinstance(spec.get(key), str) or not spec[key]:
            raise ValueError('清单缺少 ' + key)
    for key in ('permissions', 'slots', 'styles', 'extension_routes', 'subscriptions'):
        values = spec.setdefault(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError('清单字段无效 ' + key)
    for key, suffix in [('backend', 'py'), ('frontend', 'm?js')]:
        if key in spec and not re.fullmatch(r'[\w-]+\.' + suffix, spec[key]):
            raise ValueError('入口文件名无效')
    if any(not re.fullmatch(r'[\w-]+\.css', name) for name in spec['styles']):
        raise ValueError('样式文件名无效')
    # Management endpoints can never be made public through a manifest.
    if any(route.split(' ')[-1] in ('toggle', 'extension-pair') for route in spec['extension_routes']):
        raise ValueError('扩展不能访问管理入口')
    return spec


class Context:
    """Per-plugin services. Event names are always scoped by the host."""

    def __init__(self, host, spec):
        self.host = host
        self.spec = spec
        self.installation = host.app.installation
        self.readonly = host.app.readonly
        self.port = host.port

    @property
    def data(self):
        return self.host.app.data

    def _event(self, name):
        if not re.fullmatch(ID, name):
            raise ValueError('事件名无效')
        return 'plugin:' + self.spec['id'] + ':' + name

    def require(self, permission):
        if permission not in self.spec['permissions']:
            raise PermissionError('未声明插件权限 ' + permission)

    def emit(self, name, payload):
        """Publish a small SSE update to this installation's open windows."""
        self.host.app.events.publish(self._event(name), payload)

    def watch_file(self, path, name):
        """Forward changes to one JSON file from the existing directory stream."""
        self.require('events:watch')
        if path.suffix != '.json' or not path.is_relative_to(self.data):
            raise ValueError('只监听本机数据目录内的 JSON')
        self.host.app.events.watch_file(local_path(path), self._event(name), read_json)

    def offer(self, name, payload):
        """Offer a local event to enabled listeners. No listener means no delivery."""
        self.require('events:offer')
        if self.readonly:
            raise PermissionError('只读模式')
        return self.host.offer(self._event(name), payload)

    def pair(self):
        """Keep the extension credential out of the manifest and regular state."""
        self.require('extension')
        if self.readonly:
            raise PermissionError('只读模式')
        path = self.host.pair_file(self.spec['id'])
        # Two desktop processes can pair against the same installation. Lock
        # before checking for a credential, not just before writing a new one.
        with edit_file(path):
            token = preferences(path).get('token')
            if not token:
                token = secrets.token_urlsafe(32)
                _atomic_write_text(path, json.dumps({'token': token}))
            return token


class PluginHost:
    """One host per server. Client requests cannot install or import a path."""

    def __init__(self, app, root, port):
        self.app, self.root, self.port = app, root, port
        self.lock = RLock()
        self.rows, self.loaded = {}, {}
        if root.is_dir() and root.resolve() == root:
            for folder in sorted(root.iterdir()):
                if re.fullmatch(ID, folder.name) and folder.is_dir():
                    self._load(folder.name)

    def _load(self, key):
        folder = self.root/key
        row = dict(id=key, name=key, enabled=False)
        self.rows[key] = row
        try:
            spec = _manifest(folder)
            row.update(spec, enabled=False)
            row.pop('error', None)
            if not self.app.initialized or read_json(self.settings).get(key, True) is not True:
                return
            if 'backend' in spec:
                ctx = Context(self, spec)
                # An isolated package permits relative imports without adding
                # the plugin folder to the core's Python search path.
                package = f'_desktop_{id(self)}_{key}'
                source = _file(folder, spec['backend'])
                loader = spec_from_file_location(package, source, submodule_search_locations=[str(folder)])
                module = module_from_spec(loader)
                sys.modules[package] = module
                loader.loader.exec_module(module)
                if not callable(module.handle):
                    raise ValueError('插件缺少 handle 入口')
                if hasattr(module, 'register'):
                    module.register(ctx)
                self.loaded[key] = (module, ctx)
            row['enabled'] = True
        except LOAD_ERRORS as exc:
            self._unload(key)
            row['error'] = f'{type(exc).__name__} · {exc}'

    def _unload(self, key):
        self.app.events.unwatch('plugin:' + key + ':')
        self.loaded.pop(key, None)
        prefix = f'_desktop_{id(self)}_{key}'
        for name in tuple(sys.modules):
            if name == prefix or name.startswith(prefix + '.'):
                sys.modules.pop(name, None)

    @property
    def settings(self):
        return local_path(self.app.data/'runtime/desktop/plugins.json')

    def pair_file(self, key):
        return local_path(self.settings.parent/key/'pair.json')

    def close(self):
        with self.lock:
            for key in tuple(self.loaded):
                self._unload(key)

    def initialized(self):
        """Activate plugins after the first setup, when Data has a real owner."""
        with self.lock:
            for key, row in self.rows.items():
                if not row['enabled'] and not row.get('error'):
                    self._load(key)

    def _enabled(self, key):
        if not self.rows.get(key, {}).get('enabled'):
            return False
        if not (self.root/key/'plugin.json').is_file():
            self._unload(key)
            self.rows.pop(key)
            return False
        return True

    def listing(self):
        with self.lock:
            for key in tuple(self.rows):
                self._enabled(key)
            return dict(ok=True, plugins=list(self.rows.values()))

    def static(self, key, name):
        """Serve only declared JS and CSS, never manifests or Python modules."""
        with self.lock:
            if self._enabled(key):
                row = self.rows[key]
                if name in (row.get('frontend'), *row['styles']):
                    return _file(self.root/key, name)
        raise FileNotFoundError

    def _toggle(self, key, enabled):
        if type(enabled) is not bool:
            raise ValueError('enabled 必须为布尔值')
        if key not in self.rows:
            raise FileNotFoundError
        update_preferences(self.settings, {key: enabled})
        self._unload(key)
        self._load(key)
        return dict(self.listing(), plugin=self.rows[key])

    def request(self, path, method, args, *, extension=False):
        """Serialize enable/disable only. A platform read never holds the board lock."""
        match = ROUTE.fullmatch(path)
        if not match or not self.app.initialized:
            raise FileNotFoundError
        key, route = match.groups()
        if method == 'POST' and self.app.readonly:
            raise PermissionError('只读模式不能更新插件')
        with self.lock:
            if route == 'toggle' and method == 'POST' and not extension:
                return self._toggle(key, args['enabled'])
            if not self._enabled(key) or key not in self.loaded:
                raise FileNotFoundError
            module, ctx = self.loaded[key]
        return module.handle(ctx, method, route, args, extension=extension)

    def offer(self, event, payload):
        with self.lock:
            recipients = [(mod, ctx) for key, (mod, ctx) in list(self.loaded.items())
                          if event in ctx.spec['subscriptions'] and self._enabled(key)]
        delivered = False
        for module, ctx in recipients:
            ctx.require('events:receive')
            delivered |= bool(module.receive(ctx, event, payload))
        return delivered

    def extension_allowed(self, path, method, headers):
        """Preflight grants no data. An actual call needs its own plugin's key."""
        origins = headers.get_all('Origin', [])
        if len(origins) != 1 or not ORIGIN.fullmatch(origins[0]) or not self.app.initialized:
            return False
        preflight = method == 'OPTIONS'
        if preflight:
            method = headers.get('Access-Control-Request-Method')
            names = {n.strip().lower() for n in headers.get('Access-Control-Request-Headers', '').split(',')}
            if HEADER.lower() not in names or names - {HEADER.lower(), 'content-type'}:
                return False
        with self.lock:
            for key in tuple(self.loaded):
                row = self.rows[key]
                if 'extension' not in row['permissions'] or not self._enabled(key):
                    continue
                match = ROUTE.fullmatch(path)
                allowed = match and match[1] == key and f'{method} {match[2]}' in row['extension_routes']
                if not allowed and not (path == '/api/health' and method == 'GET'):
                    continue
                if preflight:
                    return True
                tokens = headers.get_all(HEADER, [])
                saved = read_json(self.pair_file(key)).get('token')
                if (saved and len(tokens) == 1 and tokens[0].isascii()
                        and secrets.compare_digest(saved, tokens[0])):
                    return True
        return False
