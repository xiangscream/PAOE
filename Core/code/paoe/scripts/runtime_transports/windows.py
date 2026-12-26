"""Single WSL-to-Windows process handoff for selected native targets.

WSL only selects the registered Windows Python and sends a minimal locator
payload through stdin.  The Windows child owns the native lock, STOP gate,
credential read and one submission; a timeout or unreadable receipt remains
uncertain and never falls back to local HTTP.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path, PureWindowsPath
from typing import Any

from paos_installation import (InstallationProblem, load_installation_descriptor,
                               resolve_installation_path)
from paos_workstation import posix_windows_drive_locator

from .base import InjectionError, InjectionUncertain, Receipt, Target


def deliver(target: Target, message: str | None, model: Any, *,
            receiver_status: bool = False, request_id: str | None = None) -> Receipt | dict[str, Any]:
    """One WSL->Windows process handoff, selected before any native send."""
    extension = target["extension"]
    python = str(extension.get("windows_python") or "")
    if not PureWindowsPath(python).is_absolute() or not python.lower().endswith(".exe"):
        raise ValueError("extension.windows_python must name an absolute Windows Python .exe")
    try:
        installation = load_installation_descriptor(resolve_installation_path())
    except InstallationProblem as exc:
        raise InjectionError(f"Windows installation unavailable: {exc}") from exc
    source = str(installation.get("source_root") or "")
    if not installation.get("configured") or not PureWindowsPath(source).is_absolute():
        raise InjectionError("Windows execution requires a registered Windows Source installation")
    argv = [posix_windows_drive_locator(python), "-X", "utf8", "-B",
            str(PureWindowsPath(source) / "scripts" / "runtime_injection.py")]
    # Transfer configured target locators, never caller credentials.
    child_target = {"runtime": target["runtime"], "session_id": target["session_id"],
                    "extension": {"execution_environment": "windows"}}
    if target["runtime"] == "codex":
        child_target["extension"]["receiver_runtime_file"] = extension["receiver_runtime_file"]
    else:
        for field in ("api_version", "base_url", "auth_file"):
            child_target[field] = target[field]
    for field in ("stop_file", "timeout_seconds"):
        if field in target:
            child_target[field] = target[field]
    request = {"target": child_target, "receiver_status": True} if receiver_status else {"target": child_target, "message": message}
    if request_id is not None:
        request["request_id"] = request_id
    if model is not None:
        request["model"] = model
    try:
        result = subprocess.run(argv, input=json.dumps(request, ensure_ascii=False).encode("utf-8"),
                                capture_output=True, timeout=float(target.get("timeout_seconds", 30)) + 5)
    except subprocess.TimeoutExpired as exc:
        raise InjectionUncertain("Windows receipt not confirmed after timeout; do not resend") from exc
    except OSError as exc:
        raise InjectionError(f"Windows execution unavailable ({type(exc).__name__}); no alternate route",
                             code="windows_execution_unavailable", state="caller_environment_unavailable",
                             repair_owner="caller_installation_owner") from exc
    try:
        receipt = json.loads(result.stdout.decode("utf-8-sig"))
    except (UnicodeError, ValueError) as exc:
        raise InjectionUncertain("Windows receipt unreadable; do not resend") from exc
    if receiver_status:
        if (result.returncode != 0 or not isinstance(receipt, dict) or not isinstance(receipt.get("receiver"), dict)
                or receipt.get("session_id") != target["session_id"]):
            raise InjectionError("Windows receiver status not confirmed", code="receiver_status_unknown")
        return receipt["receiver"]
    if isinstance(receipt, dict) and receipt.get("uncertain") is True:
        raise InjectionUncertain("Windows native delivery not confirmed; do not resend", diagnostic=receipt.get("diagnostic"))
    if isinstance(receipt, dict) and receipt.get("accepted") is False and result.returncode != 0:
        raise InjectionError(str(receipt.get("error") or "Windows native injection rejected; do not resend"),
                             code=receipt.get("error_code", "native_rejected"),
                             state=receipt.get("state", "native_rejected"),
                             repair_owner=receipt.get("repair_owner", "target_owner"),
                             next_action=receipt.get("next_action", "原Owner核本人入口；不换路或自动重发。"),
                             diagnostic=receipt.get("diagnostic"))
    if (result.returncode != 0 or not isinstance(receipt, dict) or receipt.get("accepted") is not True
          or receipt.get("runtime") != target["runtime"] or receipt.get("session_id") != target["session_id"]
          or (request_id is not None and receipt.get("request_id") != request_id)):
        raise InjectionUncertain("Windows receipt identity/acceptance not confirmed; do not resend")
    return {**receipt, "execution_environment": "windows"}
