"""按原号读信、认领、回告及清理。历史原件与当前工位的读取路径分开。"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from paos_attention_service import (
    ATTENTION_SERVICE_SCHEMA,
    AttentionServiceProblem,
    handle_mail_input as attention_handle_mail_input,
    list_project_mail_inputs as attention_list_project_mail_inputs,
    read_project_mail_input as attention_read_project_mail_input,
    send_mail_source as attention_send_mail_source,
    resolve_home_by_registry,
)
from paos_cli_identity import (
    _canonical_identity_and_aliases,
    _registered_rooter_home,
    _registry_authoritative_or_none,
    find_by_id,
)
from paos_cli_io import CliError, text_arg
from paos_installation import (
    effective_data_root,
    load_installation_descriptor,
    resolve_installation_path,
)
from paos_mail import MailProblem
from paos_mail_tracking import handoff_status, sent_task_status, track_sent_mail
from paos_notice import NoticeProblem
from paos_registry import ProjectRegistry
from paos_todo import TodoProblem
from paos_workstation import posix_windows_drive_locator


def send_letter(args: argparse.Namespace, root: Path, project: dict[str, Any],
                installation_path: Path, remind: bool) -> dict[str, Any]:
    """Write one envelope. The command decides who to remind after persistence."""
    return {"ok": True, **attention_send_mail_source(
        installation_path=installation_path, root=root, project=project,
        subject=text_arg(args.subject, "mail subject", required=True),
        body=text_arg(args.body, "mail body"), recipients=list(args.to or []),
        broadcast=bool(args.broadcast), sender_kind=str(args.sender_kind or "human"),
        sender_id=str(args.sender_id or ""), message_id=str(args.message_id or ""),
        request_activation=remind,
    )}


def _cleanup_mail_result(result: dict[str, Any], args: argparse.Namespace, installation: Path | None) -> dict[str, Any]:
    """办完一封信只评估本信。其他输入仍由本人处理。

    调用者要分别读取 task_state 和 cleanup。比如成果暂时打不开，
    一项工作可以已经完成，输入仍留在原位等待补足可追溯的去向。
    """
    from paos_input_cleanup import cleanup_completed_task
    from paos_guidance import with_guidance_hint
    preserved = args.preserved_ref or (args.artifact_ref if not args.close_task else "")
    result["cleanup"] = (cleanup_completed_task(result["home"], result["task_id"],
                         preserved, installation=installation,
                         message_id=result["message_id"])
                         if result.get("task_state") == "done"
                         else {"complete": False, "state": "task_unfinished", "task_id": result["task_id"]})
    return result if result.get("closeout_hints") else with_guidance_hint(result, "result")


def _reply(args: argparse.Namespace, root: Path, project: dict[str, Any],
           installation_path: Path | None, agent_aliases: set[str]) -> dict[str, Any]:
    """Resolve the original parties before sending. Handle the input only after delivery."""
    find_by_id(project.get("sessions", []), args.agent_id, "Agent")
    original = attention_read_project_mail_input(
        root=root,
        project=project,
        agent_id=args.agent_id,
        message_id=args.in_reply_to,
        recipient_aliases=agent_aliases,
    )
    original_mail = original.get("mail") or {}
    metadata = original_mail.get("metadata")
    if (
        not isinstance(metadata, dict)
        or metadata.get("recipient_agent_id") not in agent_aliases
    ):
        raise CliError(
            "被回复的 Mail 不属于该 Agent 的收件箱。",
            error_code="mail_reply_source_mismatch",
        )
    recipient_id = str(metadata.get("sender_id") or "").strip()
    if metadata.get("sender_kind") != "agent" or not recipient_id:
        raise CliError(
            "原 Mail 不是由 Project Agent 发送，无法通过 Agent Mail 回复。",
            error_code="mail_reply_target_unavailable",
            hint="对 Human 的正式请求请使用 paos session request-create。",
        )
    recipient_id = _canonical_identity_and_aliases(
        recipient_id, installation_path)[0]
    # Resolve before replying so a missing address leaves the original open.
    resolve_home_by_registry(
        recipient_id, installation_file=getattr(args, "installation_file", None)
    )
    original_subject = str(metadata.get("subject") or "").strip()
    subject = text_arg(args.subject, "mail subject") or f"Re: {original_subject}"
    body = (
        f"In reply to: `{args.in_reply_to}`\n\n"
        + text_arg(args.body, "mail body", required=True)
    )
    reply = attention_send_mail_source(
        installation_path=installation_path,
        root=root,
        project=project,
        subject=subject,
        body=body,
        recipients=[recipient_id],
        sender_kind="agent",
        sender_id=args.agent_id,
        message_id=str(args.message_id or ""),
        request_activation=False,
    )
    notice = original["notice"]
    if notice["state"] == "handled" or notice.get("claimed"):
        handling = {"schema": ATTENTION_SERVICE_SCHEMA, "home": original["home"], "notice": notice}
    else:
        handling = attention_handle_mail_input(
            root=root,
            project=project,
            agent_id=args.agent_id,
            message_id=args.in_reply_to,
            resolution="replied",
            action_ref=str((reply.get("mail") or {}).get("message_id") or ""),
            recipient_aliases=agent_aliases,
        )
    return {"ok": True, **reply, "handling": handling}


def _tracking(args: argparse.Namespace, root: Path, installation_path: Path | None) -> dict[str, Any]:
    """Show handoff facts, or explicitly link the sender's task to a dispatch."""
    installation_file = installation_path or resolve_installation_path(
        getattr(args, "installation_file", None))
    lookup = _registry_authoritative_or_none(installation_file)
    if args.mail_command == "status":
        return {"ok": True, **handoff_status(root, args.message_id, lookup, installation_file)}
    if lookup is None:
        raise CliError("Mail Task 需要当前安装的 Home 登记。", error_code="mail_tracking_home_required")
    home = lookup(args.agent_id)
    if args.mail_command == "track":
        return {"ok": True, **track_sent_mail(
            root, args.project_id, args.message_id, home, args.task, lookup, installation_file, assign=args.assign,
        )}
    if args.links:
        from paos_task_links import view
        return view(installation_file, args.project_id, home["home_id"], args.task)
    return {"ok": True, **sent_task_status(
        root, args.project_id, home, args.task, lookup, installation_file,
    )}


