"""The desktop API delegates business state to the same owners as the CLI.

A Reader holds its most recent board view. Serialize mutations of that view,
not HTTP streams. Never let a client choose a command, a CAT server or a
filesystem root for an individual RPC.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from threading import RLock
from urllib.parse import quote, urlsplit

from paos_desktop_events import Events
from paos_desktop_library import memory_file, memory_search, methods
from paos_desktop_services import Services, mint, preferences, update_preferences, wake
from paos_desktop_setup import choose_folder, onboard, state, workstation
from paos_installation import effective_data_root, load_installation_descriptor
from paos_work_guard import save

MEDIA = {'.png', '.jpg', '.jpeg', '.webp', '.pdf', '.mp4', '.webm', '.mp3', '.wav'}


def chrome_path():
    """Find a per-user or system Chrome without relying on PATH or the working directory."""
    for key in ('LOCALAPPDATA', 'ProgramFiles', 'ProgramFiles(x86)'):
        if os.environ.get(key):
            exe = Path(os.environ[key])/'Google/Chrome/Application/chrome.exe'
            if exe.is_absolute() and exe.is_file():
                return str(exe)
    return None


class Desktop:
    def __init__(self, installation_file: Path, board_root: Path, runtime_dir: Path, readonly: bool):
        import reader
        self.formats = reader.FORMATS
        self.installation = installation_file
        self.board = board_root
        self.runtime = runtime_dir
        self.readonly = readonly
        self.services = Services(self.installation)
        self.lock = RLock()
        self._reader = None
        self.events = Events(self)

    @property
    def initialized(self):
        return self.installation.is_file()

    @property
    def data(self):
        return effective_data_root(load_installation_descriptor(self.installation))

    def reader(self, *, will_snapshot=False):
        from reader import Reader
        if self._reader is None:
            self._reader = Reader(self.installation, readonly=self.readonly)
            if not will_snapshot:
                self._reader.snapshot()
        return self._reader

    def presence(self, rebound):
        with self.lock:
            if not self._reader:
                return {}
            return self._reader.presence_changes(rebound)

    def highlight(self):
        file = self.data / 'runtime/system-board/highlight.json'
        if not file.is_file():
            return dict(nodes=[], note='')
        return json.loads(file.read_text('utf-8-sig'))

    def rpc(self, op, value):
        board = self.reader(will_snapshot=op == 'snapshot' and value is None)
        if op in ('cat', 'cat_post'):
            endpoint = self.services.status('cat')['endpoint']
            value = dict(value or {}, url=endpoint)
            value.setdefault('room', '')
        return dict(ok=True, value=board.request(op, value))

    def media(self, request):
        with self.lock:
            doc = self.reader().resolve(request['pid'], request['ref'], request.get('base', ''))
            if doc['kind'] == 'url' or Path(doc['path']).suffix.lower() not in MEDIA:
                raise ValueError('仅传输登记作品中的媒体文件')
            return Path(doc['path'])

    def save(self, request):
        with self.lock:
            doc = self.reader().resolve(request['pid'], request['ref'])
        if doc.get('pid') != request['pid']:
            raise ValueError('待保存的原件与当前项目不符')
        if doc['kind'] not in {'md', 'txt'}:
            raise ValueError('只支持 Markdown 和纯文本')
        # Resolve first to accept a preview file URL. Revalidate its project
        # in the writer and preserve escaped # and % in real filenames.
        return save(self.installation, doc['pid'], quote(doc['name']),
                    request['content'], request['base_sha256'])

    def open(self, request):
        """Hand a verified document to the OS. Never pass caller text to a command shell."""
        mode = request.get('mode', 'default')
        if mode not in {'default', 'folder', 'browser'}:
            raise ValueError('不支持的打开方式')
        url = request.get('url') or ''
        address = urlsplit(url)
        if (mode != 'folder' and address.scheme == 'https' and address.hostname
                and address.username is None and url.lower().startswith('https://')):
            target = url
        elif mode == 'default' and re.match(r'^obsidian://(?:open|system-board|paoe-lite)(?:\?|$)', url, re.I):
            target = url
        elif address.scheme in ('file', ''):
            if mode == 'default' and (address.query or address.fragment) and not request.get('whole'):
                raise ValueError('请明确选择仅打开原件')
            path = Path(request['path']) if request.get('path') else None
            if path and (not path.is_absolute() or path.drive.startswith('\\\\')):
                raise ValueError('文件不可用')
            if not url and not path:
                raise ValueError('请提供作品位置')
            doc = self.reader().resolve('', url or path.as_uri(), allow_directory=mode == 'folder')
            original = Path(doc['path'])
            if path and path != original:
                raise ValueError('原件与链接不一致')
            if mode == 'folder':
                explorer = str(Path(os.environ['SystemRoot'])/'explorer.exe')
                if doc['kind'] == 'directory':
                    subprocess.Popen([explorer, str(original)])
                elif original.is_file():
                    subprocess.Popen([explorer, '/select,', str(original)])
                else:
                    raise ValueError('文件不可用')
                return dict(ok=True)
            if not original.is_file():
                raise ValueError('文件不可用')
            if mode == 'browser' and doc['kind'] not in {'html', 'htm'}:
                raise ValueError('浏览器只打开本地 HTML 或 HTTPS 链接')
            target = original.as_uri() if mode == 'browser' else str(original)
        else:
            raise ValueError('不支持的外部链接')
        if mode == 'browser' and (chrome := chrome_path()):
            subprocess.Popen([chrome, target])
        else:
            os.startfile(target)
        return dict(ok=True)

    def skins(self, selected=None):
        skins = []
        folder = self.board/'skins'
        for path in sorted(folder.glob('*/skin.json')):
            if path.resolve() != path or not re.fullmatch(r'[a-zA-Z0-9_-]+', path.parent.name):
                continue
            item = json.loads(path.read_text('utf-8-sig'))
            tokens = path.with_name('tokens.css')
            if (item.get('id') != path.parent.name or item.get('tokens', 'tokens.css') != 'tokens.css'
                    or not tokens.is_file() or tokens.resolve() != tokens):
                raise ValueError('皮肤 ID 或 tokens.css 不匹配')
            skins.append(item)
        ids = [skin['id'] for skin in skins]
        file = (self.data / 'runtime/desktop' if self.initialized else self.runtime) / 'preferences.json'
        if selected is not None:
            if selected not in ids:
                raise ValueError('未安装该皮肤')
            update_preferences(file, {'active': selected})
            return dict(ok=True, active=selected)
        active = preferences(file).get('active')
        if active not in ids:
            active = 'swiss-light' if 'swiss-light' in ids else next(iter(ids), '')
        return dict(ok=True, active=active, skins=skins)

    def setup(self, action, request):
        if action == 'wake':
            return wake(self.installation, request)
        if action == 'pick':
            return dict(ok=True, path=choose_folder(request.get('title') or '选择文件夹'))
        with self.lock:
            if action == 'workstation':
                result = dict(ok=True, home=workstation(self.installation, request))
            elif action in ('init', 'project'):
                projects = onboard(self.installation, request, initial=action == 'init')
                result = dict(ok=True)
                if action == 'project':
                    result['project'] = projects[0]
            else:
                raise ValueError('未知设置操作')
            self._reader = None
            result['state'] = state(self.installation, self.services.items(), self.readonly)
        self.events.reconfigure()
        self.events.publish('snapshot', {'changed': None})
        return result

    def get(self, path, query):
        if path == '/api/setup/state':
            return state(self.installation, self.services.items(), self.readonly)
        if path == '/api/services':
            return dict(ok=True, items=self.services.items())
        if path == '/api/skins':
            return self.skins()
        if path == '/api/highlight':
            return self.highlight()
        if path == '/api/mint/reminders':
            return mint(self.installation, 'reminders', query)
        if path == '/api/memory/search':
            return memory_search(self.installation, query.get('q', ''), query.get('exact') == '1', self.readonly)
        if path == '/api/memory/read':
            file = memory_file(self.installation, query['file'])
            return dict(ok=True, text=file.read_text('utf-8-sig'))
        if path == '/api/methods':
            return methods(self.installation, query['kind'], query.get('id', ''))
        raise FileNotFoundError('未知查询')

    def post(self, path, body):
        if path in ('/api/rpc', '/api/open'):
            with self.lock:
                if path == '/api/open':
                    return self.open(body)
                return self.rpc(body['op'], body.get('value'))
        control = re.fullmatch(r'/api/services/(mint|watch|cat|dot)/(start|status|stop|config)', path)
        if self.readonly:
            if path == '/api/setup/wake' and body.get('action') in ('health', 'onboard_prompt'):
                return wake(self.installation, body)
            if control and (control[2] == 'status' or
                            (path == '/api/services/dot/config' and body.get('action') == 'profile')):
                return self.services.action(control[1], control[2], body)
            raise PermissionError('只读预览不执行此操作')
        if control:
            with self.lock:
                # The worker record or preference change is also observable when
                # the same service is controlled from Obsidian. Publish only there.
                return self.services.action(control[1], control[2], body)
        if path == '/api/file/save':
            return self.save(body)
        if path.startswith('/api/setup/'):
            return self.setup(path.removeprefix('/api/setup/'), body)
        if path in ('/api/mint/arm', '/api/mint/cancel'):
            return mint(self.installation, path.split('/')[-1], body)
        if path == '/api/skins/active':
            with self.lock:
                return self.skins(body['id'])
        raise FileNotFoundError('未知操作')

    def clear_highlight(self):
        if self.readonly:
            raise PermissionError('只读预览保留高亮')
        import layout
        with self.lock:
            path = self.reader().layout_file.with_name('highlight.json')
            layout.highlight(clear=True, path=path)
            return self.highlight()
