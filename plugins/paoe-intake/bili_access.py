"""Bilibili's interactive QR login and read-only desktop HTTP client.

Only a fresh confirmation at passport.bilibili.com can supply a session.
No existing browser credentials, refresh URLs or third-party QR services.
"""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes as win
from http.client import HTTPException, HTTPSConnection
from http.cookies import SimpleCookie
import json
import secrets
import ssl
from threading import Event, Lock, local
from time import monotonic
from urllib.parse import urlencode, urlsplit

from paos_library import _atomic_write_text
from paos_local_writer import edit_file
from paos_plugin_host import local_path

from . import media


API = 'api.bilibili.com'
PASSPORT = 'passport.bilibili.com'
# The passport API can return a phone link on Bilibili's account site.
# This list is for the displayed QR only. Login polling stays on PASSPORT.
SCAN_HOSTS = {PASSPORT, 'account.bilibili.com'}
QR = '/x/passport-login/web/qrcode/'
EXPIRES = 180


class NeedsLogin(RuntimeError):
    """Stop this batch. Do not retry login or a platform challenge."""


class RequestBlocked(RuntimeError):
    """Stop all collection workers without invalidating a saved session."""


def _endpoint(host, path):
    # Do not put URLs, query strings or media identifiers in user-facing errors.
    if host == PASSPORT:
        return '扫码'
    if host != API:
        return '媒体'
    if path.startswith('/x/web-interface/nav'):
        return '登录检查'
    if path.startswith('/x/v3/fav/'):
        return '收藏列表'
    if '/toview' in path:
        return '稍后再看'
    return '内容'


class _Blob(ctypes.Structure):
    _fields_ = [('size', win.DWORD), ('data', ctypes.c_void_p)]


def _protect(raw, *, decrypt=False):
    """Windows DPAPI, current user only. Do not prompt on background reads."""
    dll = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    fn = dll.CryptUnprotectData if decrypt else dll.CryptProtectData
    fn.argtypes = (ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, win.DWORD, ctypes.POINTER(_Blob))
    fn.restype = win.BOOL
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(raw)
    source = _Blob(len(raw), ctypes.addressof(buffer))
    dest = _Blob()
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        if decrypt:
            raise NeedsLogin('此 Windows 用户无法打开已存登录，请重新扫码')
        raise OSError('Windows 未能保护登录状态，没有保存')
    try:
        return ctypes.string_at(dest.data, dest.size)
    finally:
        kernel.LocalFree(dest.data)


def _session_file(ctx):
    return local_path(ctx.data/'runtime/live/paoe-intake/bilibili.dpapi')


def has_saved_login(ctx):
    """A file is a reason to try sync first, not proof of an active account."""
    return not ctx.readonly and _session_file(ctx).is_file()


def _save_session(ctx, value):
    if not value or not value.isascii() or any(c.isspace() or c in ';\r\n' for c in value):
        raise ValueError('扫码确认缺少有效登录状态')
    protected = _protect(value.encode('ascii'))
    path = _session_file(ctx)
    # The Windows desktop runtime applies a private ACL on mkdir(0700).
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with edit_file(path):
        _atomic_write_text(path, protected.hex())


def _load_session(ctx):
    path = _session_file(ctx)
    if not path.is_file():
        return None
    try:
        with edit_file(path):
            encrypted = bytes.fromhex(path.read_text(encoding='ascii'))
        return _protect(encrypted, decrypt=True).decode('ascii')
    except ValueError as exc:
        raise NeedsLogin('本机登录状态不可用，请重新扫码') from exc


