"""Delete short-lived recipient inputs after preserving their durable value.

The per-recipient tombstone is written before removal. It carries identity and
disposition, not message content; same-ID delivery must consult it even when a
previous deletion stopped halfway through.
"""
import paos_inbox as inbox
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence


SCHEMA = "paoe-input-deleted/v1"


def _check_notice_home(home, notice, installation_file=None):
    from paos_attention_service import _source_home_aliases
    ident = notice['home_id']
    if ((notice['home_kind'], notice.get('project_id', '')) != (home['home_kind'], home.get('project_id', ''))
            or ident not in {home['home_id'], *(_source_home_aliases(home, installation_file)
                                               if ident != home['home_id'] else ())}):
        raise ValueError('待清理 Notice 与登记工位身份不一致')


def _mail_source(home, message_id, installation_file=None):
    """Reuse the registered source reader; never rewrite old recipient or consumption facts."""
    from paos_attention_service import read_source_status, _source_home_aliases
    from paos_mail import parse_mail_frontmatter
    meta = parse_mail_frontmatter(inbox.text(Path(home['home_path']) / 'mailbox' / (message_id + '.md')))
    recipient = meta.get('recipient_agent_id')
    if (meta.get('message_id') != message_id or
            recipient not in {home['home_id'], *(_source_home_aliases(home, installation_file)
                                               if recipient != home['home_id'] else ())}):
        raise ValueError('待清理 Mail 与收件人身份不一致')
    notice = read_source_status(home_ref=home, source_kind='mail', source_ref=message_id,
                                installation_file=installation_file)['notice']
    _check_notice_home(home, notice, installation_file)
    return meta, notice


def _mail_archive(home, message_id, installation_file=None):
    """Read the existing archive marker using the same registered Home aliases."""
    from paos_attention_service import _source_home_aliases
    from paos_mail import _archive_path, _validate_message_id, read_mail_archive_home
    message_id = _validate_message_id(message_id)
    path = _archive_path(Path(home['home_path']), message_id)
    if not inbox.exists(path):
        return None
    record = json.loads(inbox.text(path))
    recipient = record.get('recipient_agent_id') if isinstance(record, dict) else None
    aliases = (_source_home_aliases(home, installation_file)
               if recipient and recipient != home['home_id'] else ())
    # The existing reader still validates the full archive schema and identity.
    return read_mail_archive_home(Path(home['home_path']), home['home_id'], message_id,
                                  recipient_aliases=set(aliases))


def _check_remaining_mail_notice(home, notice, disposition, decided_by, decision_ref, installation_file):
    """Verify a historical Notice against the first marker and retained original."""
    from paos_attention_service import _source_home_aliases
    from paos_mail import parse_mail_frontmatter
    if disposition not in {"withdrawn", "superseded"}:
        raise ValueError("残留 Mail Notice 只能按原决定撤回或替代")
    if notice['home_kind'] != home['home_kind'] or notice['home_id'] not in {
        home['home_id'], *_source_home_aliases(home, installation_file)
    }:
        raise ValueError("残留 Notice 收件人身份不一致")
    mid = notice['source_ref']
    record = read_deleted(home['home_path'], 'mail', mid, home['home_id'])
    if not record or not record.get('notice_missing') or record.get('recipient_home_id') != notice['home_id']:
        raise ValueError("缺少同收件人的首次 Mail 退场记录")
    if (record.get('disposition'), record.get('decided_by'), record.get('decision_ref')) != (
            disposition, decided_by, decision_ref):
        raise ValueError("请沿用首次 Mail 退场的处置、决定者与决定原件")
    original = Path(record.get('preserved_ref', ''))
    if not original.is_absolute() or not inbox.exists(original):
        raise ValueError("首次 Mail 退场记录缺少可读原信")
    meta = parse_mail_frontmatter(inbox.text(original))
    if (str(meta.get('message_id') or '').strip() != mid or
        meta.get('recipient_agent_id') != notice['home_id'] or
        str(meta.get('project_id') or '') != notice['project_id']):
        raise ValueError("原信和残留 Notice 身份不一致")
    return mid


