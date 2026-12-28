"""Loopback HTTP transport for a single, explicitly selected PAOE installation.

create_server binds the listener. The Windows launcher exchanges a fresh ticket
for each new window. Tickets stay in the URL fragment, never the access log or
state file. The CLI also provides a separate process-lifetime header token on
its private stdout so standalone tests need no browser.
"""
from __future__ import annotations

import argparse
import errno
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Empty
import re
import secrets
import sqlite3
import subprocess
import sys
from threading import Lock
from urllib.parse import parse_qsl, unquote, urlsplit

# Embedded Python's ._pth omits the script directory. UI overrides supply
# static assets only. Never import Python from a caller's --ui-dir.
SCRIPTS = Path(__file__).resolve().parent
CORE = SCRIPTS.parents[2]
BOARD = (CORE.parent.parent if CORE.parent.name == 'paoe-core' else CORE/'obsidian')/'system-board'
PLUGINS = (CORE.parents[2] if CORE.parent.name == 'paoe-core' else CORE.parent)/'plugins'
sys.path[:0] = [str(SCRIPTS), str(BOARD)]

from paos_agent_numbers import NumbersProblem
from paos_cli_io import CliError
from paos_desktop_api import Desktop
from paos_desktop_events import frame
from paos_event_server import ReceiverServer
from paos_installation import selected_installation
from paos_work_guard import snapshot
from paos_workstation import WorkstationProblem
from paos_plugin_host import HEADER, PluginHost

TYPES = {
    '.css': 'text/css', '.js': 'text/javascript', '.mjs': 'text/javascript',
    '.html': 'text/html', '.json': 'application/json', '.svg': 'image/svg+xml',
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp',
    '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.woff': 'font/woff', '.ttf': 'font/ttf',
    '.pdf': 'application/pdf', '.mp4': 'video/mp4', '.webm': 'video/webm',
    '.mp3': 'audio/mpeg', '.wav': 'audio/wav',
}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
          "connect-src 'self'; img-src 'self' data: blob:; font-src 'self' data: blob:; "
          "media-src 'self' data: blob:; frame-src 'self' blob:; base-uri 'none'; "
          "form-action 'none'; frame-ancestors 'none'")


# A srcdoc frame inherits the shell's script policy. A separate document can
# run its own embedded scripts while remaining opaque to the shell and storage.
HTML_POLICY = ("sandbox allow-scripts; default-src 'none'; connect-src 'none'; "
               "script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
               "img-src data: blob:; media-src data: blob:; font-src data: blob:; "
               "base-uri 'none'; form-action 'none'; frame-ancestors ")


# Keep stdlib request threads but use the existing passive accept loop.
# A socketpair wakes select on shutdown; idle desktops have no polling timer.
class DesktopServer(ThreadingHTTPServer, ReceiverServer):
    """Only a launcher may issue login tickets or choose the installation."""

    allow_reuse_address = False

    def __init__(self, installation_file, board_root, runtime_dir, readonly, port, plugins_root):
        self.token = secrets.token_urlsafe(32)
        self.sessions = set()
        self.tickets = set()
        self.auth_lock = Lock()
        self.version = (CORE.parent/'VERSION').read_text(encoding='utf-8-sig').strip()
        super().__init__(('127.0.0.1', port), Handler)
        self.host = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.host
        self.cookie = f'paoe_{self.server_port}'
        self.app = Desktop(installation_file, board_root, runtime_dir, readonly)
        self.plugins = PluginHost(self.app, plugins_root, self.server_port)

    def issue_token(self):
        ticket = secrets.token_urlsafe(32)
        with self.auth_lock:
            self.tickets.add(ticket)
        return ticket

    def redeem(self, ticket):
        with self.auth_lock:
            if not isinstance(ticket, str) or ticket not in self.tickets:
                return None
            self.tickets.remove(ticket)
            session = secrets.token_urlsafe(32)
            self.sessions.add(session)
            return session

    def authorized(self, headers):
        header = headers.get('X-PAOE-Token', '')
        if header:
            return header.isascii() and secrets.compare_digest(header, self.token)
        jar = cookies.SimpleCookie()
        try:
            jar.load(headers.get('Cookie', ''))
        except cookies.CookieError:
            return False
        session = jar.get(self.cookie)
        with self.auth_lock:
            return session is not None and session.value in self.sessions

    def server_close(self):
        try:
            if hasattr(self, 'plugins'):
                self.plugins.close()
            if hasattr(self, 'app'):
                self.app.events.close()
                with self.app.lock:
                    self.app.services.close()
        finally:
            super().server_close()


