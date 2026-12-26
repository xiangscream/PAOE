"""把一封来信的三种名称接起来，只读，不代收件人标记已读。

调用者给的可能是原信编号、旧文件名或历史别名。先定位实际文件，
再按原信声明的 ID 找 Notice。旧信没有声明时用原文件名保留来源。
这个区别决定了换过工位名后，处理回执还能不能找到原来的那封信。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import paos_inbox as inbox
from paos_attention_home import AttentionServiceProblem
from paos_home import normalize_home_ref
from paos_mail import MAIL_ID_RE, mail_metadata, parse_mail_frontmatter
from paos_notice import NoticeProblem, input_identity, notice_id_for, read_notice


def _mail_item_source_ref(item: dict[str, Any]) -> str:
    declared = str(item.get("declared_message_id") or "").strip()
    if declared and MAIL_ID_RE.fullmatch(declared):
        return declared
    filename = str(item.get("filename") or "").strip()
    if not filename:
        raise AttentionServiceProblem(
            "attention_mail_source_unmapped",
            "Mail 条目缺少可用于稳定 alias 的 filename。",
            {"item": item},
        )
    return f"legacy-mail-file:{filename}"


def _mail_lookup_token(value: str) -> str:
    """Normalize the legacy filename form used by archive/history callers."""
    text = str(value or "").strip()
    if (
        text
        and not text.startswith("legacy-mail-file:")
        and not MAIL_ID_RE.fullmatch(text)
        and text.endswith(".md")
    ):
        return text[:-3]
    return text


def _rooter_mail_item(home_path: Path, lookup: str) -> tuple[Path, str]:
    """Resolve a Rooter mailbox file by full filename or filename stem."""
    raw = str(lookup or "").strip()
    if not raw or Path(raw.replace("\\", "/")).name != raw:
        raise AttentionServiceProblem(
            "attention_mail_missing",
            "Rooter mailbox 中没有该 Mail。",
            {"message_id": raw, "path": str(Path(home_path) / "mailbox")},
        )
    mailbox = Path(home_path) / "mailbox"
    candidates = [mailbox / raw, mailbox / f"{raw}.md"]
    for path in candidates:
        if inbox.exists(path):
            return path, path.stem
    raise AttentionServiceProblem(
        "attention_mail_missing",
        "Rooter mailbox 中没有该 Mail。",
        {
            "message_id": raw,
            "paths": [str(path) for path in candidates],
        },
    )


def _history_mail_lookup(home_path: Path, lookup: str) -> str:
    """Resolve full filename or stem against the archived mailbox."""
    raw = str(lookup or "").strip()
    mailbox = Path(home_path) / "mailbox"
    if raw and raw.lower().endswith(".md") and inbox.exists(mailbox / raw):
        return Path(raw).stem
    if raw and inbox.exists(mailbox / f"{raw}.md"):
        return raw
    return _mail_lookup_token(raw)


def _mail_archive_id(item: dict[str, Any]) -> str:
    """Use the declared ID, or the original filename stem for legacy Mail."""
    declared = str(item.get("declared_message_id") or "").strip()
    if declared and MAIL_ID_RE.fullmatch(declared):
        return declared
    filename = str(item.get("filename") or "").strip()
    if not filename:
        raise AttentionServiceProblem(
            "attention_mail_source_unmapped",
            "Mail 条目缺少可用于归档的 filename。",
            {"item": item},
        )
    return Path(filename).stem


def _find_mail_item(
    *,
    root: Path,
    agent_id: str,
    lookup: str,
) -> dict[str, Any]:
    lookup = str(lookup or "").strip()
    for item in mail_metadata(root, agent_id):
        candidates = {
            str(item.get("message_id") or ""),
            str(item.get("declared_message_id") or ""),
            str(item.get("filename") or ""),
            Path(str(item.get("filename") or "")).stem,
            _mail_item_source_ref(item),
        }
        if lookup in candidates:
            return item
    raise AttentionServiceProblem(
        "attention_mail_missing",
        "目标 Mail 不在该 Home mailbox 中。",
        {"agent_id": agent_id, "lookup": lookup},
    )


def _read_mail_item_file(
    item: dict[str, Any], *, agent_id: str,
    recipient_aliases: set[str] | None = None,
) -> dict[str, Any]:
    path = Path(str(item.get("path") or ""))
    try:
        text = inbox.text(path)
    except (OSError, UnicodeError) as exc:
        raise AttentionServiceProblem(
            "attention_mail_unreadable",
            f"Mail 原件无法读取：{path}",
            {"agent_id": agent_id, "path": str(path)},
        ) from exc
    meta = parse_mail_frontmatter(text)
    recipient = str(meta.get("recipient_agent_id") or "").strip()
    accepted = set(recipient_aliases or ())
    accepted.add(agent_id)
    if recipient and recipient not in accepted:
        raise AttentionServiceProblem(
            "attention_mail_recipient_mismatch",
            "Mail frontmatter recipient 与目标 Home 不一致。",
            {
                "agent_id": agent_id,
                "recipient_agent_id": recipient,
                "path": str(path),
            },
        )
    return {
        "schema": "paos-workstation-mail-read/v1",
        "agent_id": agent_id,
        "message_id": str(item.get("message_id") or path.stem),
        "path": str(path),
        "metadata": meta,
        "markdown": text,
    }

def _mail_notice_id(
    *,
    home_ref: dict[str, Any],
    source_ref: str,
) -> str:
    ref = normalize_home_ref(home_ref)
    return notice_id_for(
        input_identity(
            home_kind=ref["home_kind"],
            home_id=ref["home_id"],
            project_id=ref["project_id"],
            source_kind="mail",
            source_ref=source_ref,
        )
    )


def _read_mail_notice(
    *, home_ref: dict[str, Any], source_ref: str,
    aliases: set[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Read the current Notice, then the unique historical Home alias in place."""
    ref = normalize_home_ref(home_ref)
    candidates = [str(ref["home_id"])]
    candidates.extend(sorted(alias for alias in (aliases or set())
                             if alias and alias != ref["home_id"]))
    last: NoticeProblem | None = None
    for home_id in candidates:
        notice_id = _mail_notice_id(
            home_ref={**ref, "home_id": home_id}, source_ref=source_ref)
        try:
            return notice_id, read_notice(Path(ref["home_path"]), notice_id)
        except NoticeProblem as problem:
            if problem.code != "notice_missing":
                raise
            last = problem
    if last is not None:
        raise last
    raise AttentionServiceProblem(
        "notice_missing", "Mail 对应的 Notice 不存在。",
        {"home_id": ref["home_id"], "source_ref": source_ref})