def _reject_existing_mail(mailbox, message_id):
    """Use the normal Mail listing's ID and filename lookup rules."""
    from paos_attention_service import _mail_item_source_ref
    from paos_mail import parse_mail_frontmatter
    for candidate in inbox.children(mailbox, "*.md"):
        meta = parse_mail_frontmatter(inbox.text(candidate))
        declared = str(meta.get("message_id") or "").strip()
        item = {"declared_message_id": declared, "filename": candidate.name}
        if message_id in {declared, candidate.name, candidate.stem, _mail_item_source_ref(item)}:
            raise ValueError(f"Mail 正文仍在其他文件中：{candidate}")


def _missing_mail_evidence(home, message_id, installation_file):
    """Return the current Notice or the first committed cleanup for this MID."""
    from paos_attention_service import read_source_status

    base = Path(home["home_path"])
    _reject_existing_mail(base / "mailbox", message_id)
    status = read_source_status(home_ref=home, source_kind="mail", source_ref=message_id,
                                installation_file=installation_file)
    if status.get("state") == "deleted":
        marker = read_deleted(base, "mail", message_id, home["home_id"])
        if not marker:
            raise ValueError("缺少同一封 Mail 的退场记录，请核验原件")
        return marker["notice_id"], marker
    notice = status["notice"]
    _check_notice_home(home, notice, installation_file)
    if notice["source_kind"] != "mail" or notice["source_ref"] != message_id:
        raise ValueError("Notice 与待清理 Mail 身份不一致")
    return notice["notice_id"], None


def deletion_path(home, kind, ref):
    if kind not in {"mail", "notice"} or not ref or Path(ref).name != ref or any(c in ref for c in '/\\:'):
        raise ValueError("删除输入需要准确的 Mail 或 Notice ID")
    return Path(home) / ("mailbox" if kind == "mail" else "notices") / ".deleted" / (ref + ".json")


def read_deleted(home, kind, ref, home_id=None):
    # These existing archive locators are not message IDs. Their Notice still
    # has its own identity; do not reinterpret a historical locator as a file.
    if kind == "mail" and ref.startswith(("legacy-mail-file:", "rooter-mail-file:")):
        return None
    path = deletion_path(home, kind, ref)
    if not inbox.exists(path):
        return None
    record = json.loads(inbox.text(path))
    if (not isinstance(record, dict) or record.get("schema") != SCHEMA
            or record.get("source_kind") != kind or record.get("source_ref") != ref
            or not record.get("home_id") or (home_id is not None and record["home_id"] != home_id)):
        raise ValueError(f"输入删除标记无效：{path}")
    return record


def _check_assignment(home, mid, notice, meta, installation):
    from paos_task_links import lookup
    from paos_mint import home_todo
    if meta.get("sender_kind") == "agent":
        sender = lookup(installation, meta["sender_id"])
        ref = f'assign-mail:{meta["project_id"]}:{mid}'
        # A multicast invitation stays with the sender until the last handoff.
        # My receipt can retire independently once my exact direct link exists.
        direct = f'assign:{home["home_id"]}/{notice.get("claim_task_ref", "")}'
        for task in home_todo(sender)["tasks"]:
            refs = task["source_refs"]
            if ref in refs and (not notice["claimed"] or direct not in refs):
                raise ValueError("主线仍以原信分工，请负责人先直接关联本人接手任务")