class HTTP:
    """Reuse TLS per worker. Cookies go to the fixed API host and nowhere else."""

    def __init__(self, session=None):
        self._session = session
        self._threads = local()
        self._connections = []
        self.stop = Event()
        self.failure = None
        self._context = ssl.create_default_context()

    def close(self):
        for connection in self._connections:
            connection.close()
        self._session = None

    def refused(self, host, path, reason, code='', *, expired=False):
        kind = NeedsLogin if expired else RequestBlocked
        suffix = f'（{code}）' if code else ''
        self.failure = kind, f'B 站{_endpoint(host, path)}：{reason}{suffix}'
        self.stop.set()
        raise kind(self.failure[1]) from None

    def _get(self, host, path):
        if self.stop.is_set():
            kind, message = self.failure or (NeedsLogin, 'B 站需要重新登录')
            raise kind(message)
        headers = {'Accept': '*/*', 'Referer': 'https://www.bilibili.com/'}
        if host == API and self._session:
            headers['Cookie'] = 'SESSDATA=' + self._session
        if not hasattr(self._threads, 'connections'):
            self._threads.connections = {}
        pool = self._threads.connections
        if host not in pool:
            pool[host] = HTTPSConnection(host, context=self._context, timeout=15)
            self._connections.append(pool[host])
        conn = pool[host]
        try:
            conn.request('GET', path, headers=headers)
            with conn.getresponse() as response:
                if response.status != 200:
                    conn.close()
                    if response.status not in (401, 403, 412, 429):
                        raise ValueError(f'B 站{_endpoint(host, path)}：响应异常（HTTP {response.status}）')
                    reason = {401: '需要验证', 403: '访问受限', 412: '访问受限',
                              429: '请求过多'}[response.status]
                    self.refused(host, path, reason, f'HTTP {response.status}')
                body = response.read(media.MAX_BYTES+1)
                if len(body) > media.MAX_BYTES:
                    conn.close()
                    raise ValueError('B 站单份响应超过 5 MiB')
                return body, response.headers
        except (OSError, HTTPException):
            conn.close()
            self.refused(host, path, '网络连接失败')

    def json(self, path, *, passport=False):
        host = PASSPORT if passport else API
        raw, headers = self._get(host, path)
        if 'json' not in headers.get('Content-Type', '').lower():
            self.refused(host, path, '响应异常')
        try:
            envelope = json.loads(raw)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError('B 站响应不是可读的 JSON') from exc
        if not isinstance(envelope, dict) or type(envelope.get('code')) is not int:
            raise ValueError('B 站响应缺少状态')
        data = envelope.get('data')
        code = envelope['code']
        if isinstance(data, dict) and data.get('v_voucher'):
            self.refused(host, path, '需要验证', code)
        if code == -101:
            self.refused(host, path, '未登录', code, expired=True)
        if code in (-111, -352, -403, -412):
            self.refused(host, path, '需要验证' if code in (-111, -352) else '访问受限', code)
        if envelope['code']:
            raise ValueError(f"B 站读取失败，返回码 {envelope['code']}")
        if not isinstance(data, dict):
            raise ValueError('B 站未返回可读数据')
        return data, headers

    def resource(self, url, kind):
        link = urlsplit(media.public_url(url, kind, signed=True))
        raw, _ = self._get(link.hostname, link.path + ('?' + link.query if link.query else ''))
        return raw


@contextmanager
def session(ctx):
    """A credential is scoped to one user action, including its worker pool."""
    value = _load_session(ctx)
    if value is None:
        raise NeedsLogin('请先在「收藏与路由」扫码登录 B 站，再按原号继续')
    http = HTTP(value)
    try:
        yield http
    finally:
        http.close()


class QRLogin:
    """One active login per desktop. Keep the platform key entirely in RAM."""

    def __init__(self):
        self.lock = Lock()
        self.pending = None

    def _request(self, path):
        http = HTTP()
        try:
            return http.json(QR+path, passport=True)
        except (RequestBlocked, NeedsLogin) as exc:
            raise ValueError(str(exc)) from exc
        finally:
            http.close()

    def start(self):
        with self.lock:
            data, _ = self._request('generate')
            url = data.get('url') or ''
            link = urlsplit(url)
            key = data.get('qrcode_key')
            if (link.scheme != 'https' or link.netloc not in SCAN_HOSTS or not isinstance(key, str) or not key):
                raise ValueError('没有收到 B 站登录二维码，请稍后重试')
            login_id = secrets.token_urlsafe(16)
            self.pending = login_id, key, monotonic()+EXPIRES
            return dict(ok=True, login_id=login_id, url=url, expires_in=EXPIRES)

    def poll(self, ctx, login_id):
        expired = dict(ok=True, status='expired', message='二维码已失效，请重新扫码')
        with self.lock:
            if not self.pending or self.pending[0] != login_id:
                return expired
            _, key, deadline = self.pending
            if monotonic() >= deadline:
                self.pending = None
                return expired
            data, headers = self._request('poll?' + urlencode({'qrcode_key': key}))
            code = data.get('code')
            if code == 86101:
                return dict(ok=True, status='waiting', message='请用哔哩哔哩客户端扫码')
            if code == 86090:
                return dict(ok=True, status='scanned', message='请在手机上确认登录')
            self.pending = None
            if code == 86038:
                return expired
            if type(code) is not int or code != 0:
                raise ValueError('登录未确认，请重新扫码')
            for field in headers.get_all('Set-Cookie', []):
                jar = SimpleCookie(field)
                if 'SESSDATA' in jar:
                    _save_session(ctx, jar['SESSDATA'].value)
                    ctx.accounts['bilibili'] = dict(logged_in=True)
                    return dict(ok=True, status='confirmed', message='已登录 B 站')
            raise ValueError('未收到登录确认，已保留此前授权')
