"""从一次交接看责任怎样进入 TODO，又怎样把结果交回发件人。

项目工位和安装级 Rooter 各自核对收件身份。通过后，共用认领和办结规则。
邮件只解释工作从哪来。清掉它，不能抹掉已接的责任，也不能把一整项工作
误判成已完成。是否可清理输入由 CLI 在收到结果后另行判断。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, NamedTuple

import paos_inbox as inbox
from paos_attention_service import (
    AttentionServiceProblem,
    handle_mail_input as attention_handle_mail_input,
    mark_input_read,
    read_project_mail_input as attention_read_project_mail_input,
    read_source_status,
)
from paos_notice import (
    claim_notice, handle_notice, input_identity, normalize_notice_resolution,
    notice_id_for, read_notice,
)
from paos_todo import parse_todo, write_todo


def _task_id_for(message_id: str) -> str:
    digest = hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:12]
    return f"T-MAIL-{digest}"


def _source_ref(message_id: str) -> str:
    return f"mail:{message_id}"


def _load_todo(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    return parse_todo(raw.decode("utf-8-sig")), hashlib.sha256(raw).hexdigest()


def has_prior_claim(home: dict, task: dict, source_ref: str = "") -> bool:
    """查同项其他原信的接手或已办记录，避免补充材料再次触发开工提示。"""
    for ref in task.get("source_refs", []):
        if ref == source_ref or not re.fullmatch(r"mail:[A-Za-z0-9._-]+", ref):
            continue
        try:
            previous = read_source_status(home_ref=home, source_kind="mail", source_ref=ref[5:])
        except AttentionServiceProblem as problem:
            if problem.code != "notice_missing":
                raise
            continue
        if (previous.get("notice", {}).get("claim_task_ref") == task["id"]
                or previous.get("deletion", {}).get("was_handled")):
            return True
    return False


def _claim_guidance(data, home, task_id, *, changed):
    if not changed:
        return {}
    from paos_guidance import start_guidance
    from paos_mint import ledger

    with ledger(data) as db:
        return start_guidance(db, home["home_id"], [task_id])


class _TaskLink(NamedTuple):
    """首次认领的三个判断彼此独立。补来源会改动旧任务，却不会新建任务。"""
    task_id: str
    changed: bool
    created: bool
    first_mail: bool


def _ensure_task(*, home: dict[str, Any], doc: dict[str, Any], todo_path: Path, fingerprint: str,
                 task_id: str, title: str, source_ref: str) -> _TaskLink:
    tasks = [dict(task) for task in doc.get("tasks") or []]
    selected: dict[str, Any] | None = None
    created = False
    if task_id:
        selected = next((task for task in tasks if task["id"] == task_id), None)
        if selected is None:
            raise ValueError(f"Tasks missing {task_id}")
    else:
        selected = next(
            (task for task in tasks if source_ref in (task.get("source_refs") or [])),
            None,
        )
        if selected is None:
            task_id = _task_id_for(message_id=source_ref)
            selected = {
                "id": task_id, "title": title or "claim source",
                "state": "doing", "waiting": "", "result": "",
                "artifact_ref": "", "source_refs": [], "acceptance_refs": [],
                "notify_after": [],
            }
            tasks.append(selected)
            created = True
    first_mail = not has_prior_claim(home, selected, source_ref)
    changed = source_ref not in (selected.get("source_refs") or [])
    from paos_todo import arm_checkpoints
    changed = arm_checkpoints(selected, 'claim') or changed
    if changed:
        if source_ref not in selected.get('source_refs', []):
            selected["source_refs"] = [*(selected.get("source_refs") or []), source_ref]
        doc["tasks"] = tasks
        write_todo(todo_path, doc, expected_fingerprint=fingerprint)
    return _TaskLink(str(selected["id"]), changed, created, first_mail)


def _rooter_notice(home: dict[str, Any], message_id: str) -> dict[str, Any]:
    identity = input_identity(
        home_kind="rooter", home_id=str(home["home_id"]), project_id="",
        source_kind="mail", source_ref=message_id)
    return read_notice(Path(home["home_path"]), notice_id_for(identity))


def claim_rooter_mail(*, home: dict[str, Any], message_id: str,
                      guidance_data: Path, task_id: str = "", title: str = "") -> dict[str, Any]:
    """从安装级收件库确认原信，再把来源接入 Rooter 本人的任务并登记认领。"""
    home_path = Path(home["home_path"])
    mail_path = home_path / "mailbox" / f"{message_id}.md"
    if not inbox.exists(mail_path):
        raise ValueError(f"Rooter Mail 不存在：{mail_path}")
    notice = _rooter_notice(home, message_id)
    return _claim_input(
        home=home, notice=notice, message_id=message_id, guidance_data=guidance_data,
        task_id=task_id, title=title or f"claim: {message_id}")


def claim_mail(*, root: Path, project: dict[str, Any], agent_id: str,
               message_id: str, guidance_data: Path, task_id: str = "", title: str = "",
               recipient_aliases: set[str] | None = None) -> dict[str, Any]:
    """核对项目收件人，返回原信和接手任务。重复认领沿用原任务号。"""
    read = attention_read_project_mail_input(
        root=root, project=project, agent_id=agent_id, message_id=message_id,
        recipient_aliases=recipient_aliases)
    subject = (read["mail"].get("metadata") or {}).get("subject") or message_id
    receipt = _claim_input(
        home=read["home"], notice=read["notice"], message_id=message_id,
        guidance_data=guidance_data, task_id=task_id, title=title or f"claim: {subject}",
        recipient_aliases=recipient_aliases)
    return {**receipt, "mail": read["mail"]}


def _claim_input(*, home: dict[str, Any], notice: dict[str, Any], message_id: str,
                 guidance_data: Path, task_id: str, title: str,
                 recipient_aliases: set[str] | None = None) -> dict[str, Any]:
    """同一封信只指向一项责任。首次认领落到 TODO，重试只确认原来那一项。

    先写 TODO 再写认领回执。若两步之间被打断，_ensure_task 可沿原信来源
    找回任务。重试已经认领的信时，不再改打算、设检查点或重复给开工提示。
    """
    if notice.get("state") == "handled":
        raise ValueError("Mail 已完结，不能再次接手")
    home_path = Path(home["home_path"])
    todo_path = home_path / "TODO.md"
    source = _source_ref(message_id)
    if notice.get("claimed"):
        existing_task = str(notice.get("claim_task_ref") or "")
        if task_id and task_id != existing_task:
            raise ValueError(f"Mail 已接手到 {existing_task}，不能改挂 {task_id}")
        link = _TaskLink(existing_task, changed=False,
                         created=bool(notice.get("claim_task_auto_created")), first_mail=False)
    else:
        doc, fingerprint = _load_todo(todo_path)
        link = _ensure_task(home=home, doc=doc, todo_path=todo_path,
                            fingerprint=fingerprint, task_id=task_id, title=title, source_ref=source)

    marked = mark_input_read(home_ref=home, notice_id=notice["notice_id"],
                             recipient_aliases=recipient_aliases)
    claimed = claim_notice(
        home_path=home_path, notice_id=notice["notice_id"],
        claimant_home_kind=home["home_kind"], claimant_home_id=home["home_id"],
        claimant_project_id=home["project_id"], task_ref=link.task_id,
        action_ref=source, task_auto_created=link.created,
        claimant_aliases=recipient_aliases or set())
    receipt = {
        "schema": "paos-mail-claim/v1", "message_id": message_id,
        "home": home, "notice": claimed, "read": marked.get("notice", {}),
        "task_id": link.task_id, "task_changed": link.changed, "quiet": True,
    }
    if notice.get("claimed"):
        return {**receipt, "claim_changed": False}

    # 回执只展示实际写进任务的安排。开工提示按任务给一次，多封补料不重复。
    from paos_todo import checkpoint_schedule
    doc, _ = _load_todo(todo_path)
    task = next(t for t in doc["tasks"] if t["id"] == link.task_id)
    return {
        **receipt, "task_auto_created": link.created,
        "claim_changed": claimed.get("claim_changed"),
        "checkpoint_schedule": checkpoint_schedule(task, "claim"),
        **_claim_guidance(guidance_data, home, link.task_id,
                          changed=link.first_mail and claimed.get("claim_changed")),
    }


def result_mail(*, root: Path, project: dict[str, Any], agent_id: str,
                message_id: str, result: str, task_id: str = "",
                artifact_ref: str = "", closeout_data: Path | None = None, close_task: bool = False,
                recipient_aliases: set[str] | None = None) -> dict[str, Any]:
    """办理本信并返回 Notice。显式结项时先写 TODO，若随后中断，用原号和相同结果补回执。"""
    resolution = normalize_notice_resolution(result)
    read = attention_read_project_mail_input(
        root=root, project=project, agent_id=agent_id, message_id=message_id,
        recipient_aliases=recipient_aliases)
    receipt = _record_result(
        home=read["home"], notice=read["notice"], message_id=message_id, result=result,
        task_id=task_id, resolution=resolution, artifact_ref=artifact_ref, closeout_data=closeout_data, close_task=close_task)
    if receipt.get("replayed"):
        return receipt
    # 项目回执必须再核对原收件人与别名。Rooter 则只使用已登记的独立工位。
    handled = attention_handle_mail_input(
        root=root, project=project, agent_id=agent_id, message_id=message_id,
        resolution=resolution, action_ref=receipt["task_id"], recipient_aliases=recipient_aliases)
    return {**receipt, "notice": handled.get("notice", {})}


def result_rooter_mail(*, home: dict[str, Any], message_id: str, result: str,
                       task_id: str = "", artifact_ref: str = "", closeout_data: Path | None = None,
                       close_task: bool = False) -> dict[str, Any]:
    """与项目办信顺序相同，但从登记的安装级工位直接写本信的处理回执。"""
    resolution = normalize_notice_resolution(result)
    notice = _rooter_notice(home, message_id)
    receipt = _record_result(
        home=home, notice=notice, message_id=message_id, result=result,
        task_id=task_id, resolution=resolution, artifact_ref=artifact_ref, closeout_data=closeout_data, close_task=close_task)
    if receipt.get("replayed"):
        return receipt
    handled = handle_notice(
        home_path=Path(home["home_path"]), notice_id=notice["notice_id"],
        resolution=resolution, action_ref=receipt["task_id"])
    return {**receipt, "notice": handled}


def _record_result(*, home: dict[str, Any], notice: dict[str, Any], message_id: str,
                   result: str, task_id: str, resolution: str, artifact_ref: str,
                   closeout_data: Path | None, close_task: bool = False) -> dict[str, Any]:
    """登记一封信的结果。仅在负责人显式要求时办结关联任务。

    即使该任务由首封信创建，之后仍可能接入其他工作。默认不改 TODO；
    Notice 保留本信的处理结果，显式结项只修改对应任务的结果和状态。
    同一信的重试沿原处理回执，已办后另行结项使用 task accept。
    """
    label = "Rooter Mail" if home["home_kind"] == "rooter" else "Mail"
    if not notice.get("claimed"):
        raise ValueError(f"{label} 尚未 claim，不能直接写 result")
    claimed_task = str(notice.get("claim_task_ref") or "")
    if task_id and task_id != claimed_task:
        raise ValueError(f"Result 只能写回接手 Task {claimed_task}")
    task_id = claimed_task
    if notice.get("state") == "handled":
        if (str(notice.get("resolution") or "") == resolution
                and str(notice.get("action_ref") or "") == task_id):
            doc, _ = _load_todo(Path(home["home_path"]) / "TODO.md")
            selected = next(
                (task for task in doc.get("tasks") or []
                 if task["id"] == task_id), {})
            return {
                "schema": "paos-mail-result/v1", "message_id": message_id,
                "home": home, "task_id": task_id,
                "task_state": selected.get("state", ""),
                "result": result, "notice": notice, "quiet": True,
                "replayed": True,
            }
        raise ValueError(f"{label} 已有不同处理结果，拒绝改写")
    home_path = Path(home["home_path"])
    todo_path = home_path / "TODO.md"
    doc, fingerprint = _load_todo(todo_path)
    selected = next(
        (task for task in doc.get("tasks") or [] if task["id"] == task_id), None)
    if selected is None:
        raise ValueError(f"接手 Task 不存在：{task_id}")
    changed = False
    hints = {}
    if close_task:
        if selected["state"] == "cancelled":
            raise ValueError("已取消的任务不能办结")
        if selected["state"] == "done":
            if selected["result"] != result or (artifact_ref and selected["artifact_ref"] != artifact_ref):
                raise ValueError("接手 Task 已有不同结果，拒绝改写")
        else:
            selected.update(state="done", result=result)
            if artifact_ref:
                selected["artifact_ref"] = artifact_ref
            changed = True
            hints = write_todo(todo_path, doc, expected_fingerprint=fingerprint,
                               closeout_data=closeout_data)
    return {
        **hints,
        "schema": "paos-mail-result/v1", "message_id": message_id,
        "home": home, "task_id": task_id, "task_state": selected.get("state"),
        "task_changed": changed, "result": result, "quiet": True,
    }