def _transfer(home, mid, notice, meta, installation, disposition, preserved, takeaway):
    """Verify one sender and one delivery, without enumerating unrelated mail.

    Only an explicit reader decision can retire an unclaimed FYI. For a job the
    owner saves the useful instruction before deleting the envelope. The MID
    stays attached until the deletion receipt has committed.
    """
    from paos_stage import task_snapshot
    from paos_todo import write_todo

    if not notice["read"] or notice["read_by_home_id"] != home["home_id"]:
        raise ValueError("本人尚未实读，保留原信")
    _check_assignment(home, mid, notice, meta, installation)
    if disposition == "transferred" and not preserved.startswith("task:"):
        # The author owns the note. We only verify its saved block, never
        # append prose, infer a task or manufacture a claim.
        if notice["claimed"] or takeaway:
            raise ValueError("原稿归位限未认领信，不写入任务要点")
        name, _, block = preserved.rpartition("#^")
        path = Path(name)
        if not block or not path.is_absolute() or path.suffix.lower() != ".md" or not path.is_file():
            raise ValueError("请提供已有 Markdown 原件的绝对路径和 #^块号")
        if path.resolve().parent in {(Path(home["home_path"]) / folder).resolve()
                                     for folder in ("mailbox", "notices")}:
            raise ValueError("请将内容归入原稿，不能用临时输入本身保全")
        if sum(line.strip() == "^" + block for line in path.read_text("utf-8-sig").splitlines()) != 1:
            raise ValueError("原稿块号不存在或重复，保留原信")
        return
    if disposition == "read_only":
        if notice["claimed"] or notice["state"] == "handled":
            raise ValueError("已认领或已办的信不能作为普通提醒退出")
        return
    task_id = notice.get("claim_task_ref")
    if (not task_id or not notice["claimed"] or notice["claimed_by_home_id"] != home["home_id"]
            or preserved != "task:" + task_id or not takeaway.strip()):
        raise ValueError("请先本人接手，给出对应 task:任务号 和 --takeaway 交接要点")
    path, before, doc, task = task_snapshot(home, task_id)
    if task["state"] in {"done", "cancelled"} or "mail:" + mid not in task["source_refs"]:
        raise ValueError("委托与本人当前任务不符，保留原信")
    note = "交接要点 · " + takeaway.strip()
    if note not in task["source_refs"] and takeaway.strip() != task["title"]:
        task["source_refs"].append(note)
        write_todo(path, doc, expected_fingerprint=before)
    return note


def _release_locator(home, mid, task_id):
    """Resume safely after a committed transfer. Do not rewrite other sources."""
    from paos_stage import task_snapshot
    from paos_todo import write_todo, read_todo
    if not any(t["id"] == task_id for t in read_todo(Path(home["home_path"]) / "TODO.md")["tasks"]):
        return  # The entire task has since left the active sheet.
    path, before, doc, task = task_snapshot(home, task_id)
    ref = "mail:" + mid
    if ref in task["source_refs"]:
        task["source_refs"].remove(ref)
        write_todo(path, doc, expected_fingerprint=before)


