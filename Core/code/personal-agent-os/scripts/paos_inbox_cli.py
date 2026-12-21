"""工位的收件预览。inbox 只列前六封，mail list 可展开全部。

查看列表不登记已读，也不认领任务。读过但没有办完的信仍排在前面。
信件存储由 paos_inbox 管理，这里只决定用户在命令行上看到什么。
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from paos_attention_service import AttentionServiceProblem, list_project_mail_inputs
from paos_mail import MailProblem, list_mail
from paos_workstation import WorkstationProblem, posix_windows_drive_locator, read_fixed_workstation

INBOX_SCHEMA = "paos-inbox/v1"
PREVIEW_LIMIT = 6


def _mail_item_pending(item: dict[str, Any]) -> bool:
    """按处理状态归组。新版以 Notice 为准，旧信沿用 handled。

    映射缺失且没有处理证据的信也要让人看到。列在未处理组并不会补写 Notice。
    """
    state = item.get("input_state")
    if state in ("pending", "handled"):
        return state == "pending"
    return not bool(item.get("handled"))


def _preview_order(item: dict[str, Any]) -> tuple[bool, str]:
    """按此键降序排列，先未办，再按创建时间从新到旧。同一时间保留原顺序。"""
    return _mail_item_pending(item), str(item.get("created_at") or "")


def _preview(root: Path, project: dict[str, Any], agent_id: str, expand_with: str) -> dict[str, Any]:
    """从工位原件生成预览，保留完整列表的总数和未办数。

    TODO v4 的未办总数包含缺少通知映射的信。旧库直接提供 unhandled_count。
    先排全部信再截取，才能算出还有几封未办信没有显示。读取失败交给
    execute_inbox 区分信箱缺失和原件不可读。
    """
    workstation = read_fixed_workstation(root, agent_id, tolerate_todo_errors=True)
    if (workstation.get("todo") or {}).get("schema") == "paos-todo/v4":
        listed = list_project_mail_inputs(root=root, project=project, agent_id=agent_id)
        count = listed.get("unresolved_count")
        pending_count = int(count if count is not None else listed.get("pending_count") or 0)
        path = str(root / "Workstations" / agent_id / "mailbox")
    else:
        listed = list_mail(root, agent_id)
        pending_count = int(listed.get("unhandled_count") or 0)
        path = str(listed.get("mailbox_path") or "")

    ranked = sorted(listed.get("items") or [], key=_preview_order, reverse=True)
    shown = ranked[:PREVIEW_LIMIT]
    pending_shown = sum(_mail_item_pending(item) for item in shown)
    total = listed.get("count", 0)
    return {
        "state": "ready",
        "path": path,
        "count": total,
        "unhandled_count": pending_count,
        "items": shown,
        "items_shown": len(shown),
        "unhandled_hidden": max(0, pending_count - pending_shown),
        "omitted": max(0, int(total) - PREVIEW_LIMIT),
        "ordering": "pending first, then by created_at descending",
        "expand_with": expand_with,
    }


def execute_inbox(args: argparse.Namespace, project: dict[str, Any]) -> dict[str, Any] | str:
    """为已验证的项目成员列信，返回 JSON 回执或终端文本。

    邮箱里能找到信只证明投递。是否在线、是否接手和是否完成要分别核实。
    目录缺失或无法读取时保留原因，调用方应先看 state 再使用数量。
    """
    root_raw = str(args.root or project.get("root_path") or "").strip()
    expand_with = f"paos mail list {args.project_id} {args.agent_id}"
    durable_mail: dict[str, Any] = {"state": "unavailable", "path": "", "count": 0, "items": []}
    if root_raw:
        root = Path(posix_windows_drive_locator(root_raw)).expanduser()
        try:
            durable_mail = _preview(root, project, args.agent_id, expand_with)
        except (MailProblem, AttentionServiceProblem, WorkstationProblem) as problem:
            durable_mail.update({
                "state": "missing" if problem.code == "mailbox_missing" else "unreadable",
                "error_code": problem.code,
                "detail": str(problem),
                "path": (problem.details or {}).get("path", ""),
            })
    else:
        durable_mail["detail"] = "Project 未登记 root_path，且未提供 --root。"

    if not args.json_output:
        return _render_inbox(args.project_id, args.agent_id, durable_mail)
    return {
        "ok": durable_mail["state"] == "ready",
        "schema": INBOX_SCHEMA,
        "project_id": args.project_id,
        "agent_id": args.agent_id,
        "project_revision": project.get("revision"),
        "durable_mail": durable_mail,
        "runtime_reachability": {"state": "unknown", "checked": False},
        "message_consumption": {
            "state": "not_observed", "source": "inbox read does not inspect CAT Exchanges or native Runtime turns",
        },
        "business_result_delivery": {"state": "not_inferred"},
        "business_acceptance": {"state": "not_inferred"},
        "expand": {"mail_list": expand_with, "project": f"paos project show {args.project_id}"},
    }


def _render_inbox(project_id: str, agent_id: str, mail: dict[str, Any]) -> str:
    """把预览排成终端文本。只显示标题和原号，不打开正文或改变处理状态。"""
    expand = mail.get("expand_with", "paos mail list …")
    lines = [
        f"PAOS inbox — {agent_id} @ {project_id}",
        f"Durable Workstation Mail: {mail['state']} ({mail['count']})；"
        f"未处理 {mail.get('unhandled_count', 0)}；其余用 {expand} 查看",
        "Runtime reachability: unknown (not probed)",
        "Message consumption/reply: not observed by this read",
        "Business result delivery/acceptance: not inferred from Mail presence",
    ]
    for item in mail["items"]:
        marker = " [未处理]" if _mail_item_pending(item) else ""
        lines.append(f"  Mail{marker} · {item.get('message_id')}: {item.get('subject') or ''}")
    if mail.get("omitted"):
        lines.append(f"  …其余 {mail['omitted']} 封用 {expand} 查看（未处理隐藏 {mail['unhandled_hidden']} 封）")
    return "\n".join(lines)
