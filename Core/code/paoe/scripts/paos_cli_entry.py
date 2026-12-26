"""读取原工位和恢复材料。仅显式恢复时准备该工位的接收器。"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from paos_agent_numbers import staff_number as agent_staff_number
from paos_attention_service import (
    AttentionServiceProblem,
    list_project_mail_inputs as attention_list_project_mail_inputs,
)
from paos_cli_identity import _registry_authoritative_or_none, _session_detail
from paos_cli_io import CliError
from paos_contact import runtime_contact
from paos_home import HomeProblem, project_agent_home
from paos_installation import InstallationProblem, effective_data_root, load_installation_descriptor
from paos_mail import MailProblem, dispatch_status, list_mail
from paos_orient import (
    _orient_library_roots,
    _orient_next_action,
    _orient_source_root,
    _orient_todo_contract_issues,
    _todo_current_view,
    _todo_open_tasks,
    read_recovery_inputs,
    render_orient,
    render_recovery_read,
)
from paos_registry import ProjectRegistry, RegistryProblem
from paos_workstation import WorkstationProblem, posix_windows_drive_locator, read_fixed_workstation
from runtime_injection import InjectionError


ORIENT_SCHEMA = "paos-orient/v1"


def _workstation(root: Path | None, agent_id: str, issues: list[dict[str, str]]) -> dict[str, Any]:
    """Keep ENTRY available for repairs even when the workstation cannot be fully read."""
    workstation_view: dict[str, Any] = {}
    if root is None:
        issues.append(
            {
                "kind": "project_root_missing",
                "detail": "Project 未登记 root_path，且未提供 --root；固定工位不可读。",
            }
        )
    else:
        try:
            workstation_view = read_fixed_workstation(
                root, agent_id, tolerate_todo_errors=True
            )
        except WorkstationProblem as problem:
            issues.append(
                {
                    "kind": "workstation",
                    "code": str(problem.code),
                    "detail": f"固定工位不可读（{problem.code}）：{problem}",
                }
            )
            workstation = root / "Workstations" / agent_id
            workstation_view = {
                "workstation_path": str(workstation),
                "entry_path": str(workstation / "ENTRY.md"),
                "entry_exists": (workstation / "ENTRY.md").is_file(),
                "todo_path": str(workstation / "TODO.md"),
                "todo": {},
                "todo_error": {"code": problem.code, "detail": str(problem)},
                "mailbox": {},
            }

    return workstation_view


def _todo_view(workstation_view: dict[str, Any], project_id: str, agent_id: str,
               issues: list[dict[str, str]]) -> dict[str, Any]:
    """Never derive a next action from an unreadable or mismatched TODO."""
    todo = workstation_view.get("todo") if isinstance(workstation_view.get("todo"), dict) else {}
    todo_error = workstation_view.get("todo_error")
    contract_issues = (
        _orient_todo_contract_issues(todo, project_id, agent_id)
        if workstation_view and not todo_error
        else []
    )
    todo_trusted = bool(workstation_view) and not bool(todo_error) and not contract_issues
    current = _todo_current_view(todo) if todo_trusted else {}
    open_tasks = _todo_open_tasks(todo) if todo_trusted else []
    if todo_error:
        issues.append(
            {
                "kind": "todo_read",
                "code": str(todo_error.get("code") or "todo_unavailable"),
                "detail": str(todo_error.get("detail") or "固定工位 TODO 不可读取。"),
            }
        )
    if contract_issues:
        issues.append(
            {
                "kind": "todo_contract",
                "code": "todo_contract_invalid",
                "detail": "TODO 当前区格式或身份不完整；仍显示固定工位 ENTRY，不从 TODO 历史推断下一步。",
            }
        )

    return {
        "workstation_path": workstation_view.get("workstation_path", ""),
        "path": workstation_view.get("todo_path", ""),
        "schema": todo.get("schema", ""),
        "trusted": todo_trusted,
        "current": current,
        "open_tasks": open_tasks,
        "counts": todo.get("counts") or {},
        "missing_sections": todo.get("missing_sections") or [],
        "issues": contract_issues,
        "read_error": todo_error,
    }


def _mail_view(root: Path | None, project: dict[str, Any], agent_id: str,
               workstation_mailbox: dict[str, Any], schema: str,
               issues: list[dict[str, str]]) -> dict[str, Any]:
    """The current inbox counts unresolved work, including read but unhandled letters."""
    mail_count = int(workstation_mailbox.get("message_count") or 0)
    unhandled_mail_count = 0
    if root is not None and workstation_mailbox.get("ready"):
        try:
            if schema == "paos-todo/v4":
                mail_listing = attention_list_project_mail_inputs(
                    root=root,
                    project=project,
                    agent_id=agent_id,
                )
                mail_count = int(mail_listing.get("count") or 0)
                unhandled_mail_count = int(
                    mail_listing.get("unresolved_count")
                    if mail_listing.get("unresolved_count") is not None
                    else mail_listing.get("pending_count") or 0
                )
            else:
                mail_listing = list_mail(root, agent_id)
                mail_count = int(mail_listing.get("count") or 0)
                unhandled_mail_count = int(mail_listing.get("unhandled_count") or 0)
                for item in mail_listing.get("items") or []:
                    if isinstance(item, dict) and item.get("handling_error"):
                        issues.append(
                            {
                                "kind": "mail_handling_record",
                                "detail": str((item.get("handling_error") or {}).get("detail") or "Mail handled 记录无效。"),
                            }
                        )
        except (MailProblem, AttentionServiceProblem) as problem:
            issues.append(
                {
                    "kind": "durable_mail",
                    "code": str(getattr(problem, "code", "mail_unavailable")),
                    "detail": str(problem),
                }
            )
            unhandled_mail_count = mail_count
    return {
        "state": "ready" if workstation_mailbox.get("ready") else "unavailable",
        "count": mail_count,
        "unhandled_count": unhandled_mail_count,
        "path": workstation_mailbox.get("path", ""),
    }


def _read_orient_inputs(
    registry: ProjectRegistry,
    project_id: str,
    agent_id: str,
    *,
    root_override: str | None,
    installation_path: Path,
) -> dict[str, Any]:
    project = registry.read(project_id)
    if not isinstance(project, dict):
        raise CliError("Project response is missing project", error_code="invalid_response")
    detail = _session_detail(project, agent_id)
    session = detail.get("session")
    if not isinstance(session, dict):
        raise CliError("Session Detail is missing session", error_code="invalid_response")

    root_raw = str(root_override or project.get("root_path") or "").strip()
    root = (
        Path(posix_windows_drive_locator(root_raw)).expanduser()
        if root_raw
        else None
    )
    issues: list[dict[str, str]] = []
    workstation_view = _workstation(root, agent_id, issues)
    todo = _todo_view(workstation_view, project_id, agent_id, issues)
    try:
        installation = load_installation_descriptor(installation_path)
    except InstallationProblem as problem:
        installation = None
        issues.append(
            {
                "kind": "installation_descriptor_invalid",
                "code": problem.code,
                "detail": str(problem),
            }
        )
    installation_roots = _orient_library_roots(installation, issues)
    source_root = _orient_source_root(installation, issues)
    mailbox = _mail_view(root, project, agent_id, workstation_view.get("mailbox") or {}, todo["schema"], issues)
    project_root = str(root) if root is not None else ""
    payload = {
        "ok": True,
        "schema": ORIENT_SCHEMA,
        "project_revision": project.get("revision"),
        "identity": {
            "project_id": project_id,
            "project_name": project.get("name"),
            "agent_id": agent_id,
            "identity_id": session.get("identity_id"),
            "agent_label": session.get("agent_label"),
            "status": session.get("status"),
            "registered_home": agent_id in set(project.get("homes") or []),
        },
        "project": {
            "root_path": project_root,
            "source_root": source_root,
            "library_roots": installation_roots,
        },
        "entry": {
            "path": workstation_view.get("entry_path", ""),
            "available": bool(workstation_view.get("entry_exists")),
        },
        "todo": todo,
        "communication": {"durable_mail": mailbox},
        "runtime_reachability": "unknown",
        "inconsistencies": issues,
        "next_action": _orient_next_action(
            mailbox["unhandled_count"], todo["current"], todo["open_tasks"], todo["trusted"],
        ),
        "expand": {
            "inbox": f"paos inbox {project_id} {agent_id}",
            "project": f"paos project show {project_id}",
        },
    }
    return payload


def _execute_orient_read(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path,
) -> Any:
    """Short read-only path: resolve Home and read the five originals only."""
    project = registry.read(args.project_id)
    root_raw = str(args.root or project.get("root_path") or "").strip()
    if not root_raw:
        raise CliError("Project 未登记 root_path，无法读取恢复原文。",
                       error_code="orient_project_root_missing")
    root = Path(posix_windows_drive_locator(root_raw)).expanduser()
    try:
        ref = project_agent_home(project=project, agent_id=args.agent_id,
                                 root_override=str(root), require_existing=True)
    except HomeProblem as problem:
        raise CliError(str(problem), error_code=getattr(problem, "code", "home_unavailable"),
                       details=getattr(problem, "details", {})) from problem
    home = Path(ref["home_path"])
    recovery = read_recovery_inputs(project_root=root, home_path=home)
    failed = [item for item in recovery["documents"]
              if not item["present"] and item["state"] != "optional_missing"]
    if failed:
        detail = [{"key": item.get("key"), "label": item.get("label"),
                   "path": item["path"], "state": item.get("state"), "error": item.get("error")}
                  for item in failed]
        raise CliError(
            "恢复原文缺失或不可读：" + ", ".join(item["path"] for item in failed),
            error_code="orient_read_source_unavailable",
            details={"documents": detail},
        )
    payload = {
        "ok": True,
        "schema": ORIENT_SCHEMA,
        "identity": {
            "project_id": args.project_id,
            "agent_id": args.agent_id,
            "registered_home": args.agent_id in set(project.get("homes") or []),
        },
        "project": {"root_path": str(root)},
        "recovery": recovery,
    }
    label = agent_staff_number(
        args.agent_id,
        explicit_path=str(getattr(args, "agent_numbers_file", None) or ""),
        installation_path=installation_path,
    )
    if label:
        payload["identity"]["staff_number"] = label
        payload["staff_number"] = label
    receiver = None
    if getattr(args, "resume_owner", False):
        payload.update(_resume_owner(installation_path, ref))
        receiver = payload["receiver_preparation"]
    if args.json_output:
        return payload
    originals = render_recovery_read(payload)
    if hints := payload.get("closeout_hints"):
        from paos_mint_closeout import render_hints
        originals += "\n\n" + render_hints(hints)
    return f"{receiver['systemMessage']}\n\n{originals}" if receiver else originals


def _resume_owner(installation_path: Path, home: dict[str, Any]) -> dict[str, Any]:
    receiver = _prepare_resume_receiver(installation_path, home)
    result = {"receiver_preparation": receiver}
    if receiver["ok"]:
        from paos_mint_closeout import on_resume

        data = effective_data_root(load_installation_descriptor(installation_path))
        if hints := on_resume(data, home):
            result["closeout_hints"] = hints
    return result


def _prepare_resume_receiver(installation_path: Path, home: dict[str, Any]) -> dict[str, Any]:
    from codex_receiver_session_start import prepare_current
    from wakeup_native.codex_receiver import ReceiverError

    try:
        message = prepare_current(installation_path=installation_path, expected_home=home)
    except (ReceiverError, InjectionError, InstallationProblem, AttentionServiceProblem,
            HomeProblem, RegistryProblem, WorkstationProblem, OSError, ValueError, KeyError) as problem:
        message = f"receiver_prepare_unavailable: {getattr(problem, 'code', str(problem))}"
    return {
        "ok": message.startswith(("receiver_prepare_started:", "receiver_prepare_reused:")),
        "systemMessage": message,
    }


def execute_orient(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path,
) -> Any:
    resume = getattr(args, "resume_owner", False)
    if resume and args.root:
        raise CliError("复工使用本人登记的 Project root。", error_code="orient_resume_root_override")
    if resume or getattr(args, "read_originals", False):
        return _execute_orient_read(args, registry, installation_path)
    payload = _read_orient_inputs(
        registry,
        args.project_id,
        args.agent_id,
        root_override=args.root,
        installation_path=installation_path,
    )
    label = agent_staff_number(
        args.agent_id,
        explicit_path=str(getattr(args, 'agent_numbers_file', None) or ''),
        installation_path=installation_path,
    )
    if label:
        payload["identity"]["staff_number"] = label
        payload["staff_number"] = label
    return payload if args.json_output else render_orient(payload)


def execute_status(args: argparse.Namespace, registry: ProjectRegistry, installation_path: Path) -> dict[str, Any]:
    """工位事实 + Contact；不查询已经退出包的 Core HTTP 服务。"""
    view = _read_orient_inputs(registry, args.project_id, args.agent_id,
                               root_override=args.root, installation_path=installation_path)
    root = Path(view["project"]["root_path"])
    result = {"ok": view["ok"], "schema": "paos-status/v2", "work": view,
              "contact": runtime_contact(root, args.agent_id, installation_path=installation_path),
              "backend": "local_files", "http_service_required": False}
    if args.message_id:
        result["delivery"] = dispatch_status(root, args.message_id,
            installation_path=installation_path, project_id=args.project_id,
            registry_lookup=_registry_authoritative_or_none(str(installation_path)))
    return result
