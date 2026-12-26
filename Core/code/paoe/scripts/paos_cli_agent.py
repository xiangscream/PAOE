"""对外发信、通知和原件指路。持久投递成功后单独报告分工与唤醒结果。"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from paos_agent_activation import AgentActivationProblem
from paos_attention_service import (
    AttentionServiceProblem,
    request_cat_activation as attention_request_cat_activation,
    send_cat_source as attention_send_cat_source,
)
from paos_cat_activation import CatActivationProblem
from paos_cli_identity import (
    _cross_project_target_lookup,
    _registry_authoritative_or_none,
    _resolve_agent_identity,
)
from paos_cli_io import CliError, text_arg
from paos_cli_mail import send_letter
from paos_cli_wake import _mail_receipt, _notify_mail, _wake_registered
from paos_mail import MailProblem
from paos_mail_tracking import track_sent_mail
from paos_registry import ProjectRegistry
from paos_workstation import WorkstationProblem, posix_windows_drive_locator


def _short_receipt(send_result: dict[str, Any]) -> dict[str, Any]:
    """只汇总本次写入的同项目与跨项目通知。已入箱不能证明对方已读。"""
    projected = send_result.get("notices") or {}
    states = {item.get("state") for item in projected.get("items") or [] if isinstance(item, dict)}
    states.update(route.get("notice_state") for route in projected.get("external_routes") or []
                  if isinstance(route, dict))
    pending_notice = next((state for state in ("pending", "handled") if state in states), "not_observed")
    short_view = {
        "ok": send_result.get("ok"),
        "message_id": str(send_result["mail"].get("message_id") or ""),
        "home_deliveries": send_result["home_deliveries"],
        "pending_notice": pending_notice,
        "reminders": send_result["reminders"],
        "runtime_wake_performed": send_result["runtime_wake_performed"],
        "next_action": (
            "deferred：原信已入箱，待原会话休眠复核，不重发。"
            "submitted：等本人签收；uncertain：按 request_id 核对；"
            "not_submitted：读原因，原 Mail 保留；binding_lost：核实原绑定后再决定新交接。"
        ),
    }
    if "assignment" in send_result:
        short_view["assignment"] = send_result["assignment"]
    return short_view


def _send(args: argparse.Namespace, root: Path, project: dict[str, Any],
          installation_path: Path) -> dict[str, Any]:
    """先核分工权限，再投递正文。投递后的关联失败只能补关联。"""
    # The mailbox owns delivery. Only an explicit assignment edits a task.
    immediate = getattr(args, "remind_now", False)
    # Targeted messages normally need attention. Broadcast stays opt-in.
    send_remind = args.remind or immediate or (bool(args.to) and not args.silent)
    mail_sender_id = str(args.sender_id or "")
    lead_task = getattr(args, "task", None)
    if lead_task:
        if args.sender_kind != "agent" or not mail_sender_id:
            raise ValueError("分工须由负责人的 Agent 工位发出")
        lookup = _registry_authoritative_or_none(installation_path)
        if lookup is None:
            raise ValueError("分工需要登记工位")
        lead_home = lookup(mail_sender_id)
        if lead_home["project_id"] and lead_home["project_id"] != args.project_id:
            raise ValueError("发件工位不在本项目")
    send_result = send_letter(args, root, project, installation_path, send_remind)
    message_id_used = str((send_result.get("mail") or {}).get("message_id") or "")
    if lead_task:
        from paos_task_links import READ_ERRORS
        try:
            linked = track_sent_mail(root, args.project_id, message_id_used, lead_home, lead_task,
                                     lookup, installation_path, assign=True)
        except READ_ERRORS as error:
            # Mail is already in the inbox. A bad optional link cannot
            # suppress its reminder or justify sending the body again.
            receipt = _mail_receipt(send_result, root, project, installation_path,
                                    send_remind, immediate)
            return {**receipt, "ok": False, "error_code": "assignment_link_pending",
                    "error": f"信已发送，分工未关联。只补关联，不重发。{error}", "message_id": message_id_used,
                    "next_action": f"paos mail track {args.project_id} {mail_sender_id} {message_id_used} --task {lead_task} --assign"}
        send_result["assignment"] = {k: v for k, v in linked.items() if k != "dispatch"}
    send_result = _mail_receipt(send_result, root, project, installation_path, send_remind, immediate)
    if getattr(args, "full_result", False) or getattr(args, "json_output", False):
        return send_result
    return _short_receipt(send_result)


def execute_agent(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path | None = None,
) -> dict[str, Any]:
    """让接收人有可追溯的原信，并按请求决定是否提醒原会话。

    发信和提醒有各自的回执。要判断同事是否接手，沿原号查认领记录。
    遇到宿主忙或失去响应，不要换一个消息号再发一封相同的信。
    """
    if args.agent_command == "pointer":
        from paos_agent_activation import send_pointer
        return {"ok": True, **send_pointer(installation_path, args.to, args.source_id, args.seq,
                                           location=args.location, immediate=args.remind_now)}
    if args.agent_command == "resolve":
        return _resolve_agent_identity(
            str(args.identity), installation_path=installation_path)
    project = registry.read(args.project_id)
    root_raw = str(getattr(args, "root", None) or project.get("root_path") or "").strip()
    if not root_raw:
        raise CliError(
            "未提供 --root，且 Project 没有 root_path；无法定位 Agent activation state。",
            error_code="agent_activation_project_root_missing",
        )
    root = Path(posix_windows_drive_locator(root_raw)).expanduser()

    try:
        if args.agent_command == "send":
            return _send(args, root, project, installation_path)

        if args.agent_command == "chat":
            target = str(args.to)
            members = {item["id"] for item in project.get("sessions", [])}
            cross_lookup = None if target in members else _cross_project_target_lookup(
                registry, target)
            return {
                "ok": True,
                **_wake_registered(installation_path, attention_send_cat_source(
                    root=root,
                    project=project,
                    cat_base=str(args.cat_base or ""),
                    room_id=str(args.room),
                    target_agent_id=target,
                    content=text_arg(args.body, "CAT message body", required=True),
                    sender_agent_id=str(args.from_agent or ""),
                    message_id=str(args.message_id or ""),
                    reply_to=str(args.reply_to or ""),
                    request_activation=True,
                    target_project_lookup=cross_lookup,
                    installation_file=str(installation_path or "")),
                ),
            }

        if args.agent_command == "notify":
            if args.mail_message_id:
                return {
                    "ok": True,
                    **_notify_mail(
                        installation_path=installation_path,
                        root=root,
                        project=project,
                        message_id=str(args.mail_message_id),
                        agents=list(args.agents or []),
                        activation_request_id=str(
                            getattr(args, "activation_request_id", None) or ""
                        ),
                    ),
                }

            if args.cat_exchange_ref:
                room_id, sep, exchange_id = str(args.cat_exchange_ref).partition(":")
                if not sep or not room_id or not exchange_id:
                    raise CliError(
                        "--cat-exchange 必须使用 <room-id>:<exchange-id>。",
                        error_code="cat_exchange_ref_invalid",
                    )
                selected = list(args.agents or [])
                if len(selected) > 1:
                    raise CliError(
                        "CAT Exchange 只能映射一个 target Agent；--agent 最多指定一次。",
                        error_code="cat_agent_selector_invalid",
                    )
                expected = selected[0] if selected else ""
                return {
                    "ok": True,
                    **_wake_registered(installation_path, attention_request_cat_activation(
                        root=root,
                        project=project,
                        cat_base=str(args.cat_base or ""),
                        room_id=room_id,
                        exchange_id=exchange_id,
                        expected_agent_id=expected,
                        activation_request_id=str(
                            getattr(args, "activation_request_id", None) or ""
                        ),
                    )),
                }
    except (
        AgentActivationProblem,
        CatActivationProblem,
        AttentionServiceProblem,
        MailProblem,
        WorkstationProblem,
    ) as problem:
        raise CliError(
            str(problem),
            error_code=getattr(problem, "code", "agent_activation_error"),
            details=getattr(problem, "details", {}),
        ) from None

    raise CliError(
        f"Unsupported agent command: {args.agent_command}",
        error_code="unsupported_command",
    )
