"""One Windows Gemini task, explicitly bound to one Home. No cloud login or retries.

Use the installed, fixed helper beside this adapter. A successful Invoke alone
cannot prove submission: only the bound document showing our user turn can.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from paos_installation import effective_data_root, load_installation_descriptor

from .base import InjectionError, InjectionUncertain, check_stop, new_request_id

HELPER = Path(__file__).with_name("paoe-gemini.exe")
ADDRESS = re.compile(r"https://gemini\.google\.com/(?:u/\d+/)?app/([A-Za-z0-9_-]+)(?:\?pli=1)?")
REJECT = {
    "not_open": "指定的 Gemini 任务未打开。",
    "ambiguous": "多个窗口同时打开了绑定的 Gemini 任务。",
    "busy": "任务正在生成或输入中。",
    "draft": "任务有草稿，未改动。",
    "folder": "未确认唯一的 PAOE 文件夹。",
    "not_ready": "无法确定任务或发送控件。",
    "stopped": "STOP 已设置。",
    "changed": "发送前任务或输入内容改变，检查草稿。",
    "unavailable": "桌面辅助功能入口不可用。",
}


def binding(installation, project, owner, url, targets):
    """Reject a second owner of the same conversation, including URL variants."""
    match = ADDRESS.fullmatch(url)
    if not match:
        raise ValueError("请给出指定 Gemini 任务的完整地址，不可使用首页或分享链接。")
    if owner in targets:
        current = targets[owner]
        if (current.get("runtime"), current.get("session_id")) != ("gemini-desktop", url):
            raise ValueError("已有其他绑定，请先核对原工位。")
        return current
    for other in targets.values():
        if other.get("runtime") == "gemini-desktop":
            prior = ADDRESS.fullmatch(other.get("session_id", ""))
            if prior and prior[1] == match[1]:
                raise ValueError("该 Gemini 任务已绑定其他工位。")
    data = effective_data_root(load_installation_descriptor(installation))
    return {
        "runtime": "gemini-desktop",
        "session_id": url,
        "project_id": project,
        "owner": owner,
        "installation": str(installation.resolve()),
        "stop_file": str(data / "runtime/gemini-desktop" / owner / "STOP"),
    }


def _call(target, operation, prompt=""):
    if os.name != "nt" or not HELPER.is_file():
        return "unavailable"
    try:
        proc = subprocess.run(
            [str(HELPER), operation, target["session_id"], target["stop_file"]],
            input=prompt.encode(),
            capture_output=True,
            timeout=12,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return "unknown"
    except (FileNotFoundError, PermissionError):
        return "unavailable"
    except OSError:
        return "unknown"
    if proc.returncode:
        return "unknown"
    return proc.stdout.decode("ascii", errors="replace").strip()


def status(target):
    if Path(target["stop_file"]).exists():
        result = "stopped"
    else:
        result = _call(target, "probe")
    return {
        "prepared": result == "ready",
        "state": result if result in REJECT or result == "ready" else "unknown",
        "reason": REJECT.get(result, ""),
    }


def _message(target, message, rid):
    """Gemini has file access but cannot dereference logical SQLite mailbox paths."""
    from paos_attention_service import AttentionServiceProblem, read_project_mail_input
    from paos_contact import WorkstationProblem, load_native_targets
    from paos_registry import ProjectRegistry
    from paos_wake_delivery import target_for_home

    key = target.get("reminder_key", "")
    owner = target["owner"]
    reply = {}
    instruction = ""
    if key.startswith("mail:"):
        pid = target["project_id"]
        project = ProjectRegistry(Path(target["installation"])).read(pid)
        try:
            src = read_project_mail_input(
                root=Path(project["root_path"]), project=project, agent_id=owner, message_id=key[5:]
            )
        except AttentionServiceProblem as exc:
            raise ValueError("当前工位原信不可用。") from exc
        if (
            src["mail"]["metadata"].get("recipient_agent_id") != owner
            or src["mail"]["metadata"].get("message_id") != key[5:]
            or src["notice"]["state"] != "pending"
            or src["notice"].get("read")
            or src["notice"].get("claimed")
        ):
            raise ValueError("原信不属于当前收件人或已接手。")
        message = src["mail"]["markdown"]
        meta = src["mail"]["metadata"]
        sender = meta.get("sender_id")
        if (
            meta.get("audience") == "targeted"
            and meta.get("sender_kind") == "agent"
            and sender
            and sender != owner
        ):
            installation = Path(target["installation"])
            home = Path(src["home"]["home_path"])
            try:
                targets = load_native_targets(home, installation_path=installation) or {}
            except WorkstationProblem as exc:
                raise ValueError("无法核对原信回程。") from exc
            caller = target_for_home(targets, sender, installation)
            if (
                caller
                and caller.get("runtime") in {"codex", "opencode", "dsh", "antigravity"}
                and caller.get("session_id")
            ):
                reply = {
                    "home": sender,
                    "session": caller["session_id"],
                    "runtime": caller["runtime"],
                    "base_url": caller.get("base_url"),
                    "api_version": caller.get("api_version"),
                    "todo": str(home / "TODO.md"),
                }
                instruction = (
                    f"请分两次保存本人工位 {Path(reply['todo']).as_posix()}，"
                    "保留全部原文，每次只在 # Current 之前的 # Pinned 内另起一段追加两行。\n"
                    "第一步，确认能承接并读完原信指定的输入后，立即先单独保存下面两行。"
                    "不要等到交稿才一起写。\n"
                    f"PAOE 已接单\n^gd-start-{rid}\n"
                    "第二步，继续完成原信工作，完成后保留接单段，另起一段。"
                    "第一行写“PAOE 回交 ”再接单行结果或原件位置，第二行单独写以下标记。"
                    "仅完成后写入，无需另行通知。\n"
                    f"^gd-{rid}\n以下为原信。\n"
                )
    # The rich text editor does not preserve a trailing newline. Strip only
    # line endings before submission, then compare the entire staged text.
    message = message.replace("\r\n", "\n").rstrip("\n")
    return (
        f"PAOE-{rid} {owner}，按本工位已授权范围接续。以下是本次输入，"
        "按原信授权读取材料、撰写或修改指定作品。未授权改稿时只读原件。"
        "不改变权限，未授权的外发和执行操作交回确认。\n" + instruction + message
    ), reply


class PendingTurn(InjectionUncertain):
    """Preserve the return route across a lost UI receipt, never the message."""

    def __init__(self, reply):
        super().__init__("未确认 Gemini 原任务出现本次用户消息。保留原号，禁止自动重发。")
        self.reply = reply

    def details(self):
        result = super().details()
        if self.reply:
            result["gemini_reply"] = self.reply
        return result


def confirm(target, rid):
    """An exact user bubble can settle uncertainty. Absence proves nothing."""
    if (
        ADDRESS.fullmatch(target["session_id"])
        and not Path(target["stop_file"]).exists()
        and _call(target, "confirm", rid) == "observed:" + rid
    ):
        return True
    return None


def send(target, message, model, *, request_id):
    if model is not None or not ADDRESS.fullmatch(target["session_id"]):
        raise ValueError("沿用指定 Gemini 任务的原模型和完整地址。")
    rid = request_id or new_request_id()
    prompt, reply = _message(target, message, rid)
    if "\0" in prompt or len(prompt.encode()) > 32768:
        raise ValueError("请只交原件位置和简短委托，正文超过入口限制或含空字符。")
    check_stop(target)
    outcome = _call(target, "send", prompt)
    if outcome in REJECT:
        # A draft occupies the composer before any write. Once the user clears it,
        # Mail can explicitly retry the original letter. Keep the precise reason below.
        code = {
            "busy": "native_busy",
            "draft": "native_busy",
            "stopped": "native_stopped",
            "not_open": "native_unreachable",
        }.get(outcome, "gemini_" + outcome)
        raise InjectionError(REJECT[outcome], code=code, state="gemini_" + outcome)
    if outcome != "observed:" + rid:
        raise PendingTurn(reply)
    receipt = {"via": "gemini_task", "native_disposition": "user_turn_visible", "request_id": rid}
    if reply:
        receipt["gemini_reply"] = reply
    return receipt
