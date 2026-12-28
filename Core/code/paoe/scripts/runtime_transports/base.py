"""Shared delivery contract and mechanics for native runtime transports.

Runtime modules call these functions as their real effect boundary (HTTP
request, origin check, STOP/lock gate, request-id generation).  Tests and
callers patch these functions or their transport module boundary directly;
there is no compatibility layer in ``runtime_injection``.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from paos_installation import posix_windows_drive_locator
from wakeup_native.diagnostics import transport_fields

Target = dict[str, Any]
Receipt = dict[str, Any]


class InjectionError(RuntimeError):
    """A native target cannot accept this reminder now."""

    def __init__(self, message: str, *, code: str = "native_rejected", state: str = "native_rejected",
                 repair_owner: str = "target_owner",
                 next_action: str = "原Owner核本人入口；不换路或自动重发。",
                 diagnostic: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.state = state
        self.repair_owner = repair_owner
        self.next_action = next_action
        self.diagnostic = transport_fields(diagnostic)

    def details(self) -> dict[str, Any]:
        """返回原生诊断，供 CLI 和跨环境调用逐字段传递。

        state 描述宿主现场，error_code 标明具体失败点。投递账使用
        paos_wake_receipt 解释这些证据，不能把宿主状态直接当成提交结果。
        """
        return {"error_code": self.code, "state": self.state, "repair_owner": self.repair_owner,
                "next_action": self.next_action, "retry": False,
                **({"diagnostic": self.diagnostic} if self.diagnostic else {})}


class InjectionUncertain(InjectionError):
    """The one call may have reached the native host; no confirmed receipt, no resend."""

    def __init__(self, message: str, *, diagnostic: Mapping[str, Any] | None = None) -> None:
        super().__init__(message, code="delivery_not_confirmed", state="delivery_uncertain",
                         next_action="保留原业务和回执；交原Owner核实，不重发或换路。", diagnostic=diagnostic)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def new_request_id() -> str:
    """Create the one submission id; callers that patch uuid see this effect."""
    return uuid.uuid4().hex


def check_stop(target: Mapping[str, Any]) -> None:
    if target.get("stop_file") and Path(posix_windows_drive_locator(target["stop_file"])).exists():
        raise InjectionError("Explicit STOP prevents native injection", code="native_stopped", state="native_stopped",
                             next_action="尊重原STOP；只有原授权主体可解除，不自动重投。")


@contextmanager
def native_lock(target: Mapping[str, Any]) -> Iterator[None]:
    """Serialize one native target without creating per-session files on Windows.

    The last handle disappears on process exit. Existing Windows receivers
    may still hold the earlier byte lock; honor that file without creating
    it, appending a byte, changing its timestamp or removing it.
    """
    origin = "" if target["runtime"] == "codex" else target.get("base_url", "")
    key = json.dumps([target["runtime"], origin, target["session_id"]])
    digest = hashlib.sha256(key.encode()).hexdigest()
    path = Path.home() / ".paos" / "runtime-injection" / "locks" / digest
    with ExitStack() as held:
        if os.name == "nt":
            import ctypes
            import msvcrt
            from paos_content_watch_win32 import api
            kernel = api()
            handle = kernel.CreateEventW(None, True, False, "Local\\PAOE.native." + digest)
            error = ctypes.get_last_error()
            if not handle:
                raise ctypes.WinError(error)
            held.callback(kernel.CloseHandle, handle)
            if error == 183:  # ERROR_ALREADY_EXISTS, including same-thread reentry
                raise InjectionError("Another native injection is in progress")
            if not path.exists():
                yield
                return
            stream = held.enter_context(path.open("rb"))
            acquire = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            path.parent.mkdir(parents=True, exist_ok=True)
            stream = held.enter_context(path.open("a+b"))
            acquire = lambda: fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(stream, fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as exc:
            if exc.errno not in {errno.EACCES, errno.EAGAIN}:
                raise
            raise InjectionError("Another native injection is in progress") from exc
        try:
            yield
        finally:
            stream.seek(0)
            release()


def request(target: Mapping[str, Any], origin: str, method: str, path: str, payload: Any = None,
            token: str | None = None, *, request_id: str | None = None,
            authorization: str | None = None) -> tuple[Any, int]:
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    if authorization is not None:
        headers["Authorization"] = authorization
    if request_id is not None:
        headers["X-PAOS-Request-ID"] = request_id
    req = Request(origin + path, data=data, headers=headers, method=method)
    # Do not forward authorization or prompts through redirects/system proxies.
    with build_opener(ProxyHandler({}), NoRedirect()).open(
        req, timeout=float(target.get("timeout_seconds", 30))
    ) as response:
        body = response.read()
        return (json.loads(body.decode("utf-8")) if body else None), response.status


def origin(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("base_url must be an HTTP(S) origin")
    return value.rstrip("/")


def connection_refused(error: BaseException) -> bool:
    reason = error.reason if isinstance(error, URLError) else error
    return isinstance(reason, ConnectionRefusedError) or (
        isinstance(reason, OSError) and reason.errno == errno.ECONNREFUSED)


def error_json(error: HTTPError) -> dict[str, Any]:
    """Read a bounded remote error object once and close the HTTPError."""
    try:
        raw = error.read()
        body = json.loads(raw.decode("utf-8")) if raw else {}
    except (OSError, UnicodeError, ValueError):
        body = {}
    finally:
        error.close()
    return body if isinstance(body, dict) else {}
