"""One Contact command for registered Homes and the optional legacy launcher.

The shared entry takes an explicit Home. A local launcher pins its own identity
and path instead. Neither mode changes grants or creates receiver credentials.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from paos_attention_home import AttentionServiceProblem, resolve_home_by_registry
from paos_attention_service import read_home_state
from paos_contact import runtime_contact
from paos_installation import resolve_installation_path
from paos_workstation import posix_windows_drive_locator


class ContactEntryError(Exception):
    pass


def _contact_store_root(ref: dict) -> Path:
    """Existing install/Contact locator: Project native-target store lives at the
    Project root's private-data, not inside the Home directory; the Rooter Home's
    own Contact store root is the registered Rooter Home."""
    if ref["home_kind"] == "project_agent":
        root_text = str(ref.get("project_root") or "").strip()
        if not root_text:
            raise ContactEntryError("contact_project_root_missing")
        return Path(posix_windows_drive_locator(root_text)).expanduser()
    return Path(str(ref["home_path"]))


def cmd_status(ref, installation, full=False):
    runtime = runtime_contact(_contact_store_root(ref), ref["home_id"], installation_path=installation)
    payload = {
        "schema": "paos-contact/v1",
        "action": "status",
        "mode": "full" if full else "compact",
        "home": ref,
        "runtime_contact": runtime,
        "capabilities": {
            "status": "supported_read_only",
            "full_status": "supported_read_only",
            "notify": "internal_project_agent_or_authorized_external_caller",
            "prepare": "manual_native_owner_only",
            "send": "authorized_external_caller_only",
        },
    }
    if full:
        payload["read_model"] = read_home_state(ref).get("read_model") or {}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_notify(ref, installation, message_id: str, caller: str = "", token_stdin: bool = False, remind: bool = False):
    if not caller:
        if remind or token_stdin:
            raise ContactEntryError("external_caller_required")
        return _cmd_notify_internal(ref, installation, message_id)
    from paos_external_contact import ExternalContactProblem, notify_external

    try:
        result = notify_external(
            installation_file=installation, caller_id=caller,
            token=_external_token(token_stdin), home_ref=ref,
            external_id=message_id, remind=bool(remind),
        )
    except ExternalContactProblem as error:
        print(json.dumps({
            "schema": "paos-contact/v1", "action": "notify", "home": ref,
            "state": "rejected", "error_code": error.code, "error": str(error),
        }, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps({"schema": "paos-contact/v1", "action": "notify", "home": ref, "result": result}, ensure_ascii=False, indent=2))
    return 0


def _cmd_notify_internal(ref, installation, message_id: str):
    if ref["home_kind"] != "project_agent" or not ref["project_id"]:
        print(json.dumps({
            "schema": "paos-contact/v1", "action": "notify", "home": ref,
            "state": "unsupported", "reason": "rooter_notify_not_in_project_mail_contract",
        }, ensure_ascii=False, indent=2))
        return 2
    scripts = Path(__file__).resolve().parent
    command = [
        sys.executable, "-X", "utf8", "-B", str(scripts / "paos.py"),
        "--installation-file", str(installation), "--json", "attention", "notify", ref["project_id"], message_id,
        "--agent", ref["home_id"],
    ]
    completed = subprocess.run(command, check=False)
    return int(completed.returncode)


def cmd_prepare(ref, installation):
    runtime = runtime_contact(_contact_store_root(ref), ref["home_id"], installation_path=installation)
    receiver = runtime.get("receiver") if isinstance(runtime, dict) else None
    state = "already_prepared" if isinstance(receiver, dict) and receiver.get("prepared") is True else "manual_native_owner_required"
    print(json.dumps({
        "schema": "paos-contact/v1",
        "action": "prepare",
        "home": ref,
        "state": state,
        "performed": False,
        "reason": "contact entry never synthesizes SessionStart or copies native credentials",
        "runtime_contact": runtime,
    }, ensure_ascii=False, indent=2))
    return 0


def _external_token(token_stdin: bool) -> str:
    if token_stdin:
        return sys.stdin.read().strip()
    return os.environ.get("PAOS_EXTERNAL_TOKEN", "")


def cmd_send(ref, installation, message_id: str, body_file: str, remind: bool, caller: str = "", token_stdin: bool = False):
    if not caller:
        print(json.dumps({
            "schema": "paos-contact/v1", "action": "send", "home": ref,
            "state": "unsupported",
            "reason": "external caller identity is required; internal callers continue to use agent send",
        }, ensure_ascii=False, indent=2))
        return 2
    from paos_external_contact import ExternalContactProblem, send_external

    try:
        result = send_external(
            installation_file=installation, caller_id=caller,
            token=_external_token(token_stdin), home_ref=ref,
            external_id=message_id, subject="External message", body_file=body_file,
            remind=bool(remind),
        )
    except ExternalContactProblem as error:
        print(json.dumps({
            "schema": "paos-contact/v1", "action": "send", "home": ref,
            "state": "rejected", "error_code": error.code, "error": str(error),
        }, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps({"schema": "paos-contact/v1", "action": "send", "home": ref, "result": result}, ensure_ascii=False, indent=2))
    return 0


def _configure_utf8_stdout():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def main(argv=None, *, local=None):
    _configure_utf8_stdout()
    parser = argparse.ArgumentParser(description="PAOS per-Home thin contact entry")
    if local is None:
        parser.add_argument("--installation-file")
        parser.add_argument("--home", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="Read compact contact status; --full also reads Home/TODO/Notice history")
    status.add_argument("--full", action="store_true", help="Read the complete Home read model (TODO/Tasks/Notice history)")
    notify = sub.add_parser("notify", help="Request activation for an existing durable Mail source")
    notify.add_argument("--caller", default="")
    notify.add_argument("--message-id", required=True)
    notify.add_argument("--token-stdin", action="store_true")
    notify.add_argument("--remind", action="store_true")
    sub.add_parser("prepare", help="Report whether native preparation is already present; never synthesizes a SessionStart event")
    send = sub.add_parser("send", help="Authorized external durable send through this exact Home")
    send.add_argument("--caller", default="")
    send.add_argument("--message-id", required=True)
    send.add_argument("--body-file", required=True)
    send.add_argument("--remind", action="store_true")
    send.add_argument("--token-stdin", action="store_true")
    args = parser.parse_args(argv)
    if local is None:
        installation = resolve_installation_path(args.installation_file)
        home_id = args.home
    else:
        installation, home_id, kind, directory = local
    try:
        ref = resolve_home_by_registry(home_id, installation_file=str(installation))
        if local is not None:
            if Path(ref["home_path"]).resolve() != directory:
                raise ContactEntryError("contact_home_locator_mismatch")
            if ref["home_kind"] != kind:
                raise ContactEntryError("contact_home_kind_mismatch")
        if args.command == "status":
            return cmd_status(ref, installation, args.full)
        if args.command == "notify":
            return cmd_notify(ref, installation, args.message_id, args.caller, args.token_stdin, args.remind)
        if args.command == "prepare":
            return cmd_prepare(ref, installation)
        return cmd_send(ref, installation, args.message_id, args.body_file, args.remind, args.caller, args.token_stdin)
    except (ContactEntryError, AttentionServiceProblem) as exc:
        print(json.dumps({
            "schema": "paos-contact/v1",
            "state": "unavailable",
            "error": str(exc),
        }, ensure_ascii=False, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
