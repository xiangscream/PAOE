"""Inject one reminder into a configured native Runtime; no business state or retries.

Public Python API: ``inject(target, message, model=None)``.
Standalone CLI: UTF-8 JSON on stdin -> one JSON receipt on stdout.

The public module owns target validation, STOP/lock gates, explicit runtime
dispatch and the stable error/receipt contract.  Native protocols live under
``runtime_transports`` and call ``runtime_transports.base`` directly; there is
no compatibility layer for old internal test seams.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import PureWindowsPath
from typing import Any, ContextManager, Mapping
from urllib.error import URLError

from runtime_transports import base
from runtime_transports.base import InjectionError, InjectionUncertain
# Existing Antigravity workstation entry scripts import this name directly.
from runtime_transports.base import origin as _origin
from wakeup_native.diagnostics import transport_fields

__all__ = ["InjectionError", "InjectionUncertain", "confirm_submission", "inject", "main"]


def _request(target: Mapping[str, Any], origin: str, method: str, path: str, payload: Any = None,
             token: str | None = None, *, request_id: str | None = None,
             authorization: str | None = None) -> tuple[Any, int]:
    """HTTP hook still imported by ``wakeup_native.codex_receiver``.

    This is a real receiver dependency, not a test compatibility seam; the
    shared implementation and its patch point live in ``runtime_transports.base``.
    """
    return base.request(target, origin, method, path, payload, token,
                        request_id=request_id, authorization=authorization)


def _native_lock(target: Mapping[str, Any]) -> ContextManager[None]:
    """Native lock hook still imported by ``wakeup_native.codex_receiver``."""
    return base.native_lock(target)


def _windows_native(target: Mapping[str, Any], message: str | None, model: Any, *,
                    receiver_status: bool = False, request_id: str | None = None) -> dict[str, Any]:
    """Single WSL-to-Windows handoff used by ``inject`` and ``paos_contact``.

    WSL never opens the native boundary itself: the Windows child owns its lock,
    STOP gate, credentials and one submission.  Keeping this named entry on the
    public module preserves the existing cross-module caller contract.
    """
    from runtime_transports import windows
    return windows.deliver(target, message, model, receiver_status=receiver_status,
                           request_id=request_id)


def confirm_submission(target: Mapping[str, Any], request_id: str) -> bool | None:
    """Read the original OpenCode journal or bound Gemini user turn for an id.

    Only a positive native record returns ``True``; read failures or an absent
    record return ``None`` so an uncertain delivery is never inferred as sent.
    """
    if target.get("runtime") == "gemini-desktop":
        from runtime_transports.gemini_desktop import confirm
        return confirm(target, request_id)
    from runtime_transports import opencode
    return opencode.confirm_submission(target, request_id)


def _sender(runtime: str):
    """Only the selected native boundary loads its client implementation."""
    if runtime == "codex":
        from runtime_transports.codex import send
    elif runtime == "opencode":
        from runtime_transports.opencode import send
    elif runtime == "workbuddy":
        from runtime_transports.antigravity import workbuddy as send
    elif runtime == "antigravity":
        from runtime_transports.antigravity import antigravity as send
    elif runtime == "gemini-desktop":
        from runtime_transports.gemini_desktop import send
    elif runtime == "dsh":
        from runtime_transports.dsh import send
    elif runtime == "dot":
        from runtime_transports.dot import send
    else:
        raise ValueError(f"Unsupported native Runtime: {runtime}")
    return send


def inject(target: Mapping[str, Any], message: str, *, model: Any = None,
           request_id: str | None = None) -> dict[str, Any]:
    """Return native acceptance or raise; never persist/observe business status.

    The dangerous edge is *after* submission but *before* confirmation. A
    timeout can mean the message arrived, so the caller must surface an
    uncertain receipt rather than fall back or retry automatically.
    """
    if not isinstance(target, dict):
        raise ValueError("target must be configured native contact information")
    if not isinstance(message, str) or not message.strip():
        raise ValueError("message must be nonempty text")
    if not isinstance(target.get("session_id"), str) or not target["session_id"].strip():
        raise ValueError("session_id must be an explicit native target")
    if request_id is not None and not transport_fields({"request_id": request_id}):
        raise ValueError("request_id must be a 32-character lowercase hexadecimal attempt ID")
    runtime = target["runtime"]
    send = _sender(runtime)
    extension = target.get("extension") or {}
    execution = extension.get("execution_environment", "local") if isinstance(extension, dict) else "local"
    if execution not in {"local", "windows"}:
        raise ValueError("extension.execution_environment must be local or windows")
    if execution == "windows":
        if runtime == "codex":
            locator = extension.get("receiver_runtime_file")
        elif runtime == "opencode" and target.get("api_version") == 2:
            locator = target.get("auth_file")
        else:
            raise ValueError("Windows execution requires a Codex receiver or OpenCode v2 auth_file")
        if not locator or not PureWindowsPath(str(locator)).is_absolute():
            raise ValueError("Windows execution requires an absolute Windows target locator")
    try:
        base.check_stop(target)
        if execution == "windows" and os.name != "nt":
            # The Windows child owns the native lock and STOP gate.
            return _windows_native(target, message, model, request_id=request_id)
        if runtime in {"workbuddy", "dot"}:
            receipt = send(target, message, model, request_id=request_id)
        else:
            with base.native_lock(target):
                receipt = send(target, message, model, request_id=request_id)
    except InjectionError as exc:
        if request_id is not None:
            exc.diagnostic["request_id"] = request_id
        raise
    result = {"accepted": True, "runtime": runtime, "session_id": target["session_id"], **receipt}
    if request_id is not None:
        result["request_id"] = request_id
    if execution == "windows":
        result["execution_environment"] = "windows"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        if request.get("receiver_status") is True:
            from paos_contact import _codex_receiver_view
            result = {"receiver": _codex_receiver_view(request["target"]), "session_id": request["target"]["session_id"]}
        else:
            result = inject(request["target"], request["message"], model=request.get("model"),
                            request_id=request.get("request_id"))
    except (OSError, ValueError, KeyError, RuntimeError, EOFError, URLError) as exc:
        error = {"accepted": False, "error": str(exc)}
        if isinstance(exc, InjectionUncertain):
            error.update(exc.details(), accepted=None, uncertain=True, retry=False)
        elif isinstance(exc, InjectionError):
            error.update(exc.details())
        print(json.dumps(error))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