def execute_mail(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path | None = None,
) -> dict[str, Any]:
    """按收件人找原件。项目工位由项目登记定位，Rooter 由安装描述定位。

    二者在查信和登记处理结果时使用不同的身份核对方式。认领是否新建
    TODO、何时结束任务、何时保留输入，都应共用同一套业务判断。
    """
    original_agent_id = str(getattr(args, "agent_id", "") or "").strip()
    agent_aliases = {original_agent_id}
    if original_agent_id:
        args.agent_id, agent_aliases = _canonical_identity_and_aliases(
            original_agent_id, installation_path)
    if args.mail_command in {"claim", "rooter-claim", "result", "rooter-result"}:
        installation_path = installation_path or resolve_installation_path(getattr(args, "installation_file", None))
        from paos_mail_claim import claim_mail, claim_rooter_mail, result_mail, result_rooter_mail

        guidance_data = effective_data_root(load_installation_descriptor(installation_path))
    if args.mail_command in {"rooter-claim", "rooter-result"}:
        home = _registered_rooter_home(
            installation_path or resolve_installation_path(
                getattr(args, "installation_file", None)))
        if args.mail_command == "rooter-claim":
            return {"ok": True, **claim_rooter_mail(
                home=home, message_id=str(args.message_id), guidance_data=guidance_data,
                task_id=str(getattr(args, "task", "") or ""),
                title=str(getattr(args, "title", "") or ""))}
        result = {"ok": True, **result_rooter_mail(
            home=home, message_id=str(args.message_id),
            result=text_arg(args.result, "mail result", required=True),
            task_id=str(getattr(args, "task", "") or ""),
            artifact_ref=str(getattr(args, "artifact_ref", "") or ""),
            closeout_data=guidance_data, close_task=args.close_task)}
        return _cleanup_mail_result(result, args, installation_path)
    if args.mail_command == "read" and args.agent_id == "rooter-001":
        from paos_mail_lookup import read_rooter_input
        install = installation_path or resolve_installation_path(getattr(args, "installation_file", None))
        home = _registered_rooter_home(install)
        try:
            return {"ok": True, **read_rooter_input(home, args.message_id, agent_aliases)}
        except (AttentionServiceProblem, MailProblem, NoticeProblem) as problem:
            raise CliError(str(problem), error_code=problem.code, details=problem.details) from problem
    project = registry.read(args.project_id)
    root_raw = str(
        getattr(args, "root", None)
        or project.get("root_path")
        or ""
    ).strip()
    if not root_raw:
        raise CliError(
            "未提供 --root，且 Project 没有 root_path；无法定位 Workstation Mail。",
            error_code="mail_project_root_missing",
        )
    root = Path(posix_windows_drive_locator(root_raw)).expanduser()
    try:
        if args.mail_command == "claim":
            return {
                "ok": True,
                **claim_mail(
                    root=root, project=project, agent_id=str(args.agent_id),
                    message_id=str(args.message_id),
                    guidance_data=guidance_data,
                    task_id=str(getattr(args, "task", "") or ""),
                    title=str(getattr(args, "title", "") or ""),
                    recipient_aliases=agent_aliases,
                ),
            }
        if args.mail_command == "result":
            result = {
                "ok": True,
                **result_mail(
                    root=root, project=project, agent_id=str(args.agent_id),
                    message_id=str(args.message_id),
                    result=text_arg(args.result, "mail result", required=True),
                    task_id=str(getattr(args, "task", "") or ""),
                    artifact_ref=str(getattr(args, "artifact_ref", "") or ""),
                    closeout_data=guidance_data, close_task=args.close_task,
                    recipient_aliases=agent_aliases,
                ),
            }
            return _cleanup_mail_result(result, args, installation_path)
        if args.mail_command == "send":
            if str(args.sender_kind or "human") == "agent" and args.sender_id:
                args.sender_id = _canonical_identity_and_aliases(
                    str(args.sender_id), installation_path)[0]
            args.to = [
                value if str(value).lower() == "human"
                else _canonical_identity_and_aliases(str(value), installation_path)[0]
                for value in (args.to or [])
            ]
            return send_letter(args, root, project, installation_path, remind=False)

        if args.mail_command == "reply":
            return _reply(args, root, project, installation_path, agent_aliases)

        if args.mail_command == "list":
            return {
                "ok": True,
                **attention_list_project_mail_inputs(
                    root=root,
                    project=project,
                    agent_id=args.agent_id,
                    state=args.state,
                    limit=args.limit,
                ),
            }

        if args.mail_command == "read":
            result = attention_read_project_mail_input(
                root=root,
                project=project,
                agent_id=args.agent_id,
                message_id=args.message_id,
                recipient_aliases=agent_aliases,
            )
            return {
                "ok": True,
                **(result.get("mail") or {}),
                "notice": result.get("notice"),
                "home": result.get("home"),
            }

        if args.mail_command == "handle":
            find_by_id(project.get("sessions", []), args.agent_id, "Agent")
            reason = text_arg(args.reason, "handling reason")
            resolution = str(args.state or "handled")
            if reason:
                resolution = f"{resolution}: {reason}"
            return {
                "ok": True,
                **attention_handle_mail_input(
                    root=root,
                    project=project,
                    agent_id=args.agent_id,
                    message_id=args.message_id,
                    resolution=resolution,
                    action_ref="",
                    recipient_aliases=agent_aliases,
                ),
            }

        if args.mail_command in {"status", "track", "task-status"}:
            return _tracking(args, root, installation_path)
    except (MailProblem, AttentionServiceProblem, TodoProblem, NoticeProblem) as problem:
        raise CliError(
            str(problem),
            error_code=getattr(problem, "code", "mail_error"),
            details=getattr(problem, "details", {}),
        ) from None
    raise CliError(
        f"Unsupported mail command: {args.mail_command}",
        error_code="unsupported_command",
    )
