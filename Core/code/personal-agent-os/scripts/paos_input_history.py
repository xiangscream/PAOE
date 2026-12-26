"""把已读且已办的输入转入指定历史批次，保留原号追溯能力。

两种工位的业务条件相同，但原件位置不同。项目按登记的收件人核验，
Rooter 可以保有原收件人不同的本地参考件，此时必须匹配自己的 Notice。
两个入口分别收集来源，随后走同一套检查、搬运、回执和回读逻辑。

这不是普通清信。这里显式保留历史文件；日常处置走 paos_input_cleanup。
调用者必须区分“已归档”和“业务已完成”，本模块不改变 TODO。
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Iterable

import paos_inbox as inbox
from paos_attention_home import AttentionServiceProblem
from paos_home import normalize_home_ref
from paos_mail import (
    MAIL_ID_RE, MailProblem, mail_archive_files, parse_mail_frontmatter,
    read_mail, read_mail_archive_home, record_mail_archive_home,
)
from paos_mail_lookup import (
    _find_mail_item, _history_mail_lookup, _mail_archive_id, _mail_item_source_ref,
    _mail_lookup_token, _mail_notice_id, _read_mail_item_file, _read_mail_notice,
    _rooter_mail_item,
)
from paos_notice import NoticeProblem, list_notices, notice_archive_files, read_notice


def _external_batch(boundary: Path, value: str | Path, *, rooter: bool) -> Path:
    """归档应退出当前阅读面。检查时不创建目录，失败时原件仍在原处。"""
    raw = str(value or "").strip()
    if not raw:
        raise AttentionServiceProblem(
            "attention_history_root_required",
            "必须显式指定库外的历史批次目录。" if rooter else "必须显式指定项目库外的历史批次目录。",
        )
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise AttentionServiceProblem(
            "attention_history_root_not_absolute", "历史批次目录必须是绝对路径。",
            {"history_root": raw},
        )
    batch = candidate.resolve()
    if batch.is_relative_to(boundary):
        if rooter:
            raise AttentionServiceProblem(
                "attention_history_root_inside_home", "历史批次目录不能位于当前 Home 内。",
                {"history_root": str(batch), "home_path": str(boundary)},
            )
        raise AttentionServiceProblem(
            "attention_history_root_inside_project", "历史批次目录不能位于当前项目库内；请显式指定库外批次。",
            {"history_root": str(batch), "project_root": str(boundary)},
        )
    return batch


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(_archive_bytes(path)).hexdigest()


def _archive_bytes(path: Path) -> bytes:
    from paos_notice import export_input
    return export_input(path, inbox.read(path)[0])


def _archive_path(source: Path, boundary: Path, home_id: str, *, rooter: bool) -> Path:
    """保留两种回执的相对路径。项目从库根起算，Rooter 从自身工位起算。"""
    details = {"agent_id": home_id, "path": str(source)}
    try:
        relative = source.resolve().relative_to(boundary)
    except ValueError as exc:
        if rooter:
            raise AttentionServiceProblem(
                "attention_history_source_outside_home", "待归档文件不在当前 Home 内；拒绝移动。", details,
            ) from exc
        raise AttentionServiceProblem(
            "attention_history_source_outside_project", "待归档文件不在当前项目库内；拒绝移动。", details,
        ) from exc
    if rooter:
        if relative.parts[:1] not in {("mailbox",), ("notices",)}:
            raise AttentionServiceProblem(
                "attention_history_source_outside_home", "Rooter 只能归档自身 mailbox/notices 文件。", details,
            )
    elif relative.parts[:2] != ("Workstations", home_id):
        raise AttentionServiceProblem(
            "attention_history_source_outside_home", "只能归档当前 Home 的 Mail/Notice 文件。", details,
        )
    return relative


def _copy_state(source: Path, destination: Path) -> str:
    """重入时同时看两端。只有两端内容一致才允许清掉原件。"""
    if not inbox.exists(source):
        if destination.is_file():
            return "already_moved"
        raise AttentionServiceProblem(
            "attention_history_source_missing", "待归档原件与历史副本都不存在。",
            {"source": str(source), "destination": str(destination)},
        )
    if not destination.is_file():
        return "move"
    if _file_sha256(source) != _file_sha256(destination):
        raise AttentionServiceProblem(
            "attention_history_conflict", "历史批次中已有同路径但内容不同的文件；拒绝覆盖。",
            {"source": str(source), "destination": str(destination)},
        )
    return "cleanup_verified_copy"


@dataclass(frozen=True)
class _ArchiveBatch:
    """一次调用共用的位置。仅在内存中，不能据此重新推断工位身份。

    项目员工的目标包含 Workstations/<工位>，Rooter 的项目根为空。
    这里统一算出回执使用的相对路径和真正落盘的目标，避免两者混用。
    """

    boundary: Path
    destination: Path
    home_id: str
    rooter: bool

    @property
    def home(self) -> Path:
        if self.rooter:
            return self.boundary
        return self.boundary / "Workstations" / self.home_id

    def plan(self, sources: Iterable[Path]) -> list[dict[str, Any]]:
        """先查完整组，再开始移动，避免末项冲突时前面的信已消失。"""
        folder = self.destination
        if self.rooter:
            folder = folder / "Workstations" / self.home_id
        planned = []
        for source in sources:
            relative = _archive_path(source, self.boundary, self.home_id, rooter=self.rooter)
            target = folder / relative
            planned.append({
                "source": source, "destination": target,
                "relative_path": str(relative), "state": _copy_state(source, target),
            })
        return planned


def _move_history_file(source: Path, destination: Path) -> str:
    """先验证可回读的历史件，再移除收件事实。SQLite 地址需要导出正文。"""
    source_sha = _file_sha256(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if not destination.is_file() or _file_sha256(destination) != source_sha:
            raise AttentionServiceProblem(
                "attention_history_conflict",
                "历史批次目标在移动前发生冲突；未删除源文件。",
                {"source": str(source), "destination": str(destination)},
            )
    else:
        temporary = destination.with_name(
            f".{destination.name}.part-{uuid.uuid4().hex}"
        )
        try:
            if inbox.address(source):
                temporary.write_bytes(_archive_bytes(source))
            else:
                shutil.copy2(source, temporary)
            if _file_sha256(temporary) != source_sha:
                raise AttentionServiceProblem(
                    "attention_history_copy_mismatch",
                    "历史副本校验失败；未删除源文件。",
                    {"source": str(source), "destination": str(destination)},
                )
            os.replace(temporary, destination)
        finally:
            if temporary.exists():
                temporary.unlink()
    try:
        inbox.remove(source)
    except OSError as exc:
        raise AttentionServiceProblem(
            "attention_history_source_unlink_failed",
            "历史副本已落盘但源文件未删除；请按进度现场处理。",
            {
                "source": str(source),
                "destination": str(destination),
                "cause": str(exc),
            },
        ) from exc
    return "moved"


def _execute_archive_plan(
    *,
    planned: list[dict[str, Any]],
    batch: Path,
) -> list[dict[str, str]]:
    """跨文件不承诺整批原子性。失败时给出已移动和仍需处理的清单。"""
    moved: list[dict[str, str]] = []
    for index, item in enumerate(planned):
        try:
            if item["state"] == "already_moved":
                state = "already_moved"
            elif item["state"] == "cleanup_verified_copy":
                inbox.remove(item["source"])
                state = "cleanup_verified_copy"
            else:
                state = _move_history_file(item["source"], item["destination"])
        except AttentionServiceProblem as problem:
            remaining = [
                str(entry["relative_path"]) for entry in planned[index:]
            ]
            raise AttentionServiceProblem(
                problem.code,
                str(problem),
                {
                    **dict(problem.details or {}),
                    "moved": moved,
                    "remaining": remaining,
                    "history_root": str(batch),
                },
            ) from problem
        except OSError as exc:
            remaining = [
                str(entry["relative_path"]) for entry in planned[index:]
            ]
            raise AttentionServiceProblem(
                "attention_history_move_failed",
                "历史归档中断；源文件未以删除掩盖失败。",
                {
                    "failed": planned[index]["relative_path"],
                    "cause": str(exc),
                    "moved": moved,
                    "remaining": remaining,
                    "history_root": str(batch),
                },
            ) from exc
        moved.append(
            {
                "relative_path": item["relative_path"],
                "destination": str(item["destination"]),
                "state": state,
            }
        )
    return moved


def _project_mail(batch: _ArchiveBatch, message_id: str, aliases: set[str] | None) -> tuple[str, str]:
    """按接收工位及已登记的旧别名核对原件，返回真实归档号和可匹配提醒的来源。"""
    item = _find_mail_item(root=batch.boundary, agent_id=batch.home_id, lookup=message_id)
    _read_mail_item_file(item, agent_id=batch.home_id, recipient_aliases=aliases)
    archive_id = _mail_archive_id(item)
    return archive_id, _mail_item_source_ref(item)


def _rooter_mail(home_path: Path, message_id: str) -> tuple[str, str, Path]:
    """保留参考件的原收件人字段。缺失有效编号时，来源按文件名追溯。"""
    mail_path, archive_id = _rooter_mail_item(home_path, message_id)
    try:
        meta = parse_mail_frontmatter(inbox.text(mail_path))
    except (OSError, UnicodeError) as exc:
        raise AttentionServiceProblem(
            "attention_mail_unreadable", "Rooter Mail 无法读取。",
            {"message_id": archive_id, "path": str(mail_path)},
        ) from exc
    declared = str(meta.get("message_id") or "").strip()
    source_ref = (declared if declared and MAIL_ID_RE.fullmatch(declared)
                  else f"rooter-mail-file:{mail_path.name}")
    return archive_id, source_ref, mail_path


def _prior_archive(ref, home_path, archive_id, aliases):
    """原封已移走时只能依靠原号回执。重入必须返回原批次，不能报告新目的地。"""
    prior = read_mail_archive_home(home_path, ref["home_id"], archive_id,
                                   allow_legacy=True, recipient_aliases=aliases)
    if prior is None:
        return None
    return {
        "schema": "paos-history-archive/v1", "home": ref,
        "history_root": str(prior.get("history_root") or ""),
        "message_id": archive_id, "notice_id": "", "state": "already_archived", "files": [],
    }


def _require_handled(notice: dict[str, Any], notice_id: str) -> None:
    """投递、已读、已办是三项独立事实。不能从后两者的任一项推断另一项。"""
    if notice.get("read") is not True:
        raise AttentionServiceProblem(
            "attention_history_unread", "Notice 尚未标记已读，拒绝移出活跃读面。",
            {"notice_id": notice_id},
        )
    if notice.get("state") != "handled":
        raise AttentionServiceProblem(
            "attention_history_unhandled", "Notice 尚未处理完成，拒绝移出活跃读面。",
            {"notice_id": notice_id, "state": notice.get("state")},
        )


def _finish_archive(batch: _ArchiveBatch, ref: dict[str, Any], *, message_id: str,
                    archive_id: str, notice_id: str, notice: dict[str, Any],
                    sources: list[Path]) -> dict[str, Any]:
    """两个入口在这里合流。先验已读及处置，再搬运全组，最后写入原号回执。"""
    _require_handled(notice, notice_id)
    notice_id = notice_id or str(notice.get("notice_id") or "")
    sources.extend(notice_archive_files(Path(ref["home_path"]).resolve(), notice_id))
    if not sources:
        raise AttentionServiceProblem(
            "attention_history_source_missing",
            "没有找到可归档的 Rooter Mail/Notice 原件。" if batch.rooter else "没有找到可归档的 Mail/Notice 原件。",
            {"message_id": message_id, "notice_id": notice_id},
        )
    planned = batch.plan(sources)
    moved = _execute_archive_plan(planned=planned, batch=batch.destination)
    if message_id:
        try:
            record_mail_archive_home(batch.home, batch.home_id, archive_id,
                                     history_root=str(batch.destination), allow_legacy=True)
        except MailProblem as problem:
            # 原件已移出。回执写入失败时，调用者应先按此清单查历史，不能再发信。
            raise AttentionServiceProblem(
                problem.code, str(problem),
                {**dict(problem.details or {}), "moved": moved, "remaining": [],
                 "history_root": str(batch.destination)},
            ) from problem
    return {
        "schema": "paos-history-archive/v1", "home": ref, "history_root": str(batch.destination),
        "message_id": archive_id, "notice_id": notice_id,
        "state": "already_archived" if all(item["state"] == "already_moved" for item in planned) else "archived",
        "files": moved,
    }


def _archive(ref: dict[str, Any], history_root: str | Path, message_id: str,
             notice_id: str, *, rooter: bool, aliases: set[str] | None = None) -> dict[str, Any]:
    """每次只收一项。信件连同 Notice 归档，直接提醒可单独处理。"""
    notice_id = str(notice_id or "").strip()
    if bool(message_id) == bool(notice_id):
        raise AttentionServiceProblem(
            "attention_history_target_required", "必须且只能指定 --message-id 或 --notice-id 之一。",
        )
    home_id = ref["home_id"]
    home_path = Path(ref["home_path"]).resolve()
    boundary = home_path if rooter else Path(ref["project_root"]).resolve()
    destination = _external_batch(boundary, history_root, rooter=rooter)
    batch = _ArchiveBatch(boundary, destination, home_id, rooter)
    sources = []
    archive_id = message_id
    if message_id:
        # 标准编号可直接查回执。旧文件别名需先定位原件，不能误当成另一封信。
        if rooter or not message_id.startswith("legacy-mail-file:"):
            prior = _prior_archive(ref, batch.home, message_id, aliases)
            if prior:
                return prior
        if rooter:
            if message_id.lower().endswith(".md") and Path(message_id).stem != message_id:
                prior = _prior_archive(ref, home_path, Path(message_id).stem, None)
                if prior:
                    return prior
            archive_id, source_ref, mail_path = _rooter_mail(home_path, message_id)
            notice_id = _mail_notice_id(home_ref=ref, source_ref=source_ref)
            try:
                notice = read_notice(home_path, notice_id)
            except NoticeProblem as exc:
                raise AttentionServiceProblem(exc.code, str(exc), exc.details) from exc
            sources.append(mail_path)
            handled = home_path / "mailbox" / ".handled" / f"{archive_id}.json"
            if inbox.exists(handled):
                sources.append(handled)
        else:
            archive_id, source_ref = _project_mail(batch, message_id, aliases)
            # 在实际编号上复核，兼顾旧文件别名及查信期间已完成的归档。
            prior = _prior_archive(ref, batch.home, archive_id, aliases)
            if prior:
                return prior
            notice_id, notice = _read_mail_notice(home_ref=ref, source_ref=source_ref, aliases=aliases)

        if notice.get("source_kind") != "mail" or notice.get("source_ref") != source_ref:
            raise AttentionServiceProblem(
                "attention_history_notice_mismatch",
                "Rooter Mail 对应的 Notice identity 不一致。" if rooter else
                "Mail 对应的 Notice identity 不一致，拒绝归档。",
                {"message_id": archive_id, "source_ref": source_ref},
            )
        if not rooter:
            sources.extend(mail_archive_files(boundary, home_id, archive_id, allow_legacy=True))
    else:
        notice = read_notice(home_path, notice_id)
        if notice.get("source_kind") == "mail":
            raise AttentionServiceProblem(
                "attention_history_mail_requires_message_id",
                "Mail 来源的 Notice 必须用 --message-id 同时归档 Mail 与 Notice。",
                {"notice_id": notice_id},
            )
    return _finish_archive(batch, ref, message_id=message_id, archive_id=archive_id,
                           notice_id=notice_id, notice=notice, sources=sources)


def archive_input(
    *, home_ref: dict[str, Any], history_root: str | Path, message_id: str = "",
    notice_id: str = "", recipient_aliases: set[str] | None = None,
) -> dict[str, Any]:
    """归档项目员工的已办输入。保留原投递登记，重复原号不能再次投递。"""
    ref = normalize_home_ref(home_ref)
    lookup = _mail_lookup_token(str(message_id or "").strip())
    return _archive(ref, history_root, lookup, notice_id, rooter=False, aliases=recipient_aliases)


def archive_rooter_input(
    *, home_ref: dict[str, Any], history_root: str | Path, message_id: str = "", notice_id: str = "",
) -> dict[str, Any]:
    """安装级工位只接受自己的输入。历史布局仍让同一读取命令找得到它。"""
    ref = normalize_home_ref(home_ref)
    if ref.get("home_kind") != "rooter":
        raise AttentionServiceProblem(
            "attention_history_not_rooter_home", "archive_rooter_input 只接受已登记 Rooter Home。",
            {"home_kind": ref.get("home_kind")},
        )
    return _archive(ref, history_root, str(message_id or "").strip(), notice_id, rooter=True)


def read_history_input(
    *,
    history_root: str | Path,
    agent_id: str,
    message_id: str = "",
    notice_id: str = "",
) -> dict[str, Any]:
    """Read moved Mail/Notice by explicit batch root; never edits the batch."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", agent_id):
        raise AttentionServiceProblem("attention_history_home_invalid", "历史工位 ID 无效。")
    message_id = str(message_id or "").strip()
    notice_id = str(notice_id or "").strip()
    if bool(message_id) == bool(notice_id):
        raise AttentionServiceProblem(
            "attention_history_target_required",
            "必须且只能指定 --message-id 或 --notice-id 之一。",
        )
    batch = Path(str(history_root or "")).expanduser()
    if not batch.is_absolute() or not batch.is_dir():
        raise AttentionServiceProblem(
            "attention_history_root_invalid",
            "历史批次目录不存在或不是绝对路径。",
            {"history_root": str(batch)},
        )
    home_path = batch / "Workstations" / agent_id
    if not home_path.is_dir():
        raise AttentionServiceProblem(
            "attention_history_home_missing",
            "历史批次中没有该 Agent 的 Home 路径。",
            {"history_root": str(batch), "agent_id": agent_id},
        )
    result: dict[str, Any] = {
        "schema": "paos-history-read/v1",
        "history_root": str(batch),
        "agent_id": agent_id,
        "home_path": str(home_path),
    }
    if message_id:
        lookup = _history_mail_lookup(home_path, message_id)
        result["mail"] = read_mail(
            batch, agent_id, lookup, allow_legacy=True
        )
        declared = str(
            (result["mail"].get("metadata") or {}).get("message_id") or ""
        ).strip()
        try:
            notice_listing = list_notices(home_path)
        except NoticeProblem:
            notice_listing = {"items": []}
        source_refs = {
            message_id,
            lookup,
            f"{message_id}.md",
            f"{lookup}.md",
            f"legacy-mail-file:{message_id}",
            f"legacy-mail-file:{message_id}.md",
            f"legacy-mail-file:{lookup}",
            f"legacy-mail-file:{lookup}.md",
            f"rooter-mail-file:{message_id}",
            f"rooter-mail-file:{lookup}",
            f"rooter-mail-file:{lookup}.md",
        }
        if declared:
            source_refs.add(declared)
        for item in notice_listing.get("items") or []:
            if (
                item.get("source_kind") == "mail"
                and item.get("source_ref") in source_refs
            ):
                result["notice"] = read_notice(
                    home_path, str(item.get("notice_id") or "")
                )
                break
    else:
        result["notice"] = read_notice(home_path, notice_id)
    if result.get("mail") is not None and result.get("notice") is not None:
        notice = result["notice"]
        result["mail"]["handling"] = {
            "handled": notice.get("state") == "handled",
            "state": str(notice.get("state") or "pending"),
            "reason": str(notice.get("resolution") or ""),
            "handled_at": str(notice.get("handled_at") or ""),
            "action_ref": str(notice.get("action_ref") or ""),
            "notice_id": str(notice.get("notice_id") or ""),
            "source": "notice",
            "source_ref": str(notice.get("source_ref") or ""),
        }
    return result
