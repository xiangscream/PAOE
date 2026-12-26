"""项目工位和 Rooter 共用输入处理。身份和权限在调用实际写入前核对。"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from paos_agent_numbers import NumbersProblem, load_numbers, resolve_numbers_path
from paos_attention_service import (
    AttentionServiceProblem,
    archive_input as attention_archive_input,
    archive_rooter_input as attention_archive_rooter_input,
    handle_input as attention_handle_input,
    mark_input_read as attention_mark_input_read,
    organize_input as attention_organize_input,
    read_history_input as attention_read_history_input,
    read_home_state as attention_read_home_state,
    read_source_status as attention_read_source_status,
    register_direct_input as attention_register_direct_input,
    resolve_project_home as attention_resolve_project_home,
    takeover_input as attention_takeover_input,
    TODO_LIST_FIELDS as attention_todo_list_fields,
    update_home_todo_fields as attention_update_home_todo_fields,
    write_home_todo as attention_write_home_todo,
)
from paos_cli_mail import send_letter
from paos_cli_entry import _resume_owner
from paos_cli_identity import _canonical_identity_and_aliases, _registered_rooter_home
from paos_cli_io import CliError, text_arg, todo_text_arg
from paos_cli_wake import _mail_receipt, _notify_mail, _wake_registered
from paos_installation import effective_data_root, load_installation_descriptor
from paos_mail import MailProblem
from paos_notice import NoticeProblem
from paos_registry import ProjectRegistry
from paos_workstation import posix_windows_drive_locator


def _parse_todo_update_sets(sets: list[str]) -> dict[str, Any]:
    """Parse repeatable `--set FIELD=VALUE` into a Current-field update dict.

    List fields (result_refs/context_refs) collect each value in order. A pair
    without `=` or an empty field name is an explicit usage error, not a guess.
    """
    updates: dict[str, Any] = {}
    for raw in sets or []:
        text = str(raw)
        if "=" not in text:
            raise CliError(
                f"--set 需要 FIELD=VALUE 形态：{text!r}",
                error_code="attention_todo_update_bad_pair",
            )
        name, value = text.split("=", 1)
        name = name.strip()
        if not name:
            raise CliError(
                f"--set 字段名不能为空：{text!r}",
                error_code="attention_todo_update_bad_pair",
            )
        if name in attention_todo_list_fields:
            updates.setdefault(name, []).append(value)
        else:
            updates[name] = value
    return updates


def _todo_write_receipt(write_result: dict[str, Any]) -> dict[str, Any]:
    """写回执精简（T-053 延续）：成功/错误仍如实，Home/路径/当前动作/任务计数
    可定位；完整 TODO 与任务正文仍由 show/orient 读，不把任务正文/历史当回执。
    服务层 write_home_todo 合同完整保留（全文仍真实写入）；不吞错误、不改
    写入事实、无新框架。"""
    todo = write_result.get("todo") or {}
    current = todo.get("current") or {}
    receipt = {
        "schema": write_result.get("schema"),
        "home": write_result.get("home"),
        "todo": {
            "schema": todo.get("schema"),
            "home_kind": todo.get("home_kind"),
            "home_id": todo.get("home_id"),
            "project_id": todo.get("project_id"),
            "current": {
                "stage": current.get("stage"),
                "doing": current.get("doing"),
                "next_action": current.get("next_action"),
            },
            "counts": todo.get("counts") or {},
        },
        "written_sha_tier": write_result.get("written_sha_tier"),
    }
    for field in ("projection", "guidance_hint", "closeout_hints"):
        if field in write_result:
            receipt[field] = write_result[field]
    return receipt


def _apply_attention_action(args: argparse.Namespace, action: str, home: dict[str, Any],
                            installation_path: Path, recipient_aliases: set[str] | None) -> dict[str, Any]:
    """两种工位共用的操作。调用方先核身份，本层只解释动作和参数。

    read 记录已读，handle 记录处置，takeover 才把接手动作写入 TODO。
    这三件事可以发生在不同时间。给人看一封信不能顺手替他完成任务。
    """
    if action == "show":
        view = attention_read_home_state(home)
        if getattr(args, "resume_owner", False):
            view.update(_resume_owner(installation_path, home))
        return view
    if action == "archive-input":
        inputs = dict(home_ref=home, history_root=str(args.history_root),
                      message_id=str(args.message_id or ""), notice_id=str(args.notice_id or ""))
        if home["home_kind"] == "rooter":
            return attention_archive_rooter_input(**inputs)
        return attention_archive_input(**inputs, recipient_aliases=recipient_aliases)
    if action == "read":
        return attention_mark_input_read(home_ref=home, notice_id=str(args.notice_id),
                                         recipient_aliases=recipient_aliases)
    if action == "handle":
        return attention_handle_input(
            home_ref=home, notice_id=str(args.notice_id),
            resolution=text_arg(args.resolution, "resolution"),
            action_ref=text_arg(args.action_ref, "action ref"),
        )
    if action == "notice-update":
        # 未给出这两个选项时保留原归档状态，不能按 False 处理。
        archived = True if args.archive else False if args.restore else None
        return attention_organize_input(
            home_ref=home, notice_id=str(args.notice_id),
            summary=(text_arg(args.summary, "notice summary", required=True)
                     if args.summary is not None else None),
            sort_order=args.sort_order, archived=archived,
            operation_id=str(args.operation_id or ""),
        )
    if action in {"takeover", "todo-update"}:
        change = dict(home_ref=home, updates=_parse_todo_update_sets(args.sets),
                      expected_fingerprint=getattr(args, "expected_fingerprint", None))
        if action == "takeover":
            return attention_takeover_input(**change, notice_id=str(args.notice_id),
                                            recipient_aliases=recipient_aliases)
        return attention_update_home_todo_fields(**change)
    if action == "todo-write":
        # 整表恢复仍走唯一写入口。收尾提醒随成功写入返回，不能由 CLI 猜测。
        saved = attention_write_home_todo(
            home_ref=home, text=todo_text_arg(args.body, "TODO markdown", required=True),
            expected_fingerprint=getattr(args, "expected_fingerprint", None),
            installation_file=installation_path,
            closeout_data=effective_data_root(load_installation_descriptor(installation_path)),
        )
        return _todo_write_receipt(saved)
    if action == "source-register":
        saved = attention_register_direct_input(
            home_ref=home, source_ref=str(args.source_ref),
            summary=text_arg(args.summary, "source summary", required=True),
            request_activation=bool(args.activate),
            activation_request_id=str(args.activation_request_id or ""),
        )
        return _wake_registered(installation_path, saved) if args.activate else saved
    if action == "source-status":
        return attention_read_source_status(
            home_ref=home, source_kind=str(args.source_kind),
            source_ref=str(args.source_ref), installation_file=str(installation_path),
        )
    raise CliError(f"Unsupported attention command: {args.attention_command}",
                   error_code="unsupported_command")


def execute_attention(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path,
) -> dict[str, Any]:
    """先确定去哪里读写，再执行动作。此入口可以登记提醒请求，不直接提交原生会话。

    历史件按归档时的身份读取。日常工位按现在的登记定位。Rooter 没有所属项目，
    不能让命令从最近打开的项目猜它的路径。
    """
    command = args.attention_command
    recipient_aliases = None
    if command != "history-read":
        if getattr(args, "agent_id", None):
            args.agent_id, recipient_aliases = _canonical_identity_and_aliases(
                str(args.agent_id), installation_path)
    try:
        if args.attention_command == "rooter-history-read":
            try:
                history = attention_read_history_input(
                    history_root=str(args.history_root),
                    agent_id=str(getattr(args, "home_id", "rooter-001") or "rooter-001"),
                    message_id=str(args.message_id or ""),
                    notice_id=str(args.notice_id or ""),
                )
            except (MailProblem, NoticeProblem) as problem:
                raise AttentionServiceProblem(
                    str(getattr(problem, "code", "attention_history_read_failed")),
                    str(problem),
                    dict(getattr(problem, "details", {}) or {}),
                ) from problem
            return {"ok": True, **history}

        if args.attention_command == "history-read":
            identity = str(args.agent_id)
            request = {"history_root": str(args.history_root),
                       "message_id": str(args.message_id or ""),
                       "notice_id": str(args.notice_id or "")}
            try:
                history = attention_read_history_input(agent_id=identity, **request)
            except (AttentionServiceProblem, MailProblem, NoticeProblem) as problem:
                if problem.code not in {"attention_history_home_missing", "mail_message_missing", "notice_missing"}:
                    raise
                try:
                    numbers = load_numbers(resolve_numbers_path(None, installation_path))
                except NumbersProblem as numbers_problem:
                    if numbers_problem.code == "agent_numbers_not_configured":
                        raise problem from numbers_problem
                    raise
                label = numbers.get(identity, identity)
                aliases = [home for home, number in numbers.items() if number == label]
                if len(aliases) > 1:
                    raise CliError(f"员工号 {label} 对应多个历史工位。",
                                   error_code="staff_number_ambiguous",
                                   details={"staff_number": label, "matches": aliases})
                alternate = label if identity != label else next(
                    (home for home in aliases if home != identity), None)
                if not alternate:
                    raise
                history = attention_read_history_input(agent_id=alternate, **request)
            return {"ok": True, **history}

        if command.startswith("rooter-"):
            home = _registered_rooter_home(
                installation_path,
                home_id=str(getattr(args, "home_id", None) or "rooter-001"),
            )
            return {"ok": True, **_apply_attention_action(
                args, command.removeprefix("rooter-"), home, installation_path, None)}

        project = registry.read(args.project_id)
        root_raw = str(
            getattr(args, "root", None)
            or project.get("root_path")
            or ""
        ).strip()
        if not root_raw:
            raise CliError(
                "未提供 --root，且 Project 没有 root_path；无法定位 V1.3 Home。",
                error_code="attention_project_root_missing",
            )
        root = Path(posix_windows_drive_locator(root_raw)).expanduser()

        if args.attention_command == "send":
            sent = send_letter(args, root, project, installation_path, args.activate)
            return _mail_receipt(sent, root, project, installation_path, args.activate)

        if args.attention_command == "notify":
            return {
                "ok": True,
                **_notify_mail(
                    installation_path=installation_path,
                    root=root,
                    project=project,
                    message_id=str(args.message_id),
                    agents=list(args.agents or []),
                    activation_request_id=str(args.activation_request_id or ""),
                ),
            }

        # Mail and CAT need the address only. Task operations read the task themselves.
        home = attention_resolve_project_home(
            project=project, agent_id=args.agent_id, root_override=str(root),
        )
        return {"ok": True, **_apply_attention_action(
            args, command, home, installation_path, recipient_aliases)}
    except AttentionServiceProblem as problem:
        raise CliError(str(problem), error_code=problem.code, details=problem.details) from None
