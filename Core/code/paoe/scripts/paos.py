#!/usr/bin/env python3
"""PAOE 命令入口。参数见 paos_cli_parser，按命令分派到业务模块，统一输出回执。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from sqlite3 import Error as SqliteError
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from paos_cli_io import CliError, RestClient, text_arg
from paos_cli_parser import build_parser, parse_command


def _user_errors() -> tuple[type[Exception], ...]:
    """Only materialize errors from other command families on the error path."""
    from paos_installation import InstallationProblem
    from paos_registry import RegistryProblem
    from paos_agent_numbers import NumbersProblem
    from paos_attention_home import AttentionServiceProblem
    from paos_home import HomeProblem
    from paos_library import LibraryProblem
    from paos_mail import MailProblem
    from paos_notice import NoticeProblem
    from paos_todo import TodoProblem
    from paos_workstation import WorkstationProblem
    return (CliError, RegistryProblem, InstallationProblem, LibraryProblem, NumbersProblem,
            WorkstationProblem, HomeProblem, MailProblem, NoticeProblem, AttentionServiceProblem,
            TodoProblem, SqliteError, OSError, ValueError)


def _installed_cat(args: argparse.Namespace, installation: Path) -> None:
    """Scope implicit room calls to the plugin serving this installation.

    Standalone source users and explicit URLs retain their existing endpoints.
    In the desktop distribution, an absent optional plugin must not route a
    request to another profile's room at a guessed default port.
    """
    field = "url" if args.command == "cat" else "cat_url"
    if not hasattr(args, field):
        return
    if getattr(args, field) not in (None, "", "http://127.0.0.1:8870"):
        return
    from paos_installation import load_installation_descriptor
    profile = load_installation_descriptor(installation)
    if not profile["configured"] or Path(profile["source_root"]).parent.parent.parent.name != "paoe-core":
        return
    from paos_plugin_worker import Worker
    status = Worker(installation, "cat").status()
    endpoint = status.get("endpoint") if status["running"] else None
    if not endpoint and args.command in {"cat", "team-plan", "task"}:
        raise CliError("请在这个库里启用 PAOE CAT 圆桌。", error_code="cat_unavailable")
    setattr(args, field, endpoint)
    args.cat_offline = not endpoint


def execute(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    *,
    installation_path: Path | None = None,
) -> Any:
    from paos_cli_identity import (
        _resolve_agent_identity, _resolve_staff_number_recipients,
        _session_detail, _validate_resolved_identity_subject,
    )
    from paos_installation import effective_data_root, load_installation_descriptor, resolve_installation_path
    resolved_installation_path = installation_path or resolve_installation_path(
        getattr(args, "installation_file", None)
    )
    # Existing recipients resolve once. Registration and historical reads use the given ID.
    creates_registration = args.command == "project" and args.project_command in {"register", "home-add"}
    creates_workstation = args.command == "workstation" and args.workstation_command == "init"
    reads_history = args.command == "attention" and args.attention_command == "history-read"
    if not (creates_registration or creates_workstation or reads_history):
        _resolve_staff_number_recipients(args)
        _validate_resolved_identity_subject(args, registry, resolved_installation_path)
    _installed_cat(args, resolved_installation_path)
    if args.command == "cat":
        from paos_mint import cat_event
        from paos_cat_cli import execute_cat
        return execute_cat(
            args, RestClient(args.url, service="CAT"), text_arg,
            installation=resolved_installation_path,
            checkpoint=lambda room, mid, name: cat_event(
                effective_data_root(load_installation_descriptor(resolved_installation_path)),
                room, mid, name))

    if args.command == "mint":
        from paos_mint import execute as execute_mint
        if args.mint_command == "sleep-mail":
            args.body = text_arg(args.body, "mail body", required=True)
        return execute_mint(args, resolved_installation_path)

    if args.command == "install":
        from paos_cli_setup import execute_install
        return execute_install(args, resolved_installation_path)

    if args.command == "workstation":
        from paos_cli_setup import execute_workstation
        return execute_workstation(args, registry, resolved_installation_path)
    if args.command == "work":
        from paos_work_guard import execute as execute_work
        return execute_work(args, resolved_installation_path)
    if args.command == "data":
        from paos_data_cli import execute_data
        return execute_data(args, resolved_installation_path)

    if args.command == "orient":
        from paos_cli_entry import execute_orient
        return execute_orient(args, registry, resolved_installation_path)

    if args.command in {"context", "stage", "content", "search"}:
        from paos_phase_cli import execute_phase
        return execute_phase(args, resolved_installation_path, _resolve_agent_identity, RestClient)
    if args.command == "task":
        from paos_cli_task import execute_task
        return execute_task(args, resolved_installation_path)
    if args.command == "team-plan":
        from paos_team_plan_cli import execute_team_actions
        return execute_team_actions(args, resolved_installation_path, _resolve_agent_identity, RestClient, text_arg)
    if args.command == "input-cleanup":
        from paos_input_cleanup import execute_cleanup
        return execute_cleanup(args, resolved_installation_path)

    if args.command == "status":
        from paos_cli_entry import execute_status
        return execute_status(args, registry, resolved_installation_path)

    if args.command == "inbox":
        project = registry.read(args.project_id)
        if not isinstance(project, dict):
            raise CliError("Project response is missing project", error_code="invalid_response")
        _session_detail(project, args.agent_id)
        from paos_inbox_cli import execute_inbox
        return execute_inbox(args, project)

    if args.command in {"team", "peers"}:
        from paos_roster_cli import execute_roster
        return execute_roster(args, registry)

    if args.command == "library":
        from paos_library_cli import execute_library
        return execute_library(args, resolved_installation_path)

    if args.command == "attention":
        from paos_cli_attention import execute_attention
        return execute_attention(args, registry, resolved_installation_path)

    if args.command == "mail":
        from paos_cli_mail import execute_mail
        return execute_mail(args, registry, resolved_installation_path)

    if args.command == "agent":
        from paos_cli_agent import execute_agent
        return execute_agent(args, registry, resolved_installation_path)

    if args.command == "wake":
        from paos_cli_wake import execute_wake
        return execute_wake(args, registry, resolved_installation_path)

    if args.command == "health":
        from paos_cli_setup import execute_health
        return execute_health(resolved_installation_path)

    if args.command == "project":
        from paos_cli_setup import execute_project
        return execute_project(args, registry, resolved_installation_path)

    raise CliError("unsupported command", error_code="unsupported_command")


def render_plain_error(exc: CliError) -> str:
    lines = [f"ERROR [{exc.error_code or 'cli_error'}]: {exc}"]
    os_error = (exc.details or {}).get("os_error")
    if os_error:
        lines.append(f"CAUSE: {os_error}")
    for issue in (exc.details or {}).get("issues") or []:
        locator = issue.get("locator") or issue.get("path") or ""
        lines.append(
            f"- [{issue.get('kind') or 'item'}] {issue.get('raw') or locator}"
            f" -> {issue.get('reason') or 'unknown'}"
        )
    if exc.hint:
        lines.append(f"HINT: {exc.hint}")
    if exc.operation_id:
        lines.append(f"operation: {exc.operation_id}")
    if exc.revision is not None:
        lines.append(f"revision: {exc.revision}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """One invocation owns one resolved installation and error boundary.

    Restore the caller's installation and library environment even on errors.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    batch_input = os.environ.pop("PAOS_BATCH_INPUT", "")
    if "\r" in batch_input or "\n" in batch_input:
        message = "Windows .cmd 会截断多行参数，未执行。请用 paos.ps1，或 --body @FILE（UTF-8）或 --body -（标准输入）。"
        error = CliError(message, error_code="multiline_batch_input")
        print(json.dumps(error.as_dict(), ensure_ascii=False) if "--json" in sys.argv
              else message, file=sys.stderr)
        return 2
    args = parse_command(sys.argv[1:] if argv is None else argv)
    from paos_installation import posix_windows_drive_locator, resolve_installation_path
    from paos_registry import ProjectRegistry
    installation_path = resolve_installation_path(args.installation_file)
    # All Home/Contact helpers use this one explicit installation, including
    # cross-project delivery. Scope is this invocation, restored for embedding.
    previous = os.environ.get("PAOS_INSTALLATION_FILE")
    previous_roots = os.environ.get("PAOS_LIBRARY_ROOTS_CONFIG")
    os.environ["PAOS_INSTALLATION_FILE"] = str(installation_path)
    # Generated ENTRY commands pin the selected registry for this invocation.
    # Other commands keep the pre-existing environment/installation priority.
    if args.library_roots_config:
        os.environ["PAOS_LIBRARY_ROOTS_CONFIG"] = str(
            Path(posix_windows_drive_locator(args.library_roots_config)).expanduser().resolve()
        )
    try:
        result = execute(args, ProjectRegistry(installation_path), installation_path=installation_path)
        # Keep the one-time cue visible even when the host clips a long notice receipt.
        if isinstance(result, dict) and "guidance_hint" in result:
            result = {"guidance_hint": result["guidance_hint"], **result}
        print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if isinstance(result, dict) and result.get("ok") is False else 0
    except _user_errors() as exc:
        error = exc if isinstance(exc, CliError) else CliError(str(exc),
            error_code=getattr(exc, "code", "local_operation_failed"),
            details=getattr(exc, "details", {}))
        print(json.dumps(error.as_dict(), ensure_ascii=False) if args.json_output
              else render_plain_error(error), file=sys.stderr)
        return 1
    finally:
        if previous is None:
            os.environ.pop("PAOS_INSTALLATION_FILE", None)
        else:
            os.environ["PAOS_INSTALLATION_FILE"] = previous
        if args.library_roots_config:
            if previous_roots is None:
                os.environ.pop("PAOS_LIBRARY_ROOTS_CONFIG", None)
            else:
                os.environ["PAOS_LIBRARY_ROOTS_CONFIG"] = previous_roots


if __name__ == "__main__":
    raise SystemExit(main())
else:
    # Maintenance scripts also import these original entry points directly.
    # Terminal calls load only the selected command in execute() above.
    from paos_cli_entry import _prepare_resume_receiver
    from paos_cli_setup import _allocate_staff_number
    from paos_cli_wake import _inject_from_contact_store, _remind_via_native, execute_wake
