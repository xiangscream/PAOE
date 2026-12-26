"""Shared delivery contract and mechanics for native runtime transports.

Runtime modules raise the same two public error classes and never retry.  The
small host object carries the few functions that callers/tests may replace
(HTTP request, origin normalization, STOP check and request-id generation), so
splitting transports does not change the public surface of runtime_injection.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from paos_workstation import posix_windows_drive_locator
from wakeup_native.diagnostics import transport_fields

Target = dict[str, Any]
Receipt = dict[str, Any]


class InjectionError(RuntimeError):
    """A native target cannot accept this reminder now."""

    def __init__(self, message, *, code="native_rejected", state="native_rejected",
                 repair_owner="target_owner", next_action="原Owner核本人入口；不换路或自动重发。", diagnostic=None):
        super().__init__(message)
        self.code = code
        self.state = state
        self.repair_owner = repair_owner
        self.next_action = next_action
        self.diagnostic = transport_fields(diagnostic)

    def details(self):
        """返回原生诊断，供 CLI 和跨环境调用逐字段传递。

        state 描述宿主现场，error_code 标明具体失败点。投递账使用
        paos_wake_receipt 解释这些证据，不能把宿主状态直接当成提交结果。
        """
        return {"error_code": self.code, "state": self.state, "repair_owner": self.repair_owner,
                "next_action": self.next_action, "retry": False,
                **({"diagnostic": self.diagnostic} if self.diagnostic else {})}


class InjectionUncertain(InjectionError):
    """The one call may have reached Windows; no confirmed receipt, no resend."""

    def __init__(self, message, *, diagnostic=None):
        super().__init__(message, code="delivery_not_confirmed", state="delivery_uncertain",
                         next_action="保留原业务和回执；交原Owner核实，不重发或换路。", diagnostic=diagnostic)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check_stop(target: Mapping[str, Any]) -> None:
    if target.get("stop_file") and Path(posix_windows_drive_locator(target["stop_file"])).exists():
        raise InjectionError("Explicit STOP prevents native injection", code="native_stopped", state="native_stopped",
                             next_action="尊重原STOP；只有原授权主体可解除，不自动重投。")


@contextmanager
def native_lock(target: Mapping[str, Any]):
    # OS locks release on process exit. The empty file is not an attempt record.
    origin = "" if target["runtime"] == "codex" else target.get("base_url", "")
    key = json.dumps([target["runtime"], origin, target["session_id"]])
    path = Path.home() / ".paos" / "runtime-injection" / "locks" / hashlib.sha256(key.encode()).hexdigest()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            if path.stat().st_size == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            acquire = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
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


def request(target: Mapping[str, Any], origin: str, method: str, path: str, payload=None, token=None,
            *, request_id=None, authorization=None):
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


@dataclass(frozen=True)
class RuntimeHost:
    """Call-time hooks into the public runtime_injection module.

    Keeping these as call-time callables preserves existing callers that patch
    request/STOP/installation resolution or request-id generation on the public
    module, while each protocol module remains independently readable.
    """
    request: Callable[..., tuple[Any, int]]
    origin: Callable[[str], str]
    check_stop: Callable[[Mapping[str, Any]], None]
    new_request_id: Callable[[], str]
    resolve_installation_path: Callable[..., Any]
    load_installation_descriptor: Callable[..., dict[str, Any]]
