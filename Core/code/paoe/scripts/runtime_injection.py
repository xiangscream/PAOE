"""Inject one reminder into a configured native Runtime; no business state or retries.

Public Python API: ``inject(target, message, model=None)``.
Standalone CLI: UTF-8 JSON on stdin -> one JSON receipt on stdout.

The public module owns validation, STOP/lock gates, dispatch and the stable
error/receipt contract.  Native protocols live under ``runtime_transports``;
each transport is selected explicitly from ``target["runtime"]`` and never
falls back to another channel after a failure.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.error import URLError

from paos_installation import (InstallationProblem, load_installation_descriptor,
                               resolve_installation_path)
# Compatibility exports: existing callers/tests patch or import these names here.
from paos_workstation import posix_windows_drive_locator
from wakeup_native.codex_app_tools import (CodexCallerOutOfProcessTree, CodexDesktop,
                                           CodexTargetPipeRuntime)
from wakeup_native.diagnostics import exception_fields, transport_fields
from wakeup_native.process_identity import valid_identity

from runtime_transports import antigravity, codex, dot, dsh, opencode, windows
from runtime_transports import base as _base
from runtime_transports.base import (InjectionError, InjectionUncertain, NoRedirect,
                                     Receipt, RuntimeHost, Target)

DSH_RECEIVER_SCHEMA = dsh.DSH_RECEIVER_SCHEMA
DSH_MODES = dsh.DSH_MODES


def _host() -> RuntimeHost:
    """Bind call-time public hooks so existing monkeypatches stay effective."""
    return RuntimeHost(
        request=_request,
        origin=_origin,
        check_stop=_check_stop,
        new_request_id=lambda: uuid.uuid4().hex,
        resolve_installation_path=resolve_installation_path,
        load_installation_descriptor=load_installation_descriptor,
    )


def _request(target, origin, method, path, payload=None, token=None, *, request_id=None, authorization=None):
    return _base.request(target, origin, method, path, payload, token,
                         request_id=request_id, authorization=authorization)


def _origin(value):
    return _base.origin(value)


def _check_stop(target):
    return _base.check_stop(target)


def _native_lock(target):
    return _base.native_lock(target)


def _codex_extension_send(target, message, model, *, request_id=None):
    return codex.extension_send(target, message, model, host=_host(), request_id=request_id)


def _codex(target, message, model, *, request_id):
    return codex.send(target, message, model, host=_host(), desktop=CodexDesktop,
                      request_id=request_id)


def _windows_native(target, message, model, *, receiver_status=False, request_id=None):
    return windows.deliver(target, message, model, host=_host(), receiver_status=receiver_status,
                           request_id=request_id)


def _opencode_preflight_error(exc, session_lookup):
    return opencode.preflight_error(exc, session_lookup, host=_host())


def _opencode(target, message, model, *, request_id):
    return opencode.send(target, message, model, host=_host(), request_id=request_id)


def _opencode_v2_connection(target):
    return opencode.v2_connection(target, host=_host())


def confirm_submission(target, request_id):
    """Read one original session journal. Only positive evidence changes an uncertain result."""
    return opencode.confirm_submission(target, request_id, host=_host())


def _workbuddy(target, message, model, *, request_id):
    return antigravity.workbuddy(target, message, model, host=_host(), request_id=request_id)


def _antigravity(target, message, model, *, request_id):
    return antigravity.antigravity(target, message, model, host=_host(), request_id=request_id)


def _extension_reminder(target, message, model, product, *, request_id):
    return antigravity.extension_reminder(target, message, model, product,
                                          host=_host(), request_id=request_id)


def _dsh_config(target):
    return dsh.read_config(target, host=_host())


def _dsh(target, message, model, *, request_id):
    return dsh.send(target, message, model, host=_host(), request_id=request_id)


def _dot(target, message, model, *, request_id):
    return dot.send(target, message, model, request_id=request_id)


def inject(target, message, *, model=None, request_id=None):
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
    functions = {"codex": _codex, "opencode": _opencode, "workbuddy": _workbuddy,
                 "antigravity": _antigravity, "dsh": _dsh, "dot": _dot}
    if runtime not in functions:
        raise ValueError(f"Unsupported native Runtime: {runtime}")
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
        _check_stop(target)
        if execution == "windows" and os.name != "nt":
            # The Windows child owns the native lock and STOP gate.
            return _windows_native(target, message, model, request_id=request_id)
        if runtime in {"workbuddy", "dot"}:
            receipt = functions[runtime](target, message, model, request_id=request_id)
        else:
            with _native_lock(target):
                receipt = functions[runtime](target, message, model, request_id=request_id)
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


def main():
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
