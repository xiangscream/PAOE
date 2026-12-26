"""Codex Desktop and target-side receiver transport.

Two explicit channels are kept: a target-owned receiver grant (``extension``)
and the caller's local Codex Desktop app-tools pipe.  The grant path is selected
before locating a local Desktop; failures never fall back to the other path.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
import json
import os

from paos_workstation import posix_windows_drive_locator
from wakeup_native.codex_app_tools import CodexCallerOutOfProcessTree, CodexTargetPipeRuntime
from wakeup_native.diagnostics import exception_fields, transport_fields
from wakeup_native.process_identity import valid_identity

from .base import (
    InjectionError, InjectionUncertain, RuntimeHost, Receipt, Target,
    connection_refused, error_json,
)


def extension_send(target: Target, message: str, model: Any, *, host: RuntimeHost,
                   request_id: str | None = None) -> Receipt:
    """Sender side for the exact-code receiver entry.

    The authenticated target entry proves its own OS instance identity; the
    caller reads only the grant locator and token. No caller-side process query
    is required, so Windows sandbox/ACL differences cannot turn a valid target
    entry into a false rejection. A target that cannot prove its identity is
    still a definite no-send, never a fallback transport or a resend.
    """
    ext = target.get("extension")
    ext = ext if isinstance(ext, dict) else {}
    runtime_file = str(ext.get("receiver_runtime_file") or "").strip()
    descriptor = None
    expected_identity = None
    if runtime_file:
        path = Path(posix_windows_drive_locator(runtime_file))
        foreign_process_host = (
            os.name != "nt" and (
                re.match(r"^[A-Za-z]:[\\/]", runtime_file)
                or str(path).startswith("/mnt/")
                or runtime_file.startswith("\\\\")
            )
        )
        if foreign_process_host:
            raise InjectionError("Receiver process host is not confirmed in this caller environment",
                                 code="receiver_host_unconfirmed", state="caller_environment_unavailable",
                                 repair_owner="caller_installation_owner",
                                 next_action="Configure the explicit Windows execution entry; do not guess the host or switch routes.")
        try:
            descriptor = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise InjectionError(f"Codex receiver runtime file missing/unreadable at {path}: {exc}",
                                 code="receiver_runtime_unreadable", state="receiver_not_prepared") from exc
        except (UnicodeError, ValueError) as exc:
            raise InjectionError(f"Codex receiver runtime file invalid at {path}: {exc}",
                                 code="receiver_runtime_invalid", state="receiver_not_prepared") from exc
        if not isinstance(descriptor, dict):
            raise InjectionError("Codex receiver runtime file must be a JSON object")
        if str(descriptor.get("schema") or "") != "paos-codex-self-reminder/v1":
            raise InjectionError("Codex receiver runtime file schema must be paos-codex-self-reminder/v1")
        granted = str(descriptor.get("session_id") or "")
        if granted != target["session_id"]:
            raise InjectionError("Codex receiver grant does not match this target session")
        expected_identity = descriptor.get("process_identity")
        if not valid_identity(expected_identity):
            raise InjectionError(
                "Codex receiver grant does not publish a verifiable OS instance identity",
                code="receiver_identity_unverified", state="receiver_not_prepared",
                next_action="Target owner must prepare a receiver that publishes process_identity; caller OS query is not a fallback.",
            )
        endpoint = str(descriptor.get("endpoint") or "")
        token = str(descriptor.get("token") or "")
    else:
        endpoint = str(ext.get("endpoint") or "")
        token = str(ext.get("token") or "")
    if not endpoint or not token:
        raise InjectionError(
            "Codex target-side extension is configured without endpoint/token"
        )
    origin = host.origin(endpoint)
    parsed = urlsplit(origin)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
        raise InjectionError("Codex target-side extension must be a 127.0.0.1 loopback origin")
    host.check_stop(target)
    supplied_id = request_id
    request_id = request_id or host.new_request_id()
    if runtime_file:
        status_diagnostic = {"request_id": request_id, "phase": "status_read"}
        try:
            receiver, status = host.request(target, origin, "GET", "/status", token=token,
                                        request_id=request_id)
        except HTTPError as exc:
            status_diagnostic.update(exception_fields(exc), http_status=exc.code)
            exc.close()
            code = "receiver_status_rejected" if exc.code in {401, 403} else "receiver_status_unavailable"
            raise InjectionError(
                "Codex receiver status request was rejected; no reminder submitted",
                code=code, state="receiver_not_prepared",
                next_action="Target owner must check the grant and the receiver's /status identity entry; do not resend or reroute.",
                diagnostic=status_diagnostic,
            ) from exc
        except (URLError, OSError) as exc:
            status_diagnostic.update(exception_fields(exc))
            if connection_refused(exc):
                raise InjectionError(
                    "Codex receiver connection refused; no reminder delivered",
                    code="receiver_connection_refused", state="receiver_offline",
                    diagnostic=status_diagnostic,
                ) from exc
            raise InjectionError(
                "Codex receiver status unavailable; no reminder submitted",
                code="receiver_status_unavailable", state="receiver_not_prepared",
                next_action="Target owner must restore the authenticated /status identity entry; do not resend or reroute.",
                diagnostic=status_diagnostic,
            ) from exc
        except (HTTPException, ValueError, UnicodeError) as exc:
            status_diagnostic.update(exception_fields(exc))
            raise InjectionError(
                "Codex receiver status response unreadable; no reminder submitted",
                code="receiver_status_unavailable", state="receiver_not_prepared",
                next_action="Target owner must restore the authenticated /status identity entry; do not resend or reroute.",
                diagnostic=status_diagnostic,
            ) from exc
        if (status != 200 or not isinstance(receiver, dict)
                or receiver.get("session_id") != target["session_id"]):
            raise InjectionError(
                "Codex receiver status identity is not confirmed; no reminder submitted",
                code="receiver_status_unavailable", state="receiver_not_prepared",
                next_action="Target owner must restore the authenticated /status identity entry; do not resend or reroute.",
                diagnostic=status_diagnostic,
            )
        actual_identity = receiver.get("process_identity")
        if not valid_identity(actual_identity):
            raise InjectionError(
                "Codex receiver status does not publish a verifiable OS instance identity; no reminder submitted",
                code="receiver_identity_unverified", state="receiver_not_prepared",
                next_action="Target owner must normal prepare the receiver; do not resend or reroute.",
                diagnostic=status_diagnostic,
            )
        if actual_identity != expected_identity:
            status_diagnostic["reason"] = "receiver_identity_mismatch"
            raise InjectionError(
                "Codex receiver status belongs to a different process instance; no reminder submitted",
                code="receiver_identity_mismatch", state="receiver_offline",
                next_action="Target owner must normal prepare the registered receiver; do not resend or reroute.",
                diagnostic=status_diagnostic,
            )
        host.check_stop(target)
    payload = {
        "session_id": target["session_id"],
        "message": message,
    }
    diagnostic = {"request_id": request_id, "phase": "http_wait"}
    try:
        result, status = host.request(target, origin, "POST", "/send", payload, token=token, request_id=request_id)
    except HTTPError as exc:
        diagnostic.update(exception_fields(exc), http_status=exc.code)
        if exc.code in {400, 401, 403, 404, 409, 502, 503}:
            body = error_json(exc)
            code = body.get("error") if isinstance(body, dict) else None
            code = code if isinstance(code, str) else "receiver_rejected"
            remote = transport_fields(body.get("diagnostic")) if isinstance(body, dict) else {}
            # A remote request ID must not replace this call's correlation ID.
            remote.pop("request_id", None)
            remote.pop("http_status", None)
            diagnostic.update(remote)
            if exc.code == 502:
                raise InjectionUncertain("Codex receiver delivery_not_confirmed (HTTP 502); do not resend",
                                         diagnostic=diagnostic) from exc
            states = {"native_busy": "native_busy", "native_stopped": "native_stopped",
                      "native_unreachable": "native_unavailable", "native_unavailable": "native_unavailable"}
            raise InjectionError(f"Codex receiver rejected (HTTP {exc.code})",
                                 code=code,
                                 state=states.get(code, "native_rejected"), diagnostic=diagnostic) from exc
        raise InjectionUncertain(f"Codex receiver HTTP {exc.code} delivery not confirmed; do not resend", diagnostic=diagnostic) from exc
    except (URLError, OSError) as exc:
        diagnostic.update(exception_fields(exc))
        if connection_refused(exc):
            raise InjectionError("Codex receiver connection refused; no reminder delivered",
                                 code="receiver_connection_refused", state="receiver_offline", diagnostic=diagnostic) from exc
        raise InjectionUncertain("Codex receiver response not confirmed; do not resend", diagnostic=diagnostic) from exc
    except (HTTPException, json.JSONDecodeError, UnicodeError) as exc:
        raise InjectionUncertain("Codex receiver response unreadable; do not resend",
                                 diagnostic={**diagnostic, **exception_fields(exc)}) from exc
    if status != 200 or not isinstance(result, dict) or result.get("session_id") != target["session_id"]:
        raise InjectionUncertain("Codex receiver send receipt identity not confirmed; do not resend", diagnostic=diagnostic)
    if supplied_id is not None and result.get("request_id") != supplied_id:
        raise InjectionUncertain("Codex receiver request receipt does not match; do not resend", diagnostic=diagnostic)
    if runtime_file:
        receipt_identity = result.get("process_identity")
        if not valid_identity(receipt_identity) or receipt_identity != expected_identity:
            raise InjectionUncertain(
                "Codex receiver send receipt instance identity not confirmed; do not resend",
                diagnostic={**diagnostic, "reason": "receiver_identity_mismatch"},
            )
    if result.get("accepted") is not True:
        raise InjectionUncertain("Codex receiver send receipt acceptance not confirmed; do not resend", diagnostic=diagnostic)
    bridge = result.get("bridge_result")
    return {
        "native_disposition": bridge.get("disposition") if isinstance(bridge, dict) else None,
        "via": "target_extension",
        "accepted": True,
        "request_id": request_id,
        "native_status_before_submit": result.get("native_status_before_submit"),
    }


def send(target: Target, message: str, model: Any, *, host: RuntimeHost,
         desktop: Callable[[], Any], request_id: str | None) -> Receipt:
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise ValueError("Codex model must be a nonempty native model name")
    ext = target.get("extension")
    ext = ext if isinstance(ext, dict) else {}
    if str(ext.get("receiver_runtime_file") or "").strip():
        # 显式 receiver_runtime_file 是唯一选路：与调用方是否自带 Codex 环境
        # 无关，先于 locate 选定；失败即结构化返回，不再尝试另一发送路径。
        return extension_send(target, message, model, host=host, request_id=request_id)
    try:
        client, status = desktop().locate(target["session_id"])
    except CodexCallerOutOfProcessTree as exc:
        raise InjectionError(
            "Codex caller is outside the Codex Desktop process tree and no "
            "target-side extension is configured", code="receiver_not_registered", state="receiver_not_prepared"
        ) from exc
    except CodexTargetPipeRuntime as exc:
        raise InjectionError(f"Codex target pipe unreachable: {exc}") from exc
    except (OSError, EOFError, RuntimeError, json.JSONDecodeError, UnicodeError) as exc:
        # locate only reads status. No reminder has crossed the send boundary.
        raise InjectionError(
            f"Codex Desktop preflight unavailable ({type(exc).__name__}); no reminder submitted",
            code="codex_preflight_failed", state="native_unavailable",
            next_action="原Owner从当前Desktop正常prepare接收入口；原邮件保留，不自动重发。",
            diagnostic={"phase": "status_read", **exception_fields(exc)},
        ) from exc
    if status == "active":
        raise InjectionError(
            "Codex target is active; no reminder injected",
            code="native_busy", state="native_busy",
            next_action="目标正在工作；保留已投递邮件，由原Owner接续，不自动重发。",
        )
    if status not in {"idle", "notLoaded"}:
        raise InjectionError(f"Codex target is not wakeable: {status}")
    host.check_stop(target)
    try:
        options = {"model": model}
        if request_id is not None:
            options["request_id"] = request_id
        client.wake(target["session_id"], message, **options)
    except (OSError, EOFError, RuntimeError, json.JSONDecodeError, UnicodeError) as exc:
        raise InjectionUncertain(
            f"Codex Desktop send receipt unavailable ({type(exc).__name__}); do not resend",
            diagnostic={"phase": "native_submit", **exception_fields(exc)},
        ) from exc
    return {}