def delete_input(home, *, message_id="", notice_id="", disposition="consumed_deleted",
                 preserved_ref="", decision_ref="", decided_by="", executed_by="", installation_file=None, takeaway=""):
    from paos_mail import _atomic_create, parse_mail_frontmatter
    from paos_notice import input_identity, notice_id_for, read_notice, notice_archive_files
    from paos_todo import read_todo

    if bool(message_id) == bool(notice_id):
        raise ValueError("必须且只能指定一个 Mail 或 Notice")
    early = disposition in {"transferred", "read_only"}
    if takeaway and disposition != "transferred":
        raise ValueError("--takeaway 只能与 transferred 一起使用")
    if early and (not message_id or executed_by or not installation_file):
        raise ValueError("提前退出只限登记工位本人按原信号办理")
    if not early and disposition not in {"consumed_deleted", "withdrawn", "superseded"}:
        raise ValueError("未知的输入收尾方式")
    if not preserved_ref.strip():
        raise ValueError("请先归位长期内容，提供保留原件或已完成业务的 --preserved-ref")
    if not early and disposition != "consumed_deleted" and (not decision_ref.strip() or not decided_by.strip()):
        raise ValueError("撤回或替代须提供原 Owner/Human 的决定者和原决定")
    base = Path(home["home_path"])
    kind, ref = ("mail", message_id) if message_id else ("notice", notice_id)
    marker = deletion_path(base, kind, ref)
    existing = read_deleted(base, kind, ref, home["home_id"])
    replayed = existing is not None
    missing_mail_initial = False
    if kind == "mail" and _mail_archive(home, ref, installation_file):
        return {"source_ref": ref, "state": "archived_retained"}
    if existing:
        if (disposition == "transferred" and
                (existing["disposition"] != disposition or existing["preserved_ref"] != preserved_ref)):
            raise ValueError("此原号已有不同的收尾记录，请先核对原去向")
        notice_id = existing["notice_id"]
    elif kind == "mail":
        from paos_attention_service import AttentionServiceProblem
        mail_path = base / "mailbox" / (ref + ".md")
        missing_mail_initial = not inbox.exists(mail_path)
        if missing_mail_initial:
            if early or disposition == "consumed_deleted":
                raise ValueError("Mail 正文缺失；只能按原决定显式撤回或替代")
            notice_id, existing = _missing_mail_evidence(home, ref, installation_file)
            replayed = existing is not None
        else:
            try:
                meta, source = _mail_source(home, ref, installation_file)
                notice_id = source["notice_id"]
            except AttentionServiceProblem as error:
                if error.code != "notice_missing":
                    raise
                notice_id = notice_id_for(input_identity(
                    home_kind=home["home_kind"], home_id=home["home_id"],
                    project_id=home.get("project_id", ""), source_kind="mail", source_ref=ref))

    anchors = {f"{kind}:{ref}", "notice:" + notice_id}
    from paos_context import local_source
    source_root = Path(home.get("project_root") or base)
    input_paths = {(base / "notices" / (notice_id + ".md")).resolve()}
    paired_mid = existing.get('paired_message_id', '') if existing and kind == 'notice' else ''
    if kind == "notice" and existing is None:
        candidate = read_notice(base, notice_id)
        if candidate['source_kind'] == 'mail':
            paired_mid = _check_remaining_mail_notice(home, candidate, disposition, decided_by, decision_ref, installation_file)
    if paired_mid:
        anchors.add('mail:' + paired_mid)
        input_paths.add((base / 'mailbox' / (paired_mid + '.md')).resolve())
    if kind == "mail":
        input_paths.add((base / "mailbox" / (ref + ".md")).resolve())

    def references_input(source):
        return source in anchors or local_source(source_root, source) in input_paths

    todo = read_todo(base / "TODO.md")
    # A completed letter can leave an ongoing task. The task itself and
    # all other links remain. Resume only the original committed removal.
    transfer_id = ""
    if existing:
        if existing["disposition"] == "transferred":
            transfer_id = existing.get("claim_task_ref", "")
        else:
            transfer_id = existing.get("release_task", "")
    elif kind == "mail" and preserved_ref.startswith("task:"):
        target = preserved_ref[5:]
        if disposition == "transferred":
            transfer_id = target
        elif (disposition == "consumed_deleted" and installation_file and not executed_by
              and any(t["id"] == target and "mail:" + ref in t["source_refs"] for t in todo["tasks"])):
            transfer_id = target

    def required_by(document):
        required = []
        for task in document["tasks"]:
            if task["state"] in {"done", "cancelled"}:
                continue
            sources = [s for s in task["source_refs"] if not (
                transfer_id == task["id"] and s == "mail:" + ref)]
            if early or transfer_id:
                sources.extend(task["acceptance_refs"])
                sources.extend(row["source_ref"] for row in task["checkpoints"] + task["notify_after"])
            if any(references_input(s) for s in sources if s):
                required.append(task["id"])
        if (early or transfer_id) and any(references_input(s) for s in document["current"]["context_refs"]):
            required.append("Current")
        return required

    dependents = required_by(todo)
    if dependents:
        return {"source_ref": ref, "state": "active_dependency", "tasks": dependents}

    # Retiring one exact locator does not remove the task. Only its sender
    # can assign by this MID; check that sender below, not every other Home.
    if existing is None and not early and not transfer_id:
        from paos_task_links import blockers
        linked = [t for t in todo["tasks"] if any(references_input(s) for s in t["source_refs"])]
        ordinary = kind == "mail" and disposition == "consumed_deleted"
        reasons = blockers(installation_file, home, linked, cleaning_mail=ref if ordinary else "")
        if reasons:
            return {"source_ref": ref, "state": "active_dependency", "blockers": reasons}

    if missing_mail_initial and existing is None:
        # The same MID may have been retired while we checked active references.
        current_id, existing = _missing_mail_evidence(home, ref, installation_file)
        if current_id != notice_id:
            raise ValueError("配对 Notice 已变化，请重新核验")
        replayed = existing is not None

    if existing is None:
        missing_notice = kind == "mail" and not inbox.exists(base / "notices" / (notice_id + ".md"))
        if missing_mail_initial and missing_notice:
            raise ValueError("配对 Notice 已消失，请重新核验")
        if missing_notice and (early or disposition == "consumed_deleted"):
            raise ValueError("Mail 缺少 Notice 消费证明；只能按原决定显式撤回或替代")
        notice = None if missing_notice else read_notice(base, notice_id)
        if notice is not None:
            if kind == "notice" and notice["source_kind"] == "mail":
                if _check_remaining_mail_notice(home, notice, disposition, decided_by, decision_ref, installation_file) != paired_mid:
                    raise ValueError("残留 Notice 来源已变化")
            else:
                _check_notice_home(home, notice, installation_file)
        if disposition == "consumed_deleted" and (not notice["read"] or notice["state"] != "handled"):
            raise ValueError("普通输入须先实际消费并办结；撤回/替代不能冒充消费")
        if transfer_id and disposition == "consumed_deleted":
            meta, notice = _mail_source(home, ref, installation_file)
            _check_assignment(home, ref, notice, meta, installation_file)
            if required_by(read_todo(base / "TODO.md")):
                raise ValueError("新增任务依赖，保留原信")
        if early:
            meta, notice = _mail_source(home, ref, installation_file)
            note = _transfer(home, ref, notice, meta, installation_file, disposition, preserved_ref, takeaway)
            # A concurrent edit may have added a second task or a physical path.
            current = read_todo(base / "TODO.md")
            if note:
                from paos_task_links import task_by_id
                saved = task_by_id(current, transfer_id)
                if (not saved or "mail:" + ref not in saved["source_refs"]
                        or (note not in saved["source_refs"] and saved["title"] != takeaway.strip())):
                    raise ValueError("未在原任务读回交接要点，保留原信")
            if required_by(current):
                raise ValueError("新增任务依赖，保留原信")
        files = notice_archive_files(base, notice_id)
        sender = {}
        missing_mail = False
        if kind == "mail":
            mail = base / "mailbox" / (ref + ".md")
            missing_mail = missing_mail_initial
            if not missing_mail:
                meta = parse_mail_frontmatter(inbox.text(mail))
                # Recipient validation already used the same registered source as the Notice.
                sender = {k: meta.get(k, "") for k in ("sender_kind", "sender_id")}
                files.append(mail)
            handled = base / "mailbox" / ".handled" / (ref + ".json")
            if inbox.exists(handled):
                files.append(handled)
        recipient_home_id = notice["home_id"] if notice is not None else meta.get("recipient_agent_id", "")
        record = {"schema": SCHEMA, "home_id": home["home_id"], "recipient_home_id": recipient_home_id,
                  "source_kind": kind, "source_ref": ref, "notice_id": notice_id,
                  "disposition": disposition, "notice_missing": missing_notice, "mail_missing": missing_mail,
                  "was_read": None if missing_notice else bool(notice["read"]),
                  "was_handled": None if missing_notice else notice["state"] == "handled", **sender,
                  "executed_by": executed_by or home["home_id"],
                  "executed_by_basis": "caller_declared" if executed_by else "home_default",
                  "decided_by": decided_by,
                  "decision_ref": decision_ref, "preserved_ref": preserved_ref,
                  "deleted_at": datetime.now(timezone.utc).isoformat(),
                  "files": [p.relative_to(base).as_posix() for p in files]}
        # A handling decision or custodian action is not proof of a claim.
        # Preserve only the original claimant and task, in this same marker.
        if transfer_id and disposition == "consumed_deleted":
            record["release_task"] = transfer_id
        if notice and notice["claimed"]:
            record["claimed_by_home_id"] = notice["claimed_by_home_id"]
            record["claim_task_ref"] = notice["claim_task_ref"]
        elif disposition == "transferred":
            # 0.3.49 reads this key on replay. Empty means no task to detach.
            record["claim_task_ref"] = ""
        if kind == 'notice' and paired_mid:
            _reject_existing_mail(base / 'mailbox', paired_mid)
            record['paired_message_id'] = paired_mid
        if missing_mail_initial:
            _reject_existing_mail(base / "mailbox", ref)
            if not inbox.exists(base / "notices" / (notice_id + ".md")):
                raise ValueError("配对 Notice 已消失，请重新核验")
        replayed = not _atomic_create(marker, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        existing = read_deleted(base, kind, ref, home["home_id"])
    if paired_mid:
        # A retry can restore the Mail while we read the active task references.
        _reject_existing_mail(base / 'mailbox', paired_mid)
    removed = []
    for name in existing["files"]:
        path = base / name
        if not path.resolve().is_relative_to(base.resolve()):
            raise ValueError(f"删除标记含工位外路径：{name}")
        try:
            inbox.remove(path, missing_ok=True)
        except OSError as error:
            return {"source_ref": ref, "state": "cleanup_pending", "removed": removed,
                    "failed": name, "error": str(error), "retry": "使用相同输入再次执行 input-cleanup"}
        removed.append(name)
    release = (existing.get("claim_task_ref") if existing["disposition"] == "transferred"
               else existing.get("release_task"))
    if release:
        _release_locator(home, ref, release)
    return {"source_ref": ref, "notice_id": notice_id, "state": "deleted", "disposition": existing["disposition"],
            "replayed": replayed, "removed": removed}


def cleanup_task(home: dict, task_id: str, preserved_ref: str | None = "", *,
                 source_roots: Sequence[str | Path] = (), installation_file: str | Path | None = None,
                 message_id: str = "") -> dict:
    """按已办事实逐组处理输入，返回每组去向与整体是否清完。

    指定消息号时只查这一封。整项收尾也不能把已读或认领当成已办。
    前一组删除后，后一组仍可能受依赖保护。重入沿原删除标记接续。
    """
    from paos_attention_service import AttentionServiceProblem, _source_home_aliases
    from paos_todo import read_todo, TodoProblem
    from paos_mail import MailProblem
    from paos_notice import NoticeProblem, input_identity, notice_id_for, notice_archive_files
    task = next((t for t in read_todo(Path(home["home_path"]) / "TODO.md")["tasks"] if t["id"] == task_id), None)
    if task is None:
        raise ValueError(f"收尾 Task 不存在：{task_id}")
    if task["state"] not in {"done", "cancelled"}:
        raise ValueError("任务尚未结束，不能收尾删除输入")
    # The recipient and sender own separate records. Remove only resolved
    # sender references, never remote mail, as part of the owner's normal close.
    if not message_id and installation_file and any(r.startswith("sent-mail:") for r in task["source_refs"]):
        from paos_task_links import compact_mail, task_snapshot
        tracking = compact_mail(installation_file, home, task_id, apply=True, finished=True)
        if tracking["applied"]:
            task = task_snapshot(home, task_id)[-1]
    # Mail groups are checked per input below, since unrelated mail may
    # leave a retained task. Keep non-mail dependencies protected as a unit.
    if not any(r.startswith("mail:") for r in task["source_refs"]):
        from paos_task_links import blockers
        reasons = blockers(installation_file, home, [task])
        if reasons:
            return {"task_id": task_id, "items": [{"state": "active_dependency", "blockers": reasons}],
                    "complete": False}
    results, deleted_notices = [], set()
    anchors = ([f"mail:{message_id}"] if message_id else
               sorted(dict.fromkeys(task["source_refs"]), key=lambda value: not value.startswith("mail:")))
    covered_notices = set()
    active = []
    for anchor in anchors:
        kind, _, ref = anchor.partition(":")
        archive = _mail_archive(home, ref, installation_file) if kind == 'mail' else None
        if archive:
            results.append({"source_ref": ref, "state": "archived_retained"})
            for ident in {home['home_id'], archive['recipient_agent_id'], *_source_home_aliases(home, installation_file)}:
                covered_notices.add(notice_id_for(input_identity(home_kind=home["home_kind"], home_id=ident,
                    project_id=home.get("project_id", ""), source_kind="mail", source_ref=ref)))
        elif kind in {"mail", "notice"} and not (kind == "notice" and ref in covered_notices):
            if kind == 'notice' and ref in deleted_notices:
                continue
            existing = read_deleted(home['home_path'], kind, ref, home['home_id'])
            if existing:
                # Resume the already committed deletion, not a new preservation decision.
                result = delete_input(home, message_id=ref if kind == 'mail' else '',
                    notice_id=ref if kind == 'notice' else '', preserved_ref=existing['preserved_ref'],
                    installation_file=installation_file)
                results.append(result)
                covered_notices.add(existing['notice_id'])
                if result['state'] == 'deleted':
                    deleted_notices.add(result['notice_id'])
            else:
                active.append(anchor)
    anchors = active
    if not anchors:
        return {"task_id": task_id, "items": results,
                "complete": all(r['state'] in {'deleted', 'archived_retained'} for r in results)}
    preserved_ref = str(preserved_ref or "").strip()
    automatic = not preserved_ref
    preserved_ref = preserved_ref or str(task.get("artifact_ref") or "").strip()
    from paos_content import scoped_file
    from paos_context import local_source
    root = Path(home.get("project_root") or home["home_path"])
    try:
        if not preserved_ref:
            raise ValueError("缺少保全入口：请先归位成果或必要原话")
        preserved = (scoped_file(root, preserved_ref,
                     source_roots=source_roots if home["home_kind"] == "rooter" else ())
                     if automatic else local_source(root, preserved_ref))
        for anchor in anchors:
            kind, _, ref = anchor.partition(":")
            if kind not in {"mail", "notice"}:
                continue
            notice = (_mail_source(home, ref, installation_file)[1]['notice_id']
                       if kind == "mail" else ref)
            base = Path(home["home_path"])
            inputs = [base / "mailbox" / (ref + ".md"), base / "mailbox/.handled" / (ref + ".json"),
                      *notice_archive_files(base, notice)]
            if preserved_ref in {anchor, 'notice:' + notice} or preserved in {p.resolve() for p in inputs}:
                raise ValueError("保全入口不能是待删输入自身")
        if automatic:
            with preserved.open("rb") as stream:
                stream.read(1)
    except (OSError, ValueError, AttentionServiceProblem) as error:
        return {"task_id": task_id, "complete": False, "items": results + [
            {"source_ref": a.partition(":")[2], "state": "cleanup_pending", "error": str(error),
             "retry": f"paos input-cleanup {home['home_id']} --task {task_id} --preserved-ref <可读保全原件>"}
            for a in anchors if a.startswith(("mail:", "notice:"))]}
    for anchor in anchors:
        kind, _, ref = anchor.partition(":")
        if kind not in {"mail", "notice"}:
            continue
        if kind == "notice" and ref in deleted_notices:
            continue
        try:
            if kind == "mail" and _mail_archive(home, ref, installation_file):
                results.append({"source_ref": ref, "state": "archived_retained"})
                continue
            # Task completion does not establish consumption of any linked input.
            # Only a separately recorded handled receipt permits normal deletion.
            result = delete_input(home, message_id=ref if kind == "mail" else "",
                                  notice_id=ref if kind == "notice" else "", preserved_ref=preserved_ref,
                                  installation_file=installation_file)
            if result["state"] == "deleted":
                deleted_notices.add(result["notice_id"])
        except (OSError, ValueError, NoticeProblem, MailProblem, TodoProblem, AttentionServiceProblem) as error:
            result = {"source_ref": ref, "state": "cleanup_pending", "error": str(error)}
        results.append(result)
    return {"task_id": task_id, "items": results,
            "complete": all(r["state"] in {"deleted", "archived_retained"} for r in results)}


def cleanup_completed_task(home: dict, task_id: str, preserved_ref: str | None = "", *,
                           source_roots: Sequence[str | Path] = (), installation: Path | None = None,
                           message_id: str = "") -> dict:
    """A committed business result survives a pending input cleanup."""
    from paos_todo import TodoProblem
    from paos_registry import RegistryProblem
    from paos_installation import InstallationProblem
    from paos_mail import MailProblem
    from paos_notice import NoticeProblem
    from paos_attention_service import AttentionServiceProblem
    try:
        if installation is not None and home["home_kind"] == "rooter" and not str(preserved_ref or '').strip():
            from paos_phase_cli import _project_roots
            from paos_installation import effective_data_root, load_installation_descriptor
            source_roots = _project_roots(installation, effective_data_root(load_installation_descriptor(installation)))
        return cleanup_task(home, task_id, preserved_ref, source_roots=source_roots,
                            installation_file=installation, message_id=message_id)
    except (OSError, ValueError, TodoProblem, RegistryProblem, InstallationProblem, MailProblem, NoticeProblem,
            AttentionServiceProblem) as error:
        return {"task_id": task_id, "complete": False, "state": "cleanup_pending", "error": str(error),
                "retry": f"paos input-cleanup {home['home_id']} --task {task_id} --preserved-ref <可读保全原件>"}


def add_cleanup_parser(sub):
    cmd = sub.add_parser("input-cleanup", help="Delete short-lived recipient inputs; preserve deduplication")
    cmd.add_argument("home")
    target = cmd.add_mutually_exclusive_group(required=True)
    target.add_argument("--task")
    target.add_argument("--message-id")
    target.add_argument("--notice-id")
    cmd.add_argument("--preserved-ref", default="", help="保全原件；transferred 使用 task:任务号 或绝对路径.md#^块号，已办信指定 task:任务号 可解除该信引用；纯提醒 read_only 可不填")
    cmd.add_argument("--disposition", choices=["consumed_deleted", "withdrawn", "superseded", "transferred", "read_only"], default="consumed_deleted")
    cmd.add_argument("--takeaway", default="", help="transferred 专用。将要点写入 --preserved-ref task:任务号，保持任务未完。read_only 限本人判明无行动的提醒")
    cmd.add_argument("--decision-ref", default="")
    cmd.add_argument("--decided-by", default="")
    cmd.add_argument("--executed-by", default="", help="Actual operator; records attribution only, does not grant authority")


def execute_cleanup(args, installation):
    from paos_attention_service import resolve_home_by_registry
    home = resolve_home_by_registry(args.home, installation_file=str(installation))
    if args.disposition == "read_only":
        args.preserved_ref = "read_only"
    if not args.preserved_ref.strip():
        raise ValueError("请提供 --preserved-ref")
    if args.task:
        if args.executed_by:
            raise ValueError("代管执行人只支持逐条清理；按任务收尾保持本人办理语义")
        if args.disposition != "consumed_deleted":
            raise ValueError("撤回/替代只接受原决定明确指向的单条输入")
        result = cleanup_task(home, args.task, args.preserved_ref, installation_file=installation)
    else:
        result = delete_input(home, message_id=args.message_id or "", notice_id=args.notice_id or "",
                              disposition=args.disposition, preserved_ref=args.preserved_ref,
                              decision_ref=args.decision_ref, decided_by=args.decided_by,
                              executed_by=args.executed_by, installation_file=installation, takeaway=args.takeaway)
    complete = result.get("complete", result.get("state") in {"deleted", "archived_retained"})
    return {"ok": complete, "schema": "paoe-input-cleanup/v1", **result}