def read_rooter_input(home: dict[str, Any], message_id: str, aliases: set[str]) -> dict[str, Any]:
    """Read the registered Rooter inbox and its matching Notice without marking it read."""
    path, stem = _rooter_mail_item(Path(home["home_path"]), message_id)
    mail = _read_mail_item_file({"path": path}, agent_id=home["home_id"], recipient_aliases=aliases)
    declared = str(mail["metadata"].get("message_id") or "").strip()
    source = declared if MAIL_ID_RE.fullmatch(declared) else "rooter-mail-file:" + path.name
    notice_id, notice = _read_mail_notice(home_ref=home, source_ref=source, aliases=aliases)
    return {**mail, "message_id": declared or stem, "home": home, "notice": notice,
            "handling": mail_handling(notice, notice_id, source)}


def mail_handling(notice: dict[str, Any], notice_id: str, source_ref: str) -> dict[str, Any]:
    """项目工位和 Rooter 按同一份 Notice 展示办结情况，不从已读推断。"""
    return {
        "handled": notice["state"] == "handled",
        "state": notice["state"],
        "reason": notice["resolution"],
        "handled_at": notice["handled_at"],
        "action_ref": notice["action_ref"],
        "notice_id": notice_id,
        "source": "notice",
        "source_ref": source_ref,
    }


def mail_row(item: dict[str, Any], by_source: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """列表只认对应通知的处理状态。未配对的原信留在未办总数里。"""
    try:
        source = _mail_item_source_ref(item)
    except AttentionServiceProblem as problem:
        return {**item, "input_state": "unmapped", "mapping_error": problem.code,
                "recovery": "保留原件；通过转换 manifest 修复稳定 source mapping 后再处理。"}
    notice = by_source.get(source)
    if notice is None:
        return {**item, "source_ref": source, "notice_id": "", "input_state": "unmapped", "resolution": "",
                "action_ref": "", "mapping_error": "attention_notice_missing_for_mail",
                "recovery": "原件仍在 mailbox；按同一 migration manifest 补 Notice mapping，"
                            "不得回退 legacy .handled 作为第二权威。"}
    return {**item, "source_ref": source, "notice_id": notice["notice_id"], "input_state": notice["state"],
            "resolution": notice["resolution"], "action_ref": notice["action_ref"]}
