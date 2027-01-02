"""Durable, immutable Mail in each Agent's Workstation mailbox/.

Mail content, Notice handling and TODO task state have different owners.
The dispatch envelope freezes the original recipient set; message_id reuse
must mean the *same* content and recipients, even if team membership changes.
"""

from __future__ import annotations

import paos_inbox as inbox
import hashlib
import json
import re
from collections import Counter
from contextlib import closing
import sqlite3
import uuid
from paos_input_cleanup import read_deleted
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable


MAIL_SCHEMA = "paos-workstation-mail/v1"
DISPATCH_SCHEMA = "paos-workstation-mail-dispatch/v1"
HANDLED_SCHEMA = "paos-workstation-mail-handled/v1"
ARCHIVE_SCHEMA = "paos-workstation-mail-archive/v1"
MAIL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,119}$")
# Pre-V1.3 mailbox files used their filename stem as the lookup ID.  Keep that
# narrow archive/read path available without widening new Mail ID generation.
LEGACY_MAIL_ID_RE = re.compile(r'^[^\x00-\x1f<>:"/\\|?*]{1,160}$')
MAX_SUBJECT_CHARS = 240
MAX_BODY_CHARS = 256 * 1024


class MailProblem(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def new_message_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"mail-{stamp}-{uuid.uuid4().hex[:10]}"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean_single_line(value: Any, *, label: str, max_chars: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > max_chars:
        raise MailProblem(
            "mail_field_too_long",
            f"{label} 超过 {max_chars} 字符限制。",
            {"field": label, "max_chars": max_chars},
        )
    return text


def _validate_message_id(value: str, *, allow_legacy: bool = False) -> str:
    text = str(value or "").strip()
    if MAIL_ID_RE.fullmatch(text):
        return text
    if (
        allow_legacy
        and text not in {".", ".."}
        and not text.endswith((".", " "))
        and LEGACY_MAIL_ID_RE.fullmatch(text)
    ):
        return text
    raise MailProblem(
        "mail_message_id_invalid",
        "message_id 必须为 3–120 位字母、数字、点、下划线或短横线。",
        {"message_id": text},
    )


def _atomic_create(path: Path, text: str) -> bool:
    """Create immutable text once. Return False when it already exists."""
    stored = inbox.put(path, text)
    if stored is not None:
        return stored
    with inbox.staging_file(path) as staged:
        try:
            return inbox.publish_file(staged, path, text, replace=False)
        except OSError as exc:
            raise MailProblem(
                "mail_write_failed",
                f"无法写入 Mail 文件：{path}",
                {"path": str(path), "os_error": str(exc)},
            ) from exc


def _atomic_replace(path: Path, text: str) -> None:
    if inbox.put(path, text, replace=True) is not None:
        return
    with inbox.staging_file(path) as staged:
        try:
            inbox.publish_file(staged, path, text, replace=True)
        except OSError as exc:
            raise MailProblem(
                "mail_handling_write_failed",
                f"无法更新 Mail handling 记录：{path}",
                {"path": str(path), "os_error": str(exc)},
            ) from exc


def _project_agent_ids(project: dict[str, Any], *, active_only: bool = False) -> list[str]:
    """Preserve roster order. A broadcast excludes historical seats."""
    keys = (
        str(member.get("id") or "").strip()
        for member in project.get("sessions") or []
        if isinstance(member, dict) and (not active_only or member.get("status") != "historical")
    )
    return list(dict.fromkeys(key for key in keys if key))


def resolve_recipients(
    project: dict[str, Any],
    *,
    recipients: Iterable[str] | None = None,
    broadcast: bool = False,
    registry_lookup: Callable[[str], Any] | None = None,
) -> list[str]:
    requested = list(recipients or [])
    if broadcast and requested:
        raise MailProblem(
            "mail_recipient_mode_conflict",
            "broadcast 与显式 --to 不能同时使用。",
        )
    if broadcast:
        resolved = _project_agent_ids(project, active_only=True)
    else:
        known = set(_project_agent_ids(project))
        resolved = []
        for value in requested:
            agent_id = str(value or "").strip()
            if agent_id and agent_id not in resolved:
                resolved.append(agent_id)
        unknown = [agent_id for agent_id in resolved if agent_id not in known]
        if unknown and registry_lookup is not None:
            from paos_attention_home import AttentionServiceProblem

            # Only a missing address means "unknown". A broken registry must
            # surface here, not turn into a message saying the user mistyped.
            missing = []
            for agent_id in unknown:
                try:
                    registry_lookup(agent_id)
                except AttentionServiceProblem as problem:
                    if problem.code != "attention_recipient_home_not_registered":
                        raise
                    missing.append(agent_id)
            unknown = missing
        if unknown:
            raise MailProblem(
                "mail_recipient_unknown",
                "存在不属于当前 Project 的 Agent recipient。",
                {"unknown_recipients": unknown},
            )
    if not resolved:
        raise MailProblem(
            "mail_recipient_empty",
            "Mail 至少需要一个明确 recipient。",
        )
    return resolved


def _render_mail(
    *,
    message_id: str,
    project_id: str,
    recipient_id: str,
    created_at: str,
    sender_kind: str,
    sender_id: str,
    subject: str,
    body: str,
    audience: str,
) -> str:
    q = lambda value: json.dumps(str(value), ensure_ascii=False)
    return "\n".join(
        [
            "---",
            f"schema: {MAIL_SCHEMA}",
            f"message_id: {q(message_id)}",
            f"project_id: {q(project_id)}",
            f"recipient_agent_id: {q(recipient_id)}",
            f"created_at: {q(created_at)}",
            f"sender_kind: {q(sender_kind)}",
            f"sender_id: {q(sender_id)}",
            f"audience: {q(audience)}",
            f"subject: {q(subject)}",
            "---",
            "",
            f"# {subject}",
            "",
            body.rstrip(),
            "",
        ]
    )


def _dispatch_db_path(root: Path, *,
                      installation_path: str | Path | None = None,
                      project_id: str = "") -> Path:
    if installation_path is not None:
        from paos_data_paths import mail_dispatch_db_path, project_scope, rooter_scope, scope_for_root
        scope = (
            rooter_scope() if project_id == "rooter" else project_scope(project_id)
        ) if project_id else scope_for_root(root, installation_path)
        return mail_dispatch_db_path(scope, installation_path)
    return Path(root) / ".paos" / "mail" / "dispatch.sqlite3"


def _mail_path(root: Path, recipient_id: str, message_id: str) -> Path:
    return root / "Workstations" / recipient_id / "mailbox" / f"{message_id}.md"


def _handled_path(root: Path, recipient_id: str, message_id: str) -> Path:
    return (
        root
        / "Workstations"
        / recipient_id
        / "mailbox"
        / ".handled"
        / f"{message_id}.json"
    )


def _archive_path(home_path: Path, message_id: str) -> Path:
    return Path(home_path) / "mailbox" / ".archived" / f"{message_id}.json"


def read_mail_archive_home(
    home_path: Path,
    agent_id: str,
    message_id: str,
    *,
    allow_legacy: bool = False,
    recipient_aliases: set[str] | None = None,
) -> dict[str, Any] | None:
    """Read the explicit archive marker from one exact Home."""
    message_id = _validate_message_id(message_id, allow_legacy=allow_legacy)
    path = _archive_path(Path(home_path), message_id)
    if not inbox.exists(path):
        return None
    try:
        record = json.loads(inbox.text(path))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MailProblem(
            "mail_archive_record_invalid",
            f"Mail archive 记录无法读取：{path}",
            {"path": str(path), "cause": str(exc)},
        ) from exc
    if (
        not isinstance(record, dict)
        or record.get("schema") != ARCHIVE_SCHEMA
        or record.get("message_id") != message_id
        or record.get("recipient_agent_id") not in {agent_id, *(recipient_aliases or ())}
        or not str(record.get("history_root") or "").strip()
    ):
        raise MailProblem(
            "mail_archive_record_invalid",
            f"Mail archive 记录内容无效：{path}",
            {"path": str(path), "message_id": message_id},
        )
    return record


def record_mail_archive_home(
    home_path: Path,
    agent_id: str,
    message_id: str,
    *,
    history_root: str,
    allow_legacy: bool = False,
) -> dict[str, Any]:
    """Persist the explicit archive marker in one exact Home after verified removal."""
    message_id = _validate_message_id(message_id, allow_legacy=allow_legacy)
    history_root = str(history_root or "").strip()
    if not history_root:
        raise MailProblem(
            "mail_archive_history_root_missing",
            "Mail archive 记录缺少历史批次目录。",
            {"message_id": message_id},
        )
    path = _archive_path(Path(home_path), message_id)
    record = {
        "schema": ARCHIVE_SCHEMA,
        "message_id": message_id,
        "recipient_agent_id": agent_id,
        "history_root": history_root,
        "archived_at": utc_now_iso(),
    }
    text = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    if not _atomic_create(path, text):
        existing = read_mail_archive_home(
            Path(home_path), agent_id, message_id, allow_legacy=allow_legacy
        )
        if existing is None:
            raise MailProblem(
                "mail_archive_record_invalid",
                f"Mail archive 记录创建失败：{path}",
                {"path": str(path), "message_id": message_id},
            )
        if str(existing.get("history_root") or "") != history_root:
            raise MailProblem(
                "mail_archive_record_conflict",
                "同一 message_id 已归档到不同历史批次。",
                {
                    "message_id": message_id,
                    "existing_history_root": existing.get("history_root"),
                    "requested_history_root": history_root,
                },
            )
        return existing
    return record


def read_mail_archive(
    root: Path,
    agent_id: str,
    message_id: str,
    *,
    allow_legacy: bool = False,
    recipient_aliases: set[str] | None = None,
) -> dict[str, Any] | None:
    """Project-root convenience wrapper; Home-specific reads use *_home."""
    return read_mail_archive_home(
        Path(root) / "Workstations" / agent_id,
        agent_id,
        message_id,
        allow_legacy=allow_legacy,
        recipient_aliases=recipient_aliases,
    )


def record_mail_archive(
    root: Path,
    agent_id: str,
    message_id: str,
    *,
    history_root: str,
    allow_legacy: bool = False,
) -> dict[str, Any]:
    """Project-root convenience wrapper; Home-specific writes use *_home."""
    return record_mail_archive_home(
        Path(root) / "Workstations" / agent_id,
        agent_id,
        message_id,
        history_root=history_root,
        allow_legacy=allow_legacy,
    )


_DISPATCH_TABLE = """CREATE TABLE IF NOT EXISTS dispatches (
    message_id TEXT PRIMARY KEY, record TEXT NOT NULL) WITHOUT ROWID"""


def _dispatch(path: Path, mid: str, *, create=None, required=False):
    """Read the frozen audience or insert one candidate. Concurrent first sends
    always use the winner's exact envelope. Readers never create a new store.
    """
    try:
        if create is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            uri = path.resolve().as_uri() + "?mode=rwc"
        else:
            uri = path.resolve().as_uri() + "?mode=ro"
        row = None
        if create is not None or path.is_file():
            with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db, db:
                if create is not None:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute(_DISPATCH_TABLE)
                    inserted = db.execute(
                        "INSERT INTO dispatches VALUES(?,?) ON CONFLICT(message_id) DO NOTHING",
                        (mid, json.dumps(create, ensure_ascii=False, indent=2) + "\n"))
                    if inserted.rowcount:
                        return create
                # A concurrent creator may still be committing its first table.
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    row = db.execute("SELECT record FROM dispatches WHERE message_id=?", (mid,)).fetchone()
        if row:
            record = json.loads(row[0])
            if not isinstance(record, dict) or record.get("schema") != DISPATCH_SCHEMA or record.get("message_id") != mid:
                raise MailProblem("mail_dispatch_invalid", f"发件记录与原号不符：{mid}")
            return record
    except (OSError, sqlite3.Error, json.JSONDecodeError) as error:
        raise MailProblem("mail_dispatch_invalid", f"无法访问发件记录 {path}：{error}") from error
    if required:
        raise MailProblem("mail_dispatch_missing", f"找不到发件记录 {mid}：{path}")
    return None


def read_dispatch(root, message_id, *, installation_path=None, project_id=""):
    path = _dispatch_db_path(root, installation_path=installation_path, project_id=project_id)
    return _dispatch(path, _validate_message_id(message_id), required=True)


def _assert_dispatch_matches(
    dispatch: dict[str, Any],
    *,
    project_id: str,
    sender_kind: str,
    sender_id: str,
    subject: str,
    body: str,
) -> None:
    expected = {
        "project_id": project_id,
        "sender_kind": sender_kind,
        "sender_id": sender_id,
        "subject": subject,
        "body_sha256": _sha256_text(body),
    }
    mismatches = {
        key: {"existing": dispatch.get(key), "requested": value}
        for key, value in expected.items()
        if dispatch.get(key) != value
    }
    if mismatches:
        raise MailProblem(
            "mail_message_id_conflict",
            "同一 message_id 的发件项目、发件人或内容不一致。重试须沿用首次发件的 project_id 和原信。"
            "若只补提醒，用 paos wake trigger。",
            {"message_id": dispatch.get("message_id"), "mismatches": mismatches},
        )


def _dispatch_for_send(
    path: Path,
    project: dict[str, Any],
    fields: dict[str, str],
    body: str,
    recipients: list[str],
    lookup: Callable[[str], Any] | None,
    sleep_turn: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    """给第一次投递定下收件人和时间。复投用原记录，广播不会发给后来入职的同事。

    第二项只在首次写入时带回已排好的信，投递时直接用，不重新排版。
    库内仍只保存原有的发件凭据，未给每封信增加一份正文。
    """
    mid = fields["message_id"]
    previous = _dispatch(path, mid)
    broadcast = fields["audience"] == "broadcast"
    # A retry of an old broadcast need not even read today's roster.
    if previous and broadcast:
        addresses = previous["recipients"]
    else:
        addresses = resolve_recipients(
            project, recipients=recipients, broadcast=broadcast, registry_lookup=lookup,
        )
    if previous is None:
        if not path.exists() and any((path.parent / "dispatch").glob("*.json")):
            raise MailProblem("mail_dispatch_import_required", "请先离线导入该项目的旧发件记录")
        created_at = utc_now_iso()
        rendered = {
            who: _render_mail(**fields, recipient_id=who, body=body, created_at=created_at)
            for who in addresses
        }
        expected = {
            who: {
                "relative_path": str(Path("Workstations") / who / "mailbox" / f"{mid}.md"),
                "sha256": _sha256_text(text),
            }
            for who, text in rendered.items()
        }
        candidate = dict(schema=DISPATCH_SCHEMA, **fields, created_at=created_at,
                         body_sha256=_sha256_text(body), recipients=addresses, expected_files=expected)
        if sleep_turn:
            candidate["sleep_turn"] = sleep_turn
        # INSERT ... ON CONFLICT returns the winner's original record. The
        # other sender must use that exact timestamp on every missing copy.
        previous = _dispatch(path, mid, create=candidate)
        if previous is candidate:
            return candidate, rendered
    _assert_dispatch_matches(
        previous, project_id=fields["project_id"], sender_kind=fields["sender_kind"],
        sender_id=fields["sender_id"], subject=fields["subject"], body=body,
    )
    if previous["audience"] != fields["audience"]:
        raise MailProblem(
            "mail_message_id_conflict", "原消息号的投递方式不同。",
            dict(message_id=mid, existing_audience=previous["audience"], requested_audience=fields["audience"]),
        )
    if not broadcast and addresses != previous["recipients"]:
        raise MailProblem(
            "mail_message_id_conflict", "原消息号的收件人不同。",
            dict(message_id=mid, existing_recipients=previous["recipients"], requested_recipients=addresses),
        )
    return previous, {}


def _deliver_copy(
    root: Path, who: str, record: dict[str, Any], body: str, rendered: str | None,
) -> dict[str, Any]:
    """只补尚未送到的原件。收件人已收起或明确归档的信不会重新出现。"""
    mid = record["message_id"]
    path = _mail_path(root, who, mid)
    receipt = {"recipient_agent_id": who, "path": str(path)}
    if read_deleted(path.parent.parent, "mail", mid):
        return dict(receipt, state="deleted")
    if not path.parent.is_dir():
        # Cross-project delivery is handled at the recipient's registered Home.
        return dict(receipt, state="workstation_missing")

    if rendered is None and not inbox.exists(path):
        archived = read_mail_archive(root, who, mid)
        if archived is not None:
            return dict(receipt, state="archived", history_root=archived.get("history_root") or "",
                        detail="已归档。沿历史批次用 attention history-read 读原信。")
        rendered = _render_mail(
            message_id=mid, project_id=record["project_id"], recipient_id=who,
            created_at=record["created_at"], sender_kind=record["sender_kind"],
            sender_id=record["sender_id"], subject=record["subject"], body=body,
            audience=record["audience"],
        )

    # A first send needs one insert, with no preliminary existence query.
    if rendered is not None and _atomic_create(path, rendered):
        return dict(receipt, state="delivered")

    # A concurrent insert or an explicit replay found this ID in the inbox.
    # Reuse that copy only when the content belongs to the original dispatch.
    try:
        actual = inbox.text(path)
    except (OSError, UnicodeError) as exc:
        raise MailProblem("mail_delivery_conflict", f"已存在的 Mail 无法读取：{path}",
                          dict(receipt, cause=str(exc))) from exc
    if _sha256_text(actual) != record["expected_files"][who]["sha256"]:
        raise MailProblem("mail_delivery_conflict", "收件箱中同号原信不同。重试须沿用首次发件的 project_id 和原信。"
                          "若只补提醒，用 paos wake trigger。", receipt)
    return dict(receipt, state="already_delivered")


def send_mail(
    *,
    root: Path,
    project: dict[str, Any],
    subject: str,
    body: str,
    recipients: Iterable[str] | None = None,
    broadcast: bool = False,
    sender_kind: str = "human",
    sender_id: str = "",
    message_id: str = "",
    registry_lookup: Callable[[str], Any] | None = None,
    installation_path: str | Path | None = None,
    sleep_turn: str = "",
    reserve_only: bool = False,
) -> dict[str, Any]:
    """发一条普通消息，或为稍后投递保留同一份信。

    这里只处理信件。是否关联某项任务、是否提醒原会话，由调用方决定。
    """
    root = Path(root)
    if not root.is_dir():
        raise MailProblem("mail_project_root_missing", f"Project root 不存在：{root}",
                          {"root_path": str(root)})
    project_id = str(project.get("id") or "").strip()
    if not project_id:
        raise MailProblem("mail_project_id_missing", "Project 缺少 id。")
    subject = _clean_single_line(subject, label="subject", max_chars=MAX_SUBJECT_CHARS)
    if not subject:
        raise MailProblem("mail_subject_empty", "Mail subject 不能为空。")
    body = str(body or "")
    if len(body) > MAX_BODY_CHARS:
        raise MailProblem("mail_body_too_long", f"Mail body 超过 {MAX_BODY_CHARS} 字符限制。",
                          {"max_chars": MAX_BODY_CHARS})
    fields = dict(
        project_id=project_id, message_id=_validate_message_id(message_id or new_message_id()),
        subject=subject, audience="broadcast" if broadcast else "targeted",
        sender_kind=_clean_single_line(sender_kind or "human", label="sender_kind", max_chars=40),
        sender_id=_clean_single_line(sender_id, label="sender_id", max_chars=120),
    )
    path = _dispatch_db_path(root, installation_path=installation_path, project_id=project_id)
    requested = list(recipients or ())
    record, copies = _dispatch_for_send(
        path, project, fields, body, requested, registry_lookup, sleep_turn,
    )
    if (record.get("sleep_turn", "") != sleep_turn or
            (sleep_turn and record["recipients"] != requested)):
        raise MailProblem("mail_message_id_conflict", "原消息号已用于另一投递或回合")
    if reserve_only:
        return record

    deliveries = [_deliver_copy(root, who, record, body, copies.get(who))
                  for who in record["recipients"]]
    # Other projects need the actual words, not just the local receipt.
    return dict(
        schema=DISPATCH_SCHEMA, **fields, created_at=record["created_at"], body=body,
        recipients=record["recipients"], dispatch_path=str(path), deliveries=deliveries,
        counts=dict(Counter(item["state"] for item in deliveries)),
    )


def dispatch_status(
    root: Path,
    message_id: str,
    *,
    registry_lookup: Callable[[str], dict[str, Any]] | None = None,
    installation_path: str | Path | None = None,
    project_id: str = "",
) -> dict[str, Any]:
    """公共 Mail 状态读面。跨 Project / Rooter 接收者的 durable Mail 不落在
    发送方 root。传 registry_lookup（如 resolve_home_by_registry）时，登记
    Home 即权威：全部接收者按当前登记读，同名源端旧副本不覆盖登记事实
    （原 dispatch 合同 sha256 仍是内容唯一事实，冲突/篡改如实在
    state/conflict 报告）；登记失败如实传播，不猜路径、不静默 fallback、
    无新 store。不传 resolver 则维持 ToolIo 原明确合同（旧路径读面）。"""
    root = Path(root)
    message_id = _validate_message_id(message_id)
    dispatch = read_dispatch(root, message_id, installation_path=installation_path, project_id=project_id)
    states: list[dict[str, Any]] = []
    expected_files = dispatch.get("expected_files") or {}
    resolved_homes: dict[str, dict[str, Any]] | None = None
    if registry_lookup is not None:
        resolved_homes = {
            str(recipient_id): registry_lookup(str(recipient_id))
            for recipient_id in dispatch.get("recipients") or []
        }
    for recipient_id in dispatch.get("recipients") or []:
        if resolved_homes is not None:
            resolved = resolved_homes.get(str(recipient_id)) or {}
            path = (
                Path(str(resolved.get("home_path") or ""))
                / "mailbox"
                / f"{message_id}.md"
            )
        else:
            path = _mail_path(root, str(recipient_id), message_id)
        expected_sha = str(
            (expected_files.get(str(recipient_id)) or {}).get("sha256") or ""
        )
        if read_deleted(path.parent.parent, "mail", message_id):
            states.append({"recipient_agent_id": str(recipient_id), "state": "deleted", "path": str(path)})
            continue
        if not inbox.exists(path):
            archived = read_mail_archive_home(
                path.parent.parent, str(recipient_id), message_id
            )
            if archived is not None:
                state = "archived"
                actual_sha = ""
                states.append(
                    {
                        "recipient_agent_id": str(recipient_id),
                        "state": state,
                        "path": str(path),
                        "sha256": actual_sha,
                        "history_root": str(archived.get("history_root") or ""),
                    }
                )
                continue
            state = "missing"
            actual_sha = ""
        else:
            try:
                actual_sha = hashlib.sha256(inbox.read(path)[0]).hexdigest()
            except OSError:
                state = "unreadable"
                actual_sha = ""
            else:
                state = "delivered" if actual_sha == expected_sha else "conflict"
        states.append(
            {
                "recipient_agent_id": str(recipient_id),
                "state": state,
                "path": str(path),
                "sha256": actual_sha,
            }
        )
    return {
        "schema": "paos-workstation-mail-status/v1",
        "message_id": message_id,
        "project_id": dispatch.get("project_id"),
        "sender_kind": dispatch.get("sender_kind"),
        "sender_id": dispatch.get("sender_id"),
        "subject": dispatch.get("subject"),
        "audience": dispatch.get("audience"),
        "recipients": list(dispatch.get("recipients") or []),
        "deliveries": states,
    }


def expected_mail_sha(root: Path, message_id: str, recipient_id: str, *,
                      installation_path=None, project_id="") -> str:
    """-existing Mail 合同：per-recipient 原件 sha256（dispatch 唯一事实源）"""
    message_id = _validate_message_id(message_id)
    dispatch = read_dispatch(root, message_id, installation_path=installation_path, project_id=project_id)
    entry = (dispatch.get("expected_files") or {}).get(str(recipient_id)) or {}
    return str(entry.get("sha256") or "")


def parse_mail_frontmatter(text: str) -> dict[str, Any]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    result: dict[str, Any] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if not sep:
            continue
        raw = value.strip()
        try:
            result[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            result[key.strip()] = raw
    return result


def mail_metadata(root: Path, agent_id: str) -> Iterable[dict[str, Any]]:
    """按原顺序列出未删除的信。只读信头，单封不可读时保留错误行。

    新版按 Notice 判断未办。旧版 list_mail 才需逐封读取旧办结记录。
    """
    mailbox = Path(root) / "Workstations" / agent_id / "mailbox"
    if not mailbox.is_dir():
        raise MailProblem(
            "mailbox_missing",
            f"Agent mailbox 不存在：{mailbox}",
            {"agent_id": agent_id, "path": str(mailbox)},
        )
    for path in sorted(inbox.children(mailbox, "*.md"), reverse=True):
        if read_deleted(mailbox.parent, "mail", path.stem):
            continue
        try:
            meta = parse_mail_frontmatter(inbox.text(path))
        except (OSError, UnicodeError) as exc:
            yield {"filename": path.name, "path": str(path), "error": str(exc)}
            continue
        declared_message_id = str(meta.get("message_id") or "").strip()
        yield {
            "filename": path.name,
            "path": str(path),
            "message_id": declared_message_id or path.stem,
            "declared_message_id": declared_message_id,
            "message_id_source": (
                "frontmatter" if declared_message_id else "filename_fallback"
            ),
            "created_at": meta.get("created_at", ""),
            "sender_kind": meta.get("sender_kind", ""),
            "sender_id": meta.get("sender_id", ""),
            "subject": meta.get("subject", ""),
            "audience": meta.get("audience", ""),
        }


def list_mail(root: Path, agent_id: str) -> dict[str, Any]:
    """旧版收件列表沿用原办结记录，保留逐封读取失败的原因。"""
    mailbox = Path(root) / "Workstations" / agent_id / "mailbox"
    items = list(mail_metadata(root, agent_id))
    unhandled_count = 0
    for item in items:
        if "error" in item:
            item.update(handled=False, handling_state="unhandled")
            unhandled_count += 1
            continue
        try:
            handling = read_handling(root, agent_id, item["message_id"])
        except MailProblem as problem:
            handling = {
                "handled": False,
                "state": "unhandled",
                "error": {
                    "code": problem.code,
                    "detail": str(problem),
                    "details": problem.details,
                },
            }
        item.update(
            handled=bool(handling.get("handled")),
            handling_state=str(handling.get("state") or "unhandled"),
            handling_reason=str(handling.get("reason") or ""),
            handling_error=handling.get("error"),
        )
        if not item["handled"]:
            unhandled_count += 1
    return {
        "schema": "paos-workstation-mail-list/v1",
        "agent_id": agent_id,
        "mailbox_path": str(mailbox),
        "count": len(items),
        "unhandled_count": unhandled_count,
        "items": items,
    }


def mail_archive_files(
    root: Path,
    agent_id: str,
    message_id: str,
    *,
    allow_legacy: bool = False,
) -> list[Path]:
    """Return the immutable Mail and optional legacy handling file for one input."""
    message_id = _validate_message_id(message_id, allow_legacy=allow_legacy)
    candidates = (
        _mail_path(Path(root), agent_id, message_id),
        _handled_path(Path(root), agent_id, message_id),
    )
    return [path for path in candidates if inbox.exists(path)]


def read_mail(
    root: Path,
    agent_id: str,
    message_id: str,
    *,
    allow_legacy: bool = False,
) -> dict[str, Any]:
    message_id = _validate_message_id(message_id, allow_legacy=allow_legacy)
    path = _mail_path(Path(root), agent_id, message_id)
    if not inbox.exists(path):
        raise MailProblem(
            "mail_message_missing",
            f"Mail message 不存在：{path}",
            {"agent_id": agent_id, "message_id": message_id, "path": str(path)},
        )
    try:
        text = inbox.text(path)
    except (OSError, UnicodeError) as exc:
        raise MailProblem(
            "mail_message_unreadable",
            f"Mail message 无法读取：{path}",
            {"path": str(path), "cause": str(exc)},
        ) from exc
    meta = parse_mail_frontmatter(text)
    try:
        handling = read_handling(root, agent_id, message_id)
    except MailProblem as problem:
        handling = {
            "handled": False,
            "state": "unhandled",
            "error": {
                "code": problem.code,
                "detail": str(problem),
                "details": problem.details,
            },
        }
    return {
        "schema": "paos-workstation-mail-read/v1",
        "agent_id": agent_id,
        "message_id": message_id,
        "path": str(path),
        "metadata": meta,
        "markdown": text,
        "handling": handling,
    }


def read_handling(root: Path, agent_id: str, message_id: str) -> dict[str, Any]:
    message_id = _validate_message_id(message_id)
    path = _handled_path(Path(root), agent_id, message_id)
    if not inbox.exists(path):
        return {"handled": False, "state": "unhandled", "reason": ""}
    try:
        record = json.loads(inbox.text(path))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MailProblem(
            "mail_handled_record_invalid",
            f"Mail handled 记录无法读取：{path}",
            {"path": str(path), "cause": str(exc)},
        ) from exc
    if (
        not isinstance(record, dict)
        or record.get("schema") != HANDLED_SCHEMA
        or record.get("message_id") != message_id
        or record.get("state") not in {"handled", "replied", "incorporated"}
    ):
        raise MailProblem(
            "mail_handled_record_invalid",
            f"Mail handled 记录内容无效：{path}",
            {"path": str(path), "message_id": message_id},
        )
    return {
        "handled": True,
        "state": str(record["state"]),
        "reason": str(record.get("reason") or ""),
        "handled_at": str(record.get("handled_at") or ""),
    }


def mark_mail_handled(
    root: Path,
    agent_id: str,
    message_id: str,
    *,
    state: str = "handled",
    reason: str = "",
) -> dict[str, Any]:
    """Record minimal handling metadata without modifying immutable Mail."""
    message_id = _validate_message_id(message_id)
    if state not in {"handled", "replied", "incorporated"}:
        raise MailProblem(
            "mail_handled_state_invalid",
            "handled state 必须是 handled、replied 或 incorporated。",
            {"state": state},
        )
    original = read_mail(root, agent_id, message_id)
    metadata = original.get("metadata") or {}
    prior = original.get("handling") or {}
    if prior.get("error"):
        raise MailProblem(
            str((prior.get("error") or {}).get("code") or "mail_handled_record_invalid"),
            str((prior.get("error") or {}).get("detail") or "Mail handling 记录无效。"),
            {"agent_id": agent_id, "message_id": message_id},
        )
    if metadata.get("recipient_agent_id") != agent_id:
        raise MailProblem(
            "mail_handled_recipient_mismatch",
            "只能标记当前 Agent 收件箱中的 Mail。",
            {"agent_id": agent_id, "message_id": message_id},
        )
    path = _handled_path(Path(root), agent_id, message_id)
    previous = prior or {"handled": False, "state": "unhandled"}
    if previous.get("handled"):
        previous_state = str(previous.get("state") or "")
        if previous_state == state or (
            previous_state in {"replied", "incorporated"} and state == "handled"
        ):
            return {
                "schema": HANDLED_SCHEMA,
                "message_id": message_id,
                "path": str(path),
                "created": False,
                **previous,
            }
        if previous_state != "handled":
            raise MailProblem(
                "mail_handled_transition_conflict",
                "Mail 已进入另一种终态，不能改写处理结果。",
                {"message_id": message_id, "existing_state": previous_state, "requested_state": state},
            )
    record = {
        "schema": HANDLED_SCHEMA,
        "message_id": message_id,
        "state": state,
        "reason": _clean_single_line(reason, label="handled reason", max_chars=240),
        "handled_at": utc_now_iso(),
    }
    encoded = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    if previous.get("handled"):
        _atomic_replace(path, encoded)
        created = False
    else:
        created = _atomic_create(path, encoded)
    current = read_handling(root, agent_id, message_id)
    return {
        "schema": HANDLED_SCHEMA,
        "message_id": message_id,
        "path": str(path),
        "created": created,
        **current,
    }