def create_server(*, installation_file, board_root=BOARD, runtime_dir=None, readonly=False,
                  port=None, plugins_root=None):
    """Return a bound server. The caller owns serve_forever and server_close."""
    install = Path(installation_file).resolve()
    runtime = Path(runtime_dir).resolve() if runtime_dir else install.parent/'runtime/desktop'
    ui = Path(board_root).resolve()
    if ui.name == 'desktop' and (ui/'index.html').is_file():
        ui = ui.parent
    root = Path(plugins_root).absolute() if plugins_root is not None else PLUGINS
    # Retain the paired loopback address across launches. An explicit port
    # (including 0) is a caller contract. A preview never occupies the default.
    if port is None and not readonly:
        try:
            return DesktopServer(install, ui, runtime, readonly, 18421, root)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE and getattr(exc, 'winerror', 0) != 10048:
                raise
    return DesktopServer(install, ui, runtime, readonly, port or 0, root)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = 30

    def log_message(self, *args):
        # No request URLs, original filenames or credentials on disk.
        pass

    def headers_for(self, status, kind, length=None, extra=None, *, policy=POLICY):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', policy)
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Connection', 'close')
        if self.extension:
            self.send_header('Access-Control-Allow-Origin', self.headers['Origin'])
            self.send_header('Vary', 'Origin')
            if self.command == 'OPTIONS':
                self.send_header('Access-Control-Allow-Methods', self.headers['Access-Control-Request-Method'])
                self.send_header('Access-Control-Allow-Headers', HEADER + ', Content-Type')
        if length is not None:
            self.send_header('Content-Length', str(length))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def respond(self, value, status=200, **headers):
        data = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.headers_for(status, 'application/json; charset=utf-8', len(data), headers)
        if self.command != 'HEAD':
            self.wfile.write(data)

    def error(self, status, message):
        self.respond(dict(ok=False, error=message), status)

    def read_json(self):
        size = int(self.headers.get('Content-Length', '0'))
        if self.headers.get('Transfer-Encoding') or size < 0 or size > 32 * 1024 * 1024:
            raise ValueError('请求体长度无效')
        if not size:
            return {}
        if self.headers.get_content_type() != 'application/json':
            raise ValueError('请提交 JSON')
        body = json.loads(self.rfile.read(size).decode('utf8'))
        if not isinstance(body, dict):
            raise ValueError('请提交 JSON 对象')
        return body

    def stream(self):
        with self.server.app.events.subscribe() as queue:
            self.headers_for(200, 'text/event-stream; charset=utf-8')
            self.wfile.write(frame('snapshot', dict(changed=None)))
            while True:
                try:
                    data = queue.get(timeout=25)
                except Empty:
                    data = b': keep-alive\n\n'
                if data is None:
                    break
                self.wfile.write(data)

    def static(self, path):
        name = 'desktop/index.html' if path == '/' else unquote(path[1:])
        parts = name.split('/')
        if (any(not part or part.startswith('.') or part.endswith((' ', '.')) for part in parts)
                or ':' in name or '\\' in name or '\0' in name):
            raise FileNotFoundError
        if len(parts) == 3 and parts[0] == 'plugins':
            return self.send_file(self.server.plugins.static(*parts[1:]), media=False)
        root = self.server.app.board
        file = root/name
        suffix = file.suffix.lower()
        if (suffix not in TYPES or (suffix == '.html' and name != 'desktop/index.html')
                or (len(parts) == 1 and suffix not in {'.js', '.mjs', '.css', '.ico', '.svg'})
                or (len(parts) > 1 and parts[0] not in {'desktop', 'host', 'styles', 'skins'})
                or file.resolve() != file or not file.is_file()):
            raise FileNotFoundError
        self.send_file(file, media=False)

    def preview_html(self, query):
        """Reopen the registered HTML version only. No inline privilege on the parent."""
        app = self.server.app
        with app.lock:
            doc = app.reader().resolve(query['pid'], query['ref'])
        if doc['kind'] not in ('html', 'htm') or doc['pid'] != query['pid']:
            raise ValueError('只预览对应项目 Works 下的 HTML 原件')
        current = snapshot(Path(doc['path']))
        if current['version'] != query['version']:
            return self.error(409, '原件已更新，请重新打开')
        body = current['text'].encode('utf8')
        self.headers_for(200, 'text/html; charset=utf-8', len(body),
                         policy=HTML_POLICY + self.server.origin)
        if self.command != 'HEAD':
            self.wfile.write(body)

    def send_file(self, path, *, media):
        with path.open('rb') as source:
            size = os.fstat(source.fileno()).st_size
            first, last, status = 0, size - 1, 200
            extra = {'Accept-Ranges': 'bytes'} if media else {}
            if media and self.headers.get('Range'):
                match = re.fullmatch(r'bytes=(\d*)-(\d*)', self.headers['Range'])
                if match and match[1]:
                    first = int(match[1])
                    if match[2]:
                        last = min(last, int(match[2]))
                elif match and match[2]:
                    first = max(0, size - int(match[2]))
                else:
                    first = size
                if last < first:
                    self.headers_for(416, TYPES[path.suffix.lower()], 0, {'Content-Range': f'bytes */{size}'})
                    return
                extra['Content-Range'] = f'bytes {first}-{last}/{size}'
                status = 206
            remaining = last - first + 1
            self.headers_for(status, TYPES[path.suffix.lower()], remaining, extra)
            if self.command == 'HEAD':
                return
            source.seek(first)
            while remaining:
                data = source.read(min(remaining, 256 * 1024))
                if not data:
                    break
                self.wfile.write(data)
                remaining -= len(data)

    def dispatch(self):
        server = self.server
        url = urlsplit(self.path)
        reading = self.command in ('GET', 'HEAD')
        if self.headers.get_all('Host') != [server.host] or url.scheme or url.netloc:
            return self.error(401, 'unauthorized')
        path = url.path
        if (HEADER in self.headers or self.headers.get_all('Origin', [server.origin]) != [server.origin]
                or self.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site')):
            if not server.plugins.extension_allowed(path, self.command, self.headers):
                return self.error(401, 'unauthorized')
            self.extension = True
            if self.command == 'OPTIONS':
                return self.headers_for(204, 'text/plain', 0)
        if reading and path == '/api/health':
            return self.respond(dict(ok=True, version=server.version, pid=os.getpid(), mode='desktop',
                                     initialized=server.app.initialized, readonly=server.app.readonly))
        if reading and not path.startswith('/api/'):
            return self.static(path)
        if path == '/api/auth/session' and self.command == 'POST':
            session = server.redeem(self.read_json().get('token'))
            if not session:
                return self.error(401, 'unauthorized')
            cookie = f'{server.cookie}={session}; Path=/; HttpOnly; SameSite=Strict'
            return self.respond(dict(ok=True), **{'Set-Cookie': cookie})
        if not self.extension and not server.authorized(self.headers):
            return self.error(401, 'unauthorized')
        if reading:
            query = dict(parse_qsl(url.query, keep_blank_values=True))
            if path == '/api/events' and self.command == 'GET':
                return self.stream()
            if path == '/api/plugins':
                return self.respond(server.plugins.listing())
            if path.startswith('/api/plugins/'):
                result = server.plugins.request(path, 'GET', query, extension=self.extension)
                # Plugins own lookup. The transport has no path-based file API.
                if isinstance(result, tuple):
                    kind, data = result
                    if kind not in ('image/png', 'image/jpeg', 'image/webp') or not isinstance(data, bytes):
                        raise ValueError('插件只能提交受支持的图片字节')
                    self.headers_for(200, kind, len(data))
                    if self.command != 'HEAD':
                        self.wfile.write(data)
                    return
                return self.respond(result)
            if path == '/api/preview/html':
                return self.preview_html(query)
            if path == '/api/media':
                return self.send_file(server.app.media(query), media=True)
            return self.respond(server.app.get(path, query))
        if self.command == 'DELETE' and path == '/api/highlight':
            return self.respond(server.app.clear_highlight())
        if self.command != 'POST':
            return self.error(405, 'method_not_allowed')
        body = self.read_json()
        if path == '/api/shutdown':
            if body.get('stop_background') is True and not server.app.readonly:
                with server.app.lock:
                    server.app.services.close(stop_background=True)
            try:
                self.respond(dict(ok=True))
            finally:
                server.shutdown()
            return
        if path.startswith('/api/plugins/'):
            return self.respond(server.plugins.request(path, 'POST', body, extension=self.extension))
        result = server.app.post(path, body)
        if path == '/api/setup/init':
            server.plugins.initialized()
        status = 409 if result.get('error') == 'conflict' else 200
        return self.respond(result, status)

    def serve_request(self):
        self.close_connection = True
        self.extension = False
        try:
            with selected_installation(self.server.app.installation):
                self.dispatch()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Closing a browser tab can interrupt a response or a long-lived SSE stream.
            return
        except CliError as exc:
            self.respond(dict(ok=False, error=str(exc), error_code=exc.error_code), exc.status or 400)
        except PermissionError as exc:
            self.error(403, str(exc))
        except FileNotFoundError as exc:
            self.error(404, str(exc) or 'not_found')
        except KeyError as exc:
            self.error(400, '缺少字段 ' + str(exc))
        except (NumbersProblem, WorkstationProblem, ValueError, RuntimeError, TypeError) as exc:
            self.error(400, str(exc))
        except (OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
            self.error(500, str(exc))

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_OPTIONS = serve_request


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installation-file', type=Path, required=True)
    parser.add_argument('--ui-dir', type=Path, default=BOARD)
    parser.add_argument('--state-file', type=Path)
    parser.add_argument('--port', type=int)
    parser.add_argument('--plugins-root', type=Path)
    parser.add_argument('--readonly', action='store_true')
    args = parser.parse_args(argv)
    state = args.state_file
    with create_server(installation_file=args.installation_file, board_root=args.ui_dir,
                       readonly=args.readonly, port=args.port, plugins_root=args.plugins_root) as server:
        info = dict(pid=os.getpid(), port=server.server_port, url=server.origin)
        if state:
            state.parent.mkdir(parents=True, exist_ok=True)
            with state.open('x', encoding='utf8') as file:
                json.dump(info, file)
        try:
            if sys.stdout is not None:
                print(json.dumps(dict(info, token=server.issue_token(), header_token=server.token)), flush=True)
            server.serve_forever()
        finally:
            if state and state.is_file() and json.loads(state.read_text('utf8')) == info:
                state.unlink()


if __name__ == '__main__':
    main()
