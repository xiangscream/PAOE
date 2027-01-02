"""Antigravity Sidecar and WorkBuddy local extension transports.

Both products share the same explicit loopback conversation-grant protocol;
Antigravity adds its ``native_stopped`` 400 mapping and missing-registration
message.  The granted session id and native request id are always checked
before a receipt is accepted.
"""
from __future__ import annotations

import json
import time
from paos_antigravity_steps import read_tail
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from http.client import HTTPException

from paos_installation import posix_windows_drive_locator
from wakeup_native.diagnostics import exception_fields

from . import base
from .base import (
    InjectionError, InjectionUncertain, Receipt, Target,
    connection_refused, error_json,
)


def workbuddy(target: Target, message: str, model: Any, *, request_id: str | None) -> Receipt:
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise ValueError("WorkBuddy model must be a nonempty native model name")
    return extension_reminder(target, message, model, "WorkBuddy", request_id=request_id)


def antigravity(target: Target, message: str, model: Any, *, request_id: str | None) -> Receipt:
    if model is not None:
        raise ValueError("Antigravity reminders use the registered conversation's model")
    try:
        return extension_reminder(target, message, None, "Antigravity", request_id=request_id)
    except FileNotFoundError as exc:
        raise InjectionError(
            "Antigravity Sidecar has no receiver registration",
            code="antigravity_receiver_missing",
            state="receiver_offline",
            next_action="Open Antigravity with the Owner's Sidecar enabled; the durable Mail can also be read directly.",
        ) from exc


def _baseline(session):
    try:
        trajectory, steps = read_tail(session)
    except (ValueError, OSError):
        return None
    return {"trajectory": trajectory, "before_idx": steps[-1].index if steps else -1}


def observe_sdk(session, baseline, *, attempts=1):
    """Observe an SDK step, never infer request identity, receipt or human input."""
    if not baseline:
        return None
    start = time.monotonic()
    for delay in (0, .40, 1.25)[:attempts]:
        if delay:
            time.sleep(max(0, start + delay - time.monotonic()))
        if time.monotonic() - start > 1.35:
            return None
        try:
            trajectory, steps = read_tail(session)
        except (ValueError, OSError):
            return None
        before = baseline["before_idx"]
        if trajectory != baseline["trajectory"] or not steps or steps[0].index > before + 1 or steps[-1].index < before:
            return None
        fresh = [step for step in steps if step.index > before]
        # 101/6 is a Hook and occurs on human turns too. 101/5 also covers
        # background notifications, so this observation cannot identify a message.
        human = {s.run for s in steps if (s.kind, s.source) == (14, 4)}
        for step in fresh:
            if ((step.kind, step.source) == (101, 5) and step.local
                    and step.run and step.run not in human):
                return step.index
    return None


def extension_reminder(target: Target, message: str, model: Any, product: str, *,
                       request_id: str | None) -> Receipt:
    """Send once to a host extension with an explicit local conversation grant."""
    runtime = json.loads(Path(posix_windows_drive_locator(target["runtime_file"])).read_text(encoding="utf-8"))
    if target["session_id"] not in runtime["targets"]:
        raise InjectionError(f"{product} target is outside the extension grant")
    origin = base.origin(runtime["endpoint"])
    parsed = urlsplit(origin)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port or not runtime["token"]:
        raise InjectionError(f"{product} requires its authorized loopback extension")
    request_id = request_id or base.new_request_id()
    payload = {"session_id": target["session_id"], "message": message, "clientRequestId": request_id}
    if model is not None:
        payload["modelId"] = model
    baseline = _baseline(target["session_id"]) if product == "Antigravity" else None
    base.check_stop(target)
    diagnostic = {"request_id": request_id, "phase": "http_wait"}
    try:
        result, status = base.request(target, origin, "POST", "/send", payload, runtime["token"])
    except HTTPError as exc:
        diagnostic.update(exception_fields(exc), http_status=exc.code)
        if product == "Antigravity" and exc.code == 400:
            body = error_json(exc)
            if body.get("error") == "native_stopped":
                raise InjectionError(f"{product} receiver rejected (HTTP {exc.code}): STOP",
                                     code="native_stopped", state="native_stopped", diagnostic=diagnostic) from exc
        else:
            exc.close()
        if exc.code in {400, 401, 404}:  # The extension rejects these before native submission.
            raise InjectionError(f"{product} receiver rejected (HTTP {exc.code})",
                                 code="receiver_rejected", diagnostic=diagnostic) from exc
        raise InjectionUncertain(f"{product} receiver HTTP {exc.code} delivery not confirmed; do not resend",
                                 diagnostic=diagnostic) from exc
    except (URLError, OSError) as exc:
        diagnostic.update(exception_fields(exc))
        if connection_refused(exc):
            raise InjectionError(f"{product} receiver connection refused; no reminder delivered",
                                 code="receiver_connection_refused", state="receiver_offline", diagnostic=diagnostic) from exc
        raise InjectionUncertain(f"{product} receiver response not confirmed; do not resend", diagnostic=diagnostic) from exc
    except (HTTPException, json.JSONDecodeError, UnicodeError) as exc:
        raise InjectionUncertain(f"{product} receiver response unreadable; do not resend",
                                 diagnostic={**diagnostic, **exception_fields(exc)}) from exc
    if status != 200 or not isinstance(result, dict) or result.get("session_id") != target["session_id"] or result.get("clientRequestId") != request_id:
        raise InjectionUncertain(f"{product} native send receipt identity not confirmed; do not resend", diagnostic=diagnostic)
    if product == "Antigravity":
        index = observe_sdk(target["session_id"], baseline, attempts=3)
        if index is not None:
            return {"request_id": request_id, "native_disposition": "trajectory_sdk_step_observed",
                    "step_index": index}
        return {"request_id": request_id, "native_disposition": "exit_zero_unconfirmed",
                "trajectory_baseline": baseline}
    bridge = result.get("bridge_result")
    return {"request_id": request_id, "native_disposition": bridge.get("disposition") if isinstance(bridge, dict) else None}
