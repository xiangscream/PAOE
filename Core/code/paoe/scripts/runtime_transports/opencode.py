"""OpenCode v1 and v2 prompt transports and v2 submission lookup.

v1 and v2 remain explicit, non-fallback protocols selected by ``api_version``.
The v2 POST carries the same request id in the native message id and receipt
correlation; a timeout or mismatched receipt stays uncertain and is never sent
again by this module.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from http.client import HTTPException

from paos_workstation import posix_windows_drive_locator
from wakeup_native.diagnostics import exception_fields

from .base import (
    InjectionError, InjectionUncertain, RuntimeHost, Receipt, Target,
    connection_refused,
)


def preflight_error(exc: BaseException, session_lookup: bool, *, host: RuntimeHost) -> InjectionError:
    diagnostic = {"phase": "status_read", **exception_fields(exc)}
    if connection_refused(exc):
        return InjectionError("OpenCode connection refused; no reminder delivered",
                              code="receiver_connection_refused", state="receiver_offline", diagnostic=diagnostic)
    if isinstance(exc, HTTPError):
        exc.close()
        diagnostic["http_status"] = exc.code
        if exc.code == 404 and session_lookup:
            return InjectionError("OpenCode target Session was not found", code="opencode_session_not_found",
                                  state="binding_lost", diagnostic=diagnostic)
    return InjectionError("OpenCode session/status preflight failed; no reminder submitted",
                          code="opencode_preflight_failed", diagnostic=diagnostic)


def send(target: Target, message: str, model: Any, *, host: RuntimeHost,
         request_id: str | None) -> Receipt:
    version = target.get("api_version", 1)
    if version == 2:
        return send_v2(target, message, model, host=host, request_id=request_id)
    if version != 1:
        raise ValueError("OpenCode api_version must be 1 or 2; no automatic API switching")
    if model is not None and (not isinstance(model, dict) or not all(isinstance(model.get(k), str) and model[k].strip() for k in ("providerID", "modelID"))):
        raise ValueError("OpenCode model requires native providerID and modelID")
    origin = host.origin(target.get("base_url", ""))
    session_path = "/session/" + quote(target["session_id"], safe="")
    session_lookup = True
    try:
        session, status = host.request(target, origin, "GET", session_path)
        if status != 200 or not isinstance(session, dict) or session.get("id") != target["session_id"] or not isinstance(session.get("directory"), str) or not session["directory"].strip():
            raise InjectionError("OpenCode exact session/directory could not be resolved")
        query = "?" + urlencode({"directory": session["directory"]})
        session_lookup = False
        states, status = host.request(target, origin, "GET", "/session/status" + query)
        if status != 200 or not isinstance(states, dict):
            raise InjectionError("OpenCode native status is unavailable")
    except (HTTPError, URLError, OSError, ValueError, HTTPException) as exc:
        raise preflight_error(exc, session_lookup, host=host) from exc
    # OpenCode v1.18.33 native admission: prompt 先写 user，loop 复用同一 run
    # handle（SessionRunState.ensureRunning；effect/runner Running/ShellThenRun
    # 同 handle，after-shell 继续原 runner）。busy 新输入经同一 prompt_async
    # 入口进入原 Session，由原生串行接续；PAOS 不再 hard-reject 非 idle，也
    # 不因 busy 丢弃。section-only：STEP native lock 仍是同一提交锁；具体
    # session/directory 精确校验在上方未变；STOP 仍在下方拒绝。状态回执
    # （receipt native_state）只描述受理时的原生状态，不寻找缓存/队列。
    native = states.get(target["session_id"], {"type": "idle"})
    if not isinstance(native, dict) or not isinstance(native.get("type"), str) or not native.get("type").strip():
        raise InjectionError("OpenCode native status is unrecognizable; no reminder injected")
    payload = {"parts": [{"type": "text", "text": message}]}
    if model is not None:
        payload["model"] = model
    host.check_stop(target)
    diagnostic = {"request_id": request_id, "phase": "http_wait"}
    options = {"request_id": request_id} if request_id is not None else {}
    try:
        _, status = host.request(target, origin, "POST", session_path + "/prompt_async" + query, payload, **options)
    except HTTPError as exc:
        exc.close()
        diagnostic["http_status"] = exc.code
        if exc.code in {400, 401, 403, 404}:
            raise InjectionError("OpenCode rejected the reminder", code="opencode_rejected",
                                 diagnostic=diagnostic) from exc
        raise InjectionUncertain("OpenCode prompt admission is unconfirmed; do not resend", diagnostic=diagnostic) from exc
    except (URLError, OSError, HTTPException, ValueError) as exc:
        diagnostic.update(exception_fields(exc))
        if connection_refused(exc):
            raise InjectionError("OpenCode connection refused; no reminder delivered",
                                 code="receiver_connection_refused", state="receiver_offline",
                                 diagnostic=diagnostic) from exc
        raise InjectionUncertain("OpenCode prompt admission is unconfirmed; do not resend", diagnostic=diagnostic) from exc
    if status != 204:
        raise InjectionUncertain("OpenCode prompt admission is unconfirmed; do not resend",
                                 diagnostic={**diagnostic, "http_status": status})
    return {"http_status": status, "native_state": native["type"]}


def v2_connection(target: Mapping[str, Any], *, host: RuntimeHost) -> tuple[str, str, str]:
    credentials = json.loads(Path(posix_windows_drive_locator(target["auth_file"])).read_text(encoding="utf-8-sig"))
    password = credentials.get("password") if isinstance(credentials, dict) else None
    if not isinstance(password, str) or not password:
        raise ValueError("OpenCode auth_file requires a nonempty server password")
    authorization = "Basic " + base64.b64encode(("opencode:" + password).encode("utf-8")).decode("ascii")
    origin = host.origin(target.get("base_url", ""))
    session_path = "/api/session/" + quote(target["session_id"], safe="")
    return origin, session_path, authorization


def confirm_submission(target: Mapping[str, Any], request_id: str, *, host: RuntimeHost) -> bool | None:
    """Read one original session journal. Only positive evidence changes an uncertain result."""
    if target.get("runtime") != "opencode" or target.get("api_version") != 2:
        return None
    if os.name != "nt" and (target.get("extension") or {}).get("execution_environment") == "windows":
        return None
    try:
        origin, session_path, auth = v2_connection(target, host=host)
        response, status = host.request(target, origin, "GET", session_path + "/message", authorization=auth)
    except HTTPError as error:
        error.close()
        return None
    except (OSError, ValueError, HTTPException):
        return None
    messages = response.get("data") if isinstance(response, dict) else None
    # This endpoint is scoped to the exact session in the path. Its history
    # rows omit sessionID even though the immediate POST receipt includes it.
    if status == 200 and isinstance(messages, list) and any(
            isinstance(item, dict) and item.get("id") == "msg_" + request_id
            and item.get("type") == "user" for item in messages):
        return True
    return None


def send_v2(target: Target, message: str, model: Any, *, host: RuntimeHost,
            request_id: str | None) -> Receipt:
    # The existing OpenCode session owns its model.
    if model is not None:
        raise ValueError("OpenCode v2 reminders inherit the session model; configure its model separately")
    origin, session_path, authorization = v2_connection(target, host=host)
    session_lookup = True
    try:
        response, status = host.request(target, origin, "GET", session_path, authorization=authorization)
        session = response.get("data") if isinstance(response, dict) else None
        directory = session.get("location", {}).get("directory") if isinstance(session, dict) else None
        if status != 200 or not isinstance(session, dict) or session.get("id") != target["session_id"] or not isinstance(directory, str) or not directory.strip():
            raise InjectionError("OpenCode v2 exact session/location could not be resolved")
        session_lookup = False
        response, status = host.request(target, origin, "GET", "/api/session/active", authorization=authorization)
        states = response.get("data") if isinstance(response, dict) else None
        if status != 200 or not isinstance(states, dict):
            raise InjectionError("OpenCode v2 active-session snapshot is unavailable")
        native = states.get(target["session_id"], {"type": "idle"})
        if not isinstance(native, dict) or native.get("type") not in {"running", "idle"}:
            raise InjectionError("OpenCode v2 active-session state is unrecognizable")
    except (HTTPError, URLError, OSError, ValueError, HTTPException) as exc:
        raise preflight_error(exc, session_lookup, host=host) from exc
    request_id = request_id or host.new_request_id()
    message_id = "msg_" + request_id
    host.check_stop(target)
    diagnostic = {"request_id": request_id, "phase": "http_wait"}
    try:
        response, status = host.request(target, origin, "POST", session_path + "/prompt",
                                    {"id": message_id, "text": message}, authorization=authorization,
                                    request_id=request_id)
    except HTTPError as exc:
        diagnostic.update(exception_fields(exc), http_status=exc.code)
        exc.close()
        if exc.code in {400, 401, 403, 404}:
            raise InjectionError(f"OpenCode v2 rejected reminder (HTTP {exc.code})",
                                 code="opencode_rejected", diagnostic=diagnostic) from exc
        raise InjectionUncertain(f"OpenCode v2 HTTP {exc.code}; delivery not confirmed, do not resend",
                                 diagnostic=diagnostic) from exc
    except (URLError, OSError, ValueError, HTTPException) as exc:
        if connection_refused(exc):
            raise InjectionError("OpenCode v2 connection refused; no reminder delivered",
                                 code="receiver_connection_refused", state="receiver_offline",
                                 diagnostic={**diagnostic, **exception_fields(exc)}) from exc
        raise InjectionUncertain("OpenCode v2 receipt not confirmed; do not resend",
                                 diagnostic={**diagnostic, **exception_fields(exc)}) from exc
    item = response.get("data") if isinstance(response, dict) else None
    if (status != 200 or not isinstance(item, dict) or item.get("id") != message_id
            or item.get("sessionID") != target["session_id"] or item.get("type") != "user"
            or item.get("delivery") not in {"steer", "queue"}):
        raise InjectionUncertain("OpenCode v2 receipt identity/admission not confirmed; do not resend",
                                 diagnostic=diagnostic)
    return {"api_version": 2, "http_status": status, "native_state": native["type"],
            "request_id": request_id, "message_id": message_id, "native_disposition": item["delivery"]}
