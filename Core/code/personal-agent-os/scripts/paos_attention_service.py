"""Compose a read view over Home TODO, Mail/Notice and optional CAT inputs.

This module is an application facade: it calls canonical writers and merges
their results but does not own a parallel status database. Reading multiple
files is best-effort; fingerprint checks make concurrent changes visible.
Native wake and delivery outcomes belong to explicit transport adapters.
"""

from __future__ import annotations

import paos_inbox as inbox
import hashlib
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from paos_installation import (
    load_installation_descriptor,
    resolve_installation_path,
)
from paos_agent_numbers import load_numbers

from paos_cat_activation import (
    CatActivationProblem,
    persist_cat_agent_message,
    verify_cat_exchange_source,
)
from paos_home import (
    HOME_REF_SCHEMA,
    HomeProblem,
    normalize_home_ref,
    project_agent_home,
    rooter_home,
    todo_path,
)
from paos_mail import (
    MAIL_ID_RE,
    MailProblem,
    dispatch_status,
    expected_mail_sha,
    _sha256_text,
    list_mail,
    mail_archive_files,
    parse_mail_frontmatter,
    read_mail,
    read_mail_archive,
    read_mail_archive_home,
    record_mail_archive,
    record_mail_archive_home,
    send_mail,
    _atomic_create,
    _render_mail,
)
from paos_notice import (
    NoticeProblem,
    activation_candidates,
    create_notice,
    handle_notice,
    input_identity,
    list_notices,
    mark_notice_read,
    notice_archive_files,
    organize_notice,
    notice_id_for,
    persist_mail_dispatch_notices,
    read_notice,
    request_notice_activation,
)
from paos_todo import (
    TodoProblem, fingerprint_todo, parse_todo, read_todo,
    render_todo, update_todo_current, write_todo,
    CURRENT_FIELDS, LIST_CURRENT_FIELDS, validate_current_updates,
)
from paos_todo_groups import project_groups
from paos_workstation import locator_like, posix_windows_drive_locator
from paos_home import agent_project_id


ATTENTION_SERVICE_SCHEMA = "paos-attention-service/v1"


def _runtime_root(value: str | Path) -> Path:
    return Path(posix_windows_drive_locator(str(value))).expanduser()


def _assert_home_current(home_ref: dict[str, Any]) -> dict[str, Any]:
    """Home 身份只校验固定工位定位与 paos-todo/v4 schema 标识（frontmatter 级）。

    Current 正文（字段/区段）解析失败不阻断正常 Mail/Notice 读取；
    错误 Current 由 Home 状态视图自身如实呈现（s029 缺换行事故教训）。"""
    ref = normalize_home_ref(home_ref)
    todo_file = todo_path(ref)
    if not todo_file.is_file():
        raise AttentionServiceProblem(
            "attention_home_not_v4",
            "目标 Home 尚未采用 paos-todo/v4（TODO.md 缺失）；拒绝提前写入 V1.3 Notice。",
            {
                "home_kind": ref["home_kind"],
                "home_id": ref["home_id"],
                "todo_path": str(todo_file),
            },
        )
    schema_line = ""
    for raw_line in todo_file.read_bytes()[:4096].splitlines():
        text_line = raw_line.decode("utf-8", "replace").strip()
        if text_line.startswith("schema:"):
            schema_line = text_line.split(":", 1)[1].strip().strip('"')
            break
    if schema_line != "paos-todo/v4":
        raise AttentionServiceProblem(
            "attention_home_not_v4",
            "目标 Home 尚未采用 paos-todo/v4；拒绝提前写入 V1.3 Notice。",
            {
                "home_kind": ref["home_kind"],
                "home_id": ref["home_id"],
                "todo_path": str(todo_file),
                "frontmatter_schema": schema_line or "",
            },
        )
    return ref


def _registry_projects_root(descriptor: dict[str, Any]) -> Path:
    from paos_installation import InstallationProblem, effective_data_root

    try:
        data_root = effective_data_root(descriptor)
    except InstallationProblem as problem:
        raise AttentionServiceProblem(
            problem.code,
            str(problem),
            problem.details,
        ) from problem
    # 真实 ProjectStore 合同：projects_dir = <registry root>/projects，
    # 即 <data_root>/project-registry/projects/<pid>.json。
    root = _runtime_root(data_root) / "project-registry" / "projects"
    if not root.is_dir():
        raise AttentionServiceProblem(
            "attention_projects_registry_missing",
            "登记数据根下没有 Project registry；不创建空 Store。",
            {"path": str(root)},
        )
    return root


def resolve_home_by_registry(agent_id: str, *, installation_file: str | None = None) -> dict[str, Any]:
    """按安装 registry 解析跨 Project 的精确 Home（`<pid>-sxxx` 约定）。

    员工：所属 Project 的 registry JSON → project_agent_home（不改被调 Project）；
    rooter-001：安装描述的 Rooter Home。不猜目录后缀；无精确登记 Home 即报错。
    installation_file：与 CLI `--installation-file` 同一入口的服务参数（env 缺席）。"""
    todo_schema_suffix = ""
    try:
        descriptor = load_installation_descriptor(
            resolve_installation_path(installation_file)
        )
    except Exception as problem:
        raise AttentionServiceProblem(
            "attention_registry_unavailable",
            f"安装 registry 不可用，无法按登记路由 {agent_id}：{problem}",
        ) from problem
    if agent_id == "rooter-001":
        rooter_path = str(descriptor.get("rooter_home") or "").strip()
        if not rooter_path:
            raise AttentionServiceProblem(
                "attention_recipient_home_not_registered",
                "安装描述未登记 Rooter Home。",
                {"recipient": agent_id},
            )
        return rooter_home(home_path=rooter_path, home_id="rooter-001")
    if not agent_id:
        raise AttentionServiceProblem(
            "attention_recipient_home_not_registered",
            "接收者为空，拒绝按目录后缀猜。",
            {"recipient": agent_id},
        )
    try:
        from paos_registry import ProjectRegistry
        installation_path = resolve_installation_path(installation_file)
        registry = ProjectRegistry(installation_path)
    except AttentionServiceProblem:
        raise
    except Exception as problem:
        raise AttentionServiceProblem(
            "attention_registry_unavailable",
            f"安装 registry 不可用，无法按登记路由 {agent_id}：{problem}",
        ) from problem

    # Scan the real current homes first. The same installation-wide number
    # registry is only used to bridge the one historical Home to its S alias;
    # the S registry itself is not a second Project membership table.
    records = [
        registry.read_record(path.stem)
        for path in sorted(_registry_projects_root(descriptor).glob("*.json"))
    ]
    for record in records:
        if agent_id in (record.get("homes") or []):
            return project_agent_home(
                project=registry.read(str(record["id"])), agent_id=agent_id)

    numbers: dict[str, str] | None = None
    try:
        from paos_agent_numbers import NumbersProblem, resolve_numbers_path
        numbers = load_numbers(resolve_numbers_path(None, installation_path, descriptor))
    except NumbersProblem as problem:
        if problem.code != "agent_numbers_not_configured":
            raise AttentionServiceProblem(
                "attention_agent_numbers_invalid",
                f"员工号登记不可用，无法解析历史 Home {agent_id}：{problem}",
                {"recipient": agent_id, "code": problem.code, **problem.details},
            ) from problem
        numbers = None
    except Exception as problem:
        raise AttentionServiceProblem(
            "attention_agent_numbers_invalid",
            f"员工号登记不可用，无法解析历史 Home {agent_id}：{problem}",
            {"recipient": agent_id},
        ) from problem

    if numbers is not None:
        # Pre-migration: the old Home is still the only registered location;
        # an S lookup through the one number registry must return that Home.
        # Post-migration: the old source id resolves to the registered S Home.
        mapped = str(numbers.get(agent_id) or "").strip()
        if mapped:
            for record in records:
                if mapped in (record.get("homes") or []):
                    return project_agent_home(
                        project=registry.read(str(record["id"])), agent_id=mapped)
        if str(agent_id).upper().startswith("S") and str(agent_id)[1:].isdigit():
            if any(
                str(value).upper() == str(agent_id).upper() and key == "rooter-001"
                for key, value in numbers.items()
            ):
                rooter_path = str(descriptor.get("rooter_home") or "").strip()
                if not rooter_path:
                    raise AttentionServiceProblem(
                        "attention_recipient_home_not_registered",
                        "安装描述未登记 Rooter Home。",
                        {"recipient": agent_id},
                    )
                return rooter_home(home_path=rooter_path, home_id="rooter-001")
            candidates = [
                key for key, value in numbers.items()
                if str(value).upper() == str(agent_id).upper()
                and any(key in (record.get("homes") or []) for record in records)
            ]
            if len(candidates) == 1:
                old_home = candidates[0]
                for record in records:
                    if old_home in (record.get("homes") or []):
                        return project_agent_home(
                            project=registry.read(str(record["id"])),
                            agent_id=old_home)
            if len(candidates) > 1:
                raise AttentionServiceProblem(
                    "attention_recipient_home_ambiguous",
                    f"员工号 {agent_id} 在迁移前登记中对应多个 Home，拒绝猜：{candidates}",
                    {"recipient": agent_id, "matches": candidates},
                )

    # Last explicit compatibility path for an old project-style Home that is
    # registered under its own Project but not present in the scan above.
    if "-" in agent_id:
        try:
            from paos_registry import RegistryProblem
            project = registry.read(agent_project_id(agent_id))
            return project_agent_home(project=project, agent_id=agent_id)
        except (HomeProblem, RegistryProblem):
            pass
    raise AttentionServiceProblem(
        "attention_recipient_home_not_registered",
        f"接收者 {agent_id} 不是本安装登记的当前 Home，拒绝按目录后缀猜。",
        {"recipient": agent_id},
    )


def _deliver_external_mail_copy(
    *,
    home_ref: dict[str, Any],
    project: dict[str, Any],
    envelope: dict[str, Any],
    message_id: str,
    request_activation: bool,
    activation_request_id: str,
) -> dict[str, Any]:
    """Write one immutable mail copy + optional Notice into a resolved Home
    outside the invoked Project（跨 Project 员工或 Rooter）。"""
    home_path = Path(str(home_ref["home_path"]))
    recipient_id = str(home_ref["home_id"])
    target_mailbox = home_path / "mailbox"
    mail_path = target_mailbox / f"{message_id}.md"
    from paos_input_cleanup import read_deleted
    if read_deleted(home_path, "mail", message_id):
        return {"recipient": recipient_id, "home_kind": str(home_ref["home_kind"]),
                "project_id": str(home_ref.get("project_id") or ""), "mail_path": str(mail_path),
                "mail_state": "deleted", "notice_id": "", "notice_state": "", "created": False}
    archived = read_mail_archive_home(home_path, recipient_id, message_id)
    if archived is not None:
        return {
            "recipient": recipient_id,
            "home_kind": str(home_ref["home_kind"]),
            "project_id": str(home_ref.get("project_id") or ""),
            "mail_path": str(mail_path),
            "mail_state": "archived",
            "history_root": str(archived.get("history_root") or ""),
            "notice_id": "",
            "notice_state": "",
            "created": False,
        }
    target_mailbox.mkdir(parents=True, exist_ok=True)
    mail_text = _render_mail(
        message_id=message_id,
        project_id=str(project.get("id") or ""),
        recipient_id=recipient_id,
        created_at=str(envelope.get("created_at") or ""),
        sender_kind=str(envelope.get("sender_kind") or ""),
        sender_id=str(envelope.get("sender_id") or ""),
        subject=str(envelope.get("subject") or ""),
        body=str(envelope.get("body") or ""),
        audience=str(envelope.get("audience") or "targeted"),
    )
    # 既有不可变 Mail 合同：复用 paos_mail._atomic_create 一次原子创建；
    # 并发 TOCTOU 不覆写（两个投递同时见到不存在，只有一个 link 实际落盘，
    # 落败者读到既有内容再比对）。同内容同 ID 幂等收束；异内容同 ID 是
    # 真实冲突，直接抛错，不 overwrite 伪装成功。无新锁/框架/fallback。
    mail_created = _atomic_create(mail_path, mail_text)
    mail_state = "delivered"
    if not mail_created:
        existing_text = inbox.text(mail_path)
        if existing_text != mail_text:
            raise AttentionServiceProblem(
                "attention_external_mail_conflict",
                f"跨 Project Mail 副本 {mail_path.name} 已存在且内容不一致，拒绝覆写。",
                {
                    "message_id": message_id,
                    "recipient": recipient_id,
                    "mail_path": str(mail_path),
                },
            )
        # 同 ID 同内容重放：报告已在该 Home 常驻（不是新投递），无重复 Notice。
        mail_state = "already_delivered"
    notice = create_notice(
        home_path=home_path,
        home_kind=str(home_ref["home_kind"]),
        home_id=recipient_id,
        # 归属按既有 Home/source-status 合同：Notice 属于收件人 Home 自己的
        # 项目身份（跨 Project 时是对方 Project，不是发送方），正式
        # source-status 才能按稳定身份命中；原错误归属 Notice 原件保留。
        project_id=str(home_ref.get("project_id") or ""),
        source_kind="mail",
        source_ref=message_id,
        summary=str(envelope.get("subject") or message_id),
        activation_request_id=activation_request_id if request_activation else "",
    )
    return {
        "recipient": recipient_id,
        "home_kind": str(home_ref["home_kind"]),
        "project_id": str(home_ref.get("project_id") or ""),
        "mail_path": str(mail_path),
        "mail_state": mail_state,
        "notice_id": str(notice.get("notice_id") or ""),
        # Real persisted Notice state for this recipient's Home copy (created or
        # pre-existing on idempotent replay); the CLI read face reports it
        # instead of guessing pending from Mail delivery.
        "notice_state": str(notice.get("state") or ""),
        "created": bool(notice.get("created")),
    }


def _same_project_home(
    home_ref: dict[str, Any],
    project: dict[str, Any],
    root: Path,
) -> bool:
    """True only when the resolved Home is exactly this invoked Project's
    `<root>/Workstations/<agent_id>` fixed workstation. Rooter and cross-
    project Homes must take the registry delivery branch."""
    if str(home_ref.get("home_kind") or "") != "project_agent":
        return False
    agent_id = str(home_ref.get("home_id") or "")
    if agent_id and agent_id != str(home_ref.get("home_id") or ""):
        return False
    for item in project.get("sessions") or []:
        if isinstance(item, dict) and str(item.get("id") or "") == agent_id:
            expected = Path(posix_windows_drive_locator(str(root))).expanduser() / "Workstations" / agent_id
            return Path(str(home_ref.get("home_path") or "")).resolve() == expected.resolve()
    return False


class AttentionServiceProblem(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def _map_problem(problem: Exception) -> AttentionServiceProblem:
    code = getattr(problem, "code", "attention_service_error")
    details = getattr(problem, "details", {})
    return AttentionServiceProblem(str(code), str(problem), dict(details or {}))


def _stable_initial_activation_request_id(
    *,
    source_kind: str,
    source_ref: str,
    targets: Iterable[str],
) -> str:
    target_text = "\0".join(sorted(str(value) for value in targets))
    digest = hashlib.sha256(
        f"{source_kind}\0{source_ref}\0{target_text}".encode("utf-8")
    ).hexdigest()[:32]
    return f"activation-initial-{digest}"


def new_activation_request_id() -> str:
    return f"activation-{uuid.uuid4().hex}"


def resolve_project_home(
    *,
    project: dict[str, Any],
    agent_id: str,
    root_override: str = "",
    require_existing: bool = True,
    require_todo_current: bool = True,
) -> dict[str, Any]:
    """定位真实登记 Home。旧 TODO 有效性只属于读/路由合同；TODO 恢复写口
    （todo-write）以当前登记 Home 身份为前置，新载荷的 v3 合同由
    write_home_todo 自行校验，不要求旧文件先完好（恢复死锁收口）。"""
    try:
        home_ref = project_agent_home(
            project=project,
            agent_id=agent_id,
            root_override=root_override,
            require_existing=require_existing,
        )
        return _assert_home_current(home_ref) if require_todo_current else home_ref
    except HomeProblem as problem:
        raise _map_problem(problem) from problem


def resolve_rooter_home(
    *,
    home_path: str | Path,
    home_id: str = "rooter-001",
    require_existing: bool = True,
    require_todo_current: bool = True,
) -> dict[str, Any]:
    try:
        home_ref = rooter_home(
            home_path=home_path,
            home_id=home_id,
            require_existing=require_existing,
        )
        return _assert_home_current(home_ref) if require_todo_current else home_ref
    except HomeProblem as problem:
        raise _map_problem(problem) from problem



HOME_READ_MODEL_SCHEMA = "paos-home-read/v1"


def _home_read_iso_from_mtime(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    except (OSError, OverflowError, ValueError):
        return None


def _home_read_todo_fingerprint(path: Path) -> str | None:
    try:
        return fingerprint_todo(path)
    except (OSError, ValueError):
        return None


def _home_read_notice_tree(path: Path, *, collect: dict[str, bytes] | None = None, fingerprint_only: bool = False) -> dict[str, Any]:
    directory = Path(path)
    snapshot = inbox.notice_snapshot(directory.parent)
    if snapshot is not None:
        digest = hashlib.sha256()
        latest = None
        for key, (raw, timestamp) in snapshot.items():
            digest.update(key.encode() + b"\0" + raw + b"\0")
            if collect is not None:
                collect[key] = raw
            latest = max(latest or 0, timestamp)
        return {"available": True, "status_basis": "recipient_store",
                "path": str(inbox.database(directory.parent)), "file_count": len(snapshot),
                "fingerprint_sha256": digest.hexdigest(), "error": None,
                "filesystem_updated_at": datetime.fromtimestamp(latest / 1e9, tz=timezone.utc).isoformat()
                if latest else None}
    if not directory.is_dir():
        return {
            "available": False,
            "status_basis": "not_registered",
            "path": str(directory),
            "fingerprint_sha256": None,
            "file_count": 0,
            "filesystem_updated_at": None,
            "error": None,
        }
    digest = hashlib.sha256()
    file_count = 0
    latest_mtime: float | None = None
    try:
        # One scandir walk; the tree is fully observed twice (before/after).
        # Directory links are not followed, but the file predicate keeps the
        # original Path.is_file() follow behavior so linked ordinary files in
        # the registered tree remain in scope.
        paths: list[Path] = []
        stack = [directory]
        while stack:
            current = stack.pop()
            with os.scandir(current) as iterator:
                for entry in iterator:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
                    elif entry.is_file():
                        paths.append(Path(entry.path))
        ordered = sorted(paths, key=lambda item: item.relative_to(directory).as_posix())

        def read_chunk(chunk: list[Path]) -> list[tuple[bytes, float | None]]:
            result: list[tuple[bytes, float | None]] = []
            for item in chunk:
                raw = item.read_bytes()
                if fingerprint_only:
                    result.append((raw, None))
                    continue
                try:
                    mtime = item.stat().st_mtime
                except OSError:
                    mtime = None
                result.append((raw, mtime))
            return result

        workers = 64
        size = max(1, (len(ordered) + workers - 1) // workers)
        chunks = [ordered[index:index + size] for index in range(0, len(ordered), size)]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            observed = [item for part in pool.map(read_chunk, chunks) for item in part]
        for item, (raw, mtime) in zip(ordered, observed):
            relative = item.relative_to(directory).as_posix()
            if collect is not None:
                collect[relative] = raw
            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")
            digest.update(raw)
            digest.update(b"\0")
            file_count += 1
            if mtime is not None and (latest_mtime is None or mtime > latest_mtime):
                latest_mtime = mtime
    except (OSError, ValueError) as exc:
        return {
            "available": False,
            "status_basis": "read_error",
            "path": str(directory),
            "fingerprint_sha256": None,
            "file_count": file_count,
            "filesystem_updated_at": None,
            "error": type(exc).__name__,
        }
    return {
        "available": True,
        "status_basis": "raw_bytes_tree",
        "path": str(directory),
        "fingerprint_sha256": digest.hexdigest(),
        "file_count": file_count,
        "filesystem_updated_at": (
            datetime.fromtimestamp(latest_mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z")
            if latest_mtime is not None
            else None
        ),
        "error": None,
    }


def _home_read_notice_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "notice_id": item.get("notice_id"),
        "source_kind": item.get("source_kind"),
        "source_ref": item.get("source_ref"),
        "summary": item.get("summary"),
        "state": item.get("state"),
        "read": item.get("read"),
        "read_at": item.get("read_at"),
        "handled": item.get("handled"),
        "handled_at": item.get("handled_at"),
        "activation_request_id": item.get("activation_request_id"),
        "path": item.get("path"),
    }


def _home_read_consistency(
    before_todo: str | None,
    after_todo: str | None,
    before_notices: dict[str, Any],
    after_notices: dict[str, Any],
) -> str:
    if (
        before_todo is not None
        and after_todo is not None
        and before_todo != after_todo
    ):
        return "changed_during_read"
    before_notice_fp = before_notices.get("fingerprint_sha256")
    after_notice_fp = after_notices.get("fingerprint_sha256")
    if (
        before_notice_fp is not None
        and after_notice_fp is not None
        and before_notice_fp != after_notice_fp
    ):
        return "changed_during_read"
    if (
        before_notices.get("status_basis") == "read_error"
        or after_notices.get("status_basis") == "read_error"
    ):
        return "source_fingerprint_unknown"
    if before_todo is None or after_todo is None:
        return "source_fingerprint_unknown"
    return "best_effort_multi_file"


def read_home_state(home_ref: dict[str, Any]) -> dict[str, Any]:
    """Assemble a read view, reporting torn multi-file reads instead of lying.

    A single filesystem does not give atomic snapshots across TODO + Notice
    files. Read before/after fingerprints and return the consistency basis.
    This is not a lock and should not be presented as a transaction.
    """
    try:
        ref = normalize_home_ref(home_ref)
        todo_file = todo_path(ref)
        notices_dir = Path(ref["home_path"]) / "notices"
        todo_before = _home_read_todo_fingerprint(todo_file)
        blobs: dict[str, bytes] = {}
        notice_paths: list[Path] = []
        notices_before = _home_read_notice_tree(notices_dir, collect=blobs)
        todo = read_todo(todo_file)
        notices = list_notices(Path(ref["home_path"]), blobs=blobs)
        todo_after = _home_read_todo_fingerprint(todo_file)
        notices_after = _home_read_notice_tree(notices_dir, fingerprint_only=True)
        before_fp = notices_before.get("fingerprint_sha256")
        after_fp = notices_after.get("fingerprint_sha256")
        if before_fp is not None and after_fp is not None and before_fp == after_fp:
            # Unchanged bytes: keep the first observation's complete fields
            # (filesystem timestamp, file count) instead of the lean pass.
            notices_after = notices_before
    except (HomeProblem, TodoProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem

    todo["groups"] = project_groups(todo.get("tasks") or [])
    current = dict(todo.get("current") or {})
    notice_items = list(notices.get("items") or [])
    read_pending = [
        _home_read_notice_row(item)
        for item in notice_items
        if item.get("state") == "pending" and bool(item.get("read"))
    ]
    unread_pending = [
        _home_read_notice_row(item)
        for item in notice_items
        if item.get("state") == "pending" and not bool(item.get("read"))
    ]
    handled_unread = [
        _home_read_notice_row(item)
        for item in notice_items
        if item.get("state") == "handled" and not bool(item.get("read"))
    ]
    observed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    todo_updated_at = str(current.get("updated_at") or "").strip() or None
    read_model = {
        "schema": HOME_READ_MODEL_SCHEMA,
        "observed_at": observed_at,
        "home": ref,
        "current": current,
        "tasks": list(todo.get("tasks") or []),
        "sources": {
            "todo": {
                "path": str(todo_file),
                "version": str(todo.get("schema") or "unknown"),
                "fingerprint_sha256": todo_after,
                "semantic_updated_at": todo_updated_at,
                "semantic_updated_at_basis": (
                    "current.updated_at" if todo_updated_at else "unknown"
                ),
                "filesystem_updated_at": _home_read_iso_from_mtime(todo_file),
                "available": True,
            },
            "notices": {
                **notices_after,
                "version": "paos-notice/v1",
                "semantic_updated_at": None,
                "semantic_updated_at_basis": "unknown",
            },
        },
        "reachability": {
            "home": "readable",
            "todo": "readable",
            "notices": "readable" if notices_after.get("available") else "missing_or_unreadable",
            "mailbox": "not_read",
        },
        "filter_scope": {
            "home": "exact resolved Home only",
            "todo": "exact Home/TODO.md only",
            "notices": "Home/notices tree; semantic items are Notice files and recognized read/handled/activation/organization sidecars; unknown files are not parsed",
            "mailbox": "not scanned by this read model",
            "history": "not scanned by this read model",
            "project_store": "not scanned by this local read model",
        },
        "consistency": _home_read_consistency(
            todo_before,
            todo_after,
            notices_before,
            notices_after,
        ),
        "recovery": {
            "counts": {
                "unread_pending": len(unread_pending),
                "read_pending": len(read_pending),
                "handled_unread": len(handled_unread),
            },
            "unread_pending": unread_pending,
            "read_pending": read_pending,
            "handled_unread": handled_unread,
        },
    }
    return {
        "schema": ATTENTION_SERVICE_SCHEMA,
        "home": ref,
        "todo": todo,
        "notices": notices,
        "read_model": read_model,
    }


def list_home_notices(home_ref: dict[str, Any]) -> dict[str, Any]:
    try:
        ref = normalize_home_ref(home_ref)
        notices = list_notices(Path(ref["home_path"]))
    except (HomeProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": ATTENTION_SERVICE_SCHEMA,
        "home": ref,
        "notices": notices,
    }


def write_home_todo(
    *,
    home_ref: dict[str, Any],
    text: str,
    expected_fingerprint: str | None = None,
    closeout_data=None,
    installation_file=None,
) -> dict[str, Any]:
    """Validate identity before atomically replacing the Home owner's TODO v4."""
    try:
        ref = normalize_home_ref(home_ref)
        candidate = parse_todo(text)
    except (HomeProblem, TodoProblem) as problem:
        raise _map_problem(problem) from problem

    if (
        candidate.get("home_kind") != ref["home_kind"]
        or candidate.get("home_id") != ref["home_id"]
    ):
        raise AttentionServiceProblem(
            "attention_todo_home_mismatch",
            "TODO v4 Home identity 与目标 Home 不一致；原文件未修改。",
            {
                "target_home": ref,
                "todo_home_kind": candidate.get("home_kind"),
                "todo_home_id": candidate.get("home_id"),
            },
        )
    if (
        ref["home_kind"] == "project_agent"
        and candidate.get("project_id") != ref["project_id"]
    ):
        raise AttentionServiceProblem(
            "attention_todo_project_mismatch",
            "TODO v4 project_id 与目标 Home 不一致；原文件未修改。",
            {
                "target_project_id": ref["project_id"],
                "todo_project_id": candidate.get("project_id"),
            },
        )

    # A full write saves the original Markdown bytes. Verify that our renderer
    # could still represent every managed fact (including Pinned) before publish.
    current = candidate["current"]
    try:
        normalized = render_todo(
            home_kind=candidate["home_kind"], home_id=candidate["home_id"],
            project_id=candidate["project_id"], pinned=candidate["pinned"],
            objective=current["objective"], doing=current["doing"], next_action=current["next_action"],
            waiting=current.get("waiting", ""), inflight=current.get("inflight", ""),
            context_refs=current.get("context_refs", []),
            result_refs=current.get("result_refs", []),
            updated_at=current.get("updated_at", ""), tasks=candidate["tasks"],
        )
        roundtrip = parse_todo(normalized)
    except TodoProblem as problem:
        raise _map_problem(problem) from problem
    for field in ("home_kind", "home_id", "project_id", "pinned", "current", "tasks"):
        if candidate[field] != roundtrip[field]:
            raise AttentionServiceProblem(
                "attention_todo_write_unrenderable",
                f"TODO 字段 {field} 无法往返渲染；原文件未修改。",
                {"todo_path": str(todo_path(ref))},
            )
    path = todo_path(ref)
    try:
        hints = write_todo(path, text, expected_fingerprint=expected_fingerprint,
                           closeout_data=closeout_data, start_home=ref if closeout_data is not None else None,
                           installation_file=installation_file)
        todo = read_todo(path)
    except TodoProblem as problem:
        raise _map_problem(problem) from problem
    return {"schema": ATTENTION_SERVICE_SCHEMA, "home": ref, "todo": todo,
            "written_sha_tier": "semantic", **hints}


# Current is only short-lived responsibility; long requirements live in Pinned
# or in the one authoritative project alignment document.
TODO_CURRENT_FIELDS = tuple(CURRENT_FIELDS)
TODO_LIST_FIELDS = LIST_CURRENT_FIELDS


def update_home_todo_fields(
    *, home_ref: dict[str, Any], updates: dict[str, Any],
    expected_fingerprint: str | None = None, dry_run: bool = False,
) -> dict[str, Any]:
    if not updates or set(updates) - set(TODO_CURRENT_FIELDS):
        raise AttentionServiceProblem("attention_todo_update_unknown_field",
            "只能更新 Current 中明确支持的短期责任字段。",
            {"valid_fields": list(TODO_CURRENT_FIELDS)})
    try:
        ref = normalize_home_ref(home_ref)
        path = todo_path(ref)
        existing = read_todo(path)
    except (HomeProblem, TodoProblem) as problem:
        raise _map_problem(problem) from problem
    if existing["home_kind"] != ref["home_kind"] or existing["home_id"] != ref["home_id"] or (
        ref["home_kind"] == "project_agent" and existing["project_id"] != ref["project_id"]
    ):
        raise AttentionServiceProblem("attention_todo_home_mismatch", "TODO 工位身份不匹配；不写盘。")
    # The takeover path calls dry_run before marking a Notice read. Validate
    # submitted values here, not after the potentially irreversible mark-read.
    try:
        validate_current_updates(updates)
    except TodoProblem as problem:
        raise _map_problem(problem) from problem
    if dry_run:
        return {"schema": ATTENTION_SERVICE_SCHEMA, "home": ref,
                "current": existing["current"], "tasks_count": len(existing["tasks"]),
                "todo_path": str(path), "dry_run": True}
    try:
        update_todo_current(path, updates, expected_fingerprint=expected_fingerprint)
        actual = read_todo(path)
    except TodoProblem as problem:
        raise _map_problem(problem) from problem
    return {"schema": ATTENTION_SERVICE_SCHEMA, "home": ref,
            "current": actual["current"], "tasks_count": len(actual["tasks"]),
            "todo_path": str(path)}


def _source_home_aliases(ref, installation_file=None):
    """Only aliases that resolve to this same registered Home may locate old inputs."""
    legacy_ids: list[str] = []
    if str(ref["home_id"]).upper().startswith("S"):
        try:
            from paos_agent_numbers import NumbersProblem, resolve_numbers_path
            numbers = load_numbers(resolve_numbers_path(
                None, resolve_installation_path(installation_file)))
        except NumbersProblem as numbers_problem:
            raise AttentionServiceProblem(
                "attention_agent_numbers_invalid",
                f"员工号登记不可用，无法回查历史 Notice：{numbers_problem}",
                {"home_id": ref["home_id"], "code": numbers_problem.code},
            ) from numbers_problem
        legacy_ids = sorted(
            key for key, value in numbers.items()
            if value.upper() == str(ref["home_id"]).upper()
            and key != ref["home_id"])
    verified = []
    for alias in legacy_ids:
        home = resolve_home_by_registry(alias, installation_file=installation_file)
        if (home["home_kind"], home["home_id"], home["project_id"], Path(home["home_path"]).resolve()) == (
                ref["home_kind"], ref["home_id"], ref["project_id"], Path(ref["home_path"]).resolve()):
            verified.append(alias)
    return verified


def read_source_status(
    *,
    home_ref: dict[str, Any],
    source_kind: str,
    source_ref: str,
    installation_file: str | None = None,
) -> dict[str, Any]:
    """Read one Notice by stable source identity; no transport/body duplication.

    Post-migration a current S Home first uses its current identity. If that
    Notice does not exist, the one historical Home alias from the installation
    number registry is read in place; no new Notice is created and the original
    read/handled sidecars stay authoritative.
    """
    try:
        ref = _assert_home_current(home_ref)
        identity = input_identity(
            home_kind=ref["home_kind"],
            home_id=ref["home_id"],
            project_id=ref["project_id"],
            source_kind=source_kind,
            source_ref=source_ref,
        )
        path = Path(ref["home_path"])
        from paos_input_cleanup import read_deleted
        deletion = ((read_deleted(path, "mail", source_ref) if source_kind == "mail" else None)
                    or read_deleted(path, "notice", notice_id_for(identity)))
        def deleted_status(deletion):
            return {"schema": ATTENTION_SERVICE_SCHEMA, "home": ref,
                    "state": "deleted", "source_kind": source_kind, "source_ref": source_ref,
                    "deletion": {key: deletion.get(key) for key in (
                        "disposition", "preserved_ref", "deleted_at", "notice_missing", "mail_missing",
                        "was_read", "was_handled", "claimed_by_home_id", "claim_task_ref",
                        "decided_by", "decision_ref",
                        "executed_by", "executed_by_basis", "recipient_home_id")}}
        if deletion:
            return deleted_status(deletion)
        try:
            item = read_notice(path, notice_id_for(identity))
        except NoticeProblem as problem:
            if problem.code != "notice_missing":
                raise
            legacy_ids = _source_home_aliases(ref, installation_file)
            for legacy_id in legacy_ids:
                legacy_identity = input_identity(
                    home_kind=ref["home_kind"],
                    home_id=legacy_id,
                    project_id=ref["project_id"],
                    source_kind=source_kind,
                    source_ref=source_ref,
                )
                deletion = read_deleted(path, "notice", notice_id_for(legacy_identity))
                if deletion:
                    return deleted_status(deletion)
                try:
                    item = read_notice(path, notice_id_for(legacy_identity))
                    break
                except NoticeProblem as legacy_problem:
                    if legacy_problem.code != "notice_missing":
                        raise
            else:
                raise problem
    except (HomeProblem, TodoProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": ATTENTION_SERVICE_SCHEMA,
        "home": ref,
        "notice": item,
    }


def register_direct_input(
    *,
    home_ref: dict[str, Any],
    source_ref: str,
    summary: str,
    request_activation: bool,
    activation_request_id: str = "",
) -> dict[str, Any]:
    """Register one caller-owned durable carrier by its existing locator.

    For source_kind=direct, source_ref is the body locator. PAOS stores it as
    input identity and never copies or dereferences the body here. To keep the
    Runtime prompt actionable across restarts, direct sources must use an
    explicit absolute path/UNC path or http(s) URL. Opaque ids must be resolved
    by the caller to their durable carrier before registration.
    """
    ref = _assert_home_current(home_ref)
    source_ref = str(source_ref or "").strip()
    if not locator_like(source_ref):
        raise AttentionServiceProblem(
            "attention_direct_source_ref_invalid",
            (
                "direct source_ref 必须是已有 durable carrier 的绝对路径、UNC "
                "或 http(s) URL；PAOS 不根据 opaque id 猜正文位置。"
            ),
            {
                "source_ref": source_ref,
                "home_kind": ref["home_kind"],
                "home_id": ref["home_id"],
            },
        )
    request_id = activation_request_id.strip()
    if request_activation and not request_id:
        request_id = _stable_initial_activation_request_id(
            source_kind="direct",
            source_ref=source_ref,
            targets=[ref["home_id"]],
        )
    return register_source_input(
        home_ref=ref,
        source_kind="direct",
        source_ref=source_ref,
        summary=summary,
        request_activation=request_activation,
        activation_request_id=request_id,
    )
def _resolve_target_project_agent_home(
    *,
    project: dict[str, Any],
    agent_id: str,
    root_override: str,
    target_project_lookup: Callable[[str], dict[str, Any]] | None,
    installation_file: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Resolved Home: invoked-project member first (unchanged strict path);
    on `home_agent_unknown` with a lookup available, resolve the target's OWN
    registered project (deterministic `<pid>-sxxx` convention — never a
    guess) and verify THAT exact Home exists.

    Lookup contract: the callable must already have verified that the target
    Agent is a registered member of that project and that the registered
    Home actually exists (the CLI/HTTP lookups both do); paos-todo/v4
    enforcement happens here via `_assert_home_current`.  Returns the target
    project dict.  Returns (project, home_ref, cross)."""
    try:
        home_ref = _assert_home_current(
            project_agent_home(
                project=project,
                agent_id=agent_id,
                root_override=root_override,
            )
        )
    except HomeProblem as direct:
        if direct.code != "home_agent_unknown" or target_project_lookup is None:
            raise direct
        # Use the same resolver that already validated the S/old-Home alias;
        # do not re-derive Project from the S number.
        resolved = resolve_home_by_registry(
            agent_id, installation_file=installation_file)
        project_id = str(resolved.get("project_id") or "")
        if not project_id:
            raise direct
        target_project = target_project_lookup(project_id)
        home_ref = _assert_home_current(resolved)
        return target_project, home_ref, True
    return project, home_ref, False


def send_cat_source(
    *,
    root: Path,
    project: dict[str, Any],
    cat_base: str,
    room_id: str,
    target_agent_id: str,
    content: str,
    sender_agent_id: str = "",
    message_id: str = "",
    reply_to: str = "",
    request_activation: bool = True,
    target_project_lookup: Callable[[str], dict[str, Any]] | None = None,
    installation_file: str | None = None,
) -> dict[str, Any]:
    """Persist verified CAT Exchange, then project it into one exact V1.3 Home."""
    root = _runtime_root(root)
    try:
        resolved_project, home_ref, cross_project = _resolve_target_project_agent_home(
            project=project,
            agent_id=target_agent_id,
            root_override=str(root),
            target_project_lookup=target_project_lookup,
            installation_file=installation_file,
        )
    except HomeProblem as problem:
        # Preserve the stable error code across CLI and HTTP callers
        # (home_agent_unknown / home_missing / home_* mismatch) instead of a
        # generic 500 on the HTTP path.
        raise _map_problem(problem) from problem
    try:
        persisted = persist_cat_agent_message(
            project_id=str(project.get("id") or ""),
            cat_base=cat_base,
            room_id=room_id,
            target_agent_id=target_agent_id,
            content=content,
            sender_agent_id=sender_agent_id,
            message_id=message_id,
            reply_to=reply_to,
            # Receiver exact Home already verified above (strict or cross
            # branch).  Approved contract §5.3: Room Project association is
            # business navigation, not ownership — the binding never gates a
            # verified exact-Home delivery, in either direction.
            allow_binding_navigation=True,
        )
        request_id = ""
        if request_activation:
            request_id = _stable_initial_activation_request_id(
                source_kind="cat",
                source_ref=str(persisted["source_ref"]),
                targets=[target_agent_id],
            )
        registered = register_source_input(
            home_ref=home_ref,
            source_kind="cat",
            source_ref=str(persisted["source_ref"]),
            summary=str(persisted["summary"]),
            request_activation=request_activation,
            activation_request_id=request_id,
        )
    except (CatActivationProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    output = {
        "schema": "paos-attention-cat-send/v1",
        "cat": persisted,
        "home": home_ref,
        "notice": registered["notice"],
        "activation_request_id": registered["activation_request_id"],
        "transport_state": persisted["transport_state"],
        "acknowledged": bool(persisted["acknowledged"]),
        "runtime_wake_performed": False,
    }
    if cross_project:
        output["cross_project"] = {
            "target_project_id": resolved_project.get("id"),
            "receiver_home": home_ref,
            "room_binding": persisted.get("project_binding"),
        }
    return output


def request_cat_activation(
    *,
    root: Path,
    project: dict[str, Any],
    cat_base: str,
    room_id: str,
    exchange_id: str,
    expected_agent_id: str = "",
    activation_request_id: str = "",
) -> dict[str, Any]:
    """Verify one durable CAT source, then request Notice activation only."""
    root = _runtime_root(root)
    project_id = str(project.get("id") or "").strip()
    try:
        verified = verify_cat_exchange_source(
            project_id=project_id,
            cat_base=cat_base,
            room_id=room_id,
            exchange_id=exchange_id,
            expected_agent_id=expected_agent_id,
        )
        target_agent = str(verified.get("agent_id") or "")
        home_ref = _assert_home_current(
            project_agent_home(
                project=project,
                agent_id=target_agent,
                root_override=str(root),
            )
        )
        request_id = activation_request_id.strip() or new_activation_request_id()
        registered = register_source_input(
            home_ref=home_ref,
            source_kind="cat",
            source_ref=str(verified["source_ref"]),
            summary=str(verified["summary"]),
            request_activation=True,
            activation_request_id=request_id,
        )
    except (CatActivationProblem, HomeProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": "paos-attention-cat-activation-request/v1",
        "project_id": project_id,
        "home": home_ref,
        "source_kind": "cat",
        "source_ref": verified["source_ref"],
        "transport_state": verified["state"],
        "acknowledged": bool(verified["acknowledged"]),
        "notice": registered["notice"],
        "activation_request_id": request_id,
        "runtime_wake_performed": False,
        "notice_handled_inferred_from_cat_ack": False,
    }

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
    listing = list_mail(root, agent_id)
    lookup = str(lookup or "").strip()
    for item in listing.get("items") or []:
        if not isinstance(item, dict):
            continue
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


def organize_input(
    *,
    home_ref: dict[str, Any],
    notice_id: str,
    summary: str | None = None,
    sort_order: int | None = None,
    archived: bool | None = None,
    operation_id: str = "",
) -> dict[str, Any]:
    """Edit Notice presentation metadata without changing handling or activation."""
    try:
        ref = _assert_home_current(home_ref)
        item = organize_notice(
            home_path=Path(ref["home_path"]),
            notice_id=notice_id,
            summary=summary,
            sort_order=sort_order,
            archived=archived,
            operation_id=operation_id,
        )
    except (HomeProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": ATTENTION_SERVICE_SCHEMA,
        "home": ref,
        "notice": item,
    }


def mark_input_read(
    *,
    home_ref: dict[str, Any],
    notice_id: str,
    recipient_aliases: set[str] | None = None,
) -> dict[str, Any]:
    """Explicitly mark one Notice read using the exact owning Home identity."""
    try:
        ref = normalize_home_ref(home_ref)
        item = mark_notice_read(
            home_path=Path(ref["home_path"]),
            notice_id=notice_id,
            reader_home_kind=ref["home_kind"],
            reader_home_id=ref["home_id"],
            reader_project_id=ref["project_id"],
            reader_home_aliases=recipient_aliases,
        )
    except (HomeProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": ATTENTION_SERVICE_SCHEMA,
        "home": ref,
        "notice": item,
    }


def handle_input(
    *,
    home_ref: dict[str, Any],
    notice_id: str,
    resolution: str = "",
    action_ref: str = "",
) -> dict[str, Any]:
    try:
        ref = normalize_home_ref(home_ref)
        handled = handle_notice(
            home_path=Path(ref["home_path"]),
            notice_id=notice_id,
            resolution=resolution,
            action_ref=action_ref,
        )
    except (HomeProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": ATTENTION_SERVICE_SCHEMA,
        "home": ref,
        "notice": handled,
    }


def handle_mail_input(
    *,
    root: Path,
    project: dict[str, Any],
    agent_id: str,
    message_id: str,
    resolution: str = "",
    action_ref: str = "",
    recipient_aliases: set[str] | None = None,
) -> dict[str, Any]:
    """Handle one mapped Mail source through Notice only.

    message_id remains the CLI lookup token. Historical plain Markdown may
    use its filename stem for lookup while Notice keeps the explicit
    legacy-mail-file:<filename> source identity recorded by migration.
    """
    root = _runtime_root(root)
    try:
        ref = _assert_home_current(
            project_agent_home(
                project=project,
                agent_id=agent_id,
                root_override=str(root),
            )
        )
        mail_item = _find_mail_item(root=root, agent_id=agent_id, lookup=message_id)
        source_ref = _mail_item_source_ref(mail_item)
        notice_id, existing = _read_mail_notice(
            home_ref=ref, source_ref=source_ref, aliases=recipient_aliases)
        _read_mail_item_file(
            mail_item, agent_id=agent_id, recipient_aliases=recipient_aliases)
    except (HomeProblem, MailProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    if existing.get("source_kind") != "mail" or existing.get("source_ref") != source_ref:
        raise AttentionServiceProblem(
            "attention_mail_notice_mismatch",
            "Mail source 与 Notice identity 不一致。",
            {
                "agent_id": agent_id,
                "message_id": message_id,
                "source_ref": source_ref,
            },
        )
    return handle_input(
        home_ref=ref,
        notice_id=notice_id,
        resolution=resolution,
        action_ref=action_ref,
    )

def read_project_mail_input(
    *,
    root: Path,
    project: dict[str, Any],
    agent_id: str,
    message_id: str,
    recipient_aliases: set[str] | None = None,
) -> dict[str, Any]:
    """Read immutable Mail body plus unified Notice handling projection."""
    root = _runtime_root(root)
    try:
        ref = _assert_home_current(
            project_agent_home(
                project=project,
                agent_id=agent_id,
                root_override=str(root),
            )
        )
        mail_item = _find_mail_item(root=root, agent_id=agent_id, lookup=message_id)
        source_ref = _mail_item_source_ref(mail_item)
        mail = _read_mail_item_file(
            mail_item, agent_id=agent_id, recipient_aliases=recipient_aliases)
        notice_id, item = _read_mail_notice(
            home_ref=ref, source_ref=source_ref, aliases=recipient_aliases)
    except (HomeProblem, MailProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    mail["handling"] = {
        "handled": item.get("state") == "handled",
        "state": str(item.get("state") or "pending"),
        "reason": str(item.get("resolution") or ""),
        "handled_at": str(item.get("handled_at") or ""),
        "action_ref": str(item.get("action_ref") or ""),
        "notice_id": notice_id,
        "source": "notice",
        "source_ref": source_ref,
    }
    return {
        "schema": "paos-mail-attention-read/v1",
        "home": ref,
        "mail": mail,
        "notice": item,
    }

def list_project_mail_inputs(
    *,
    root: Path,
    project: dict[str, Any],
    agent_id: str,
) -> dict[str, Any]:
    """List Mail metadata with Notice as the only V1.3 handling authority.

    A truly unmapped legacy file remains visible as a derived unmapped row;
    that is not a second persisted handling state and must not be auto-handled.
    """
    root = _runtime_root(root)
    try:
        ref = _assert_home_current(
            project_agent_home(
                project=project,
                agent_id=agent_id,
                root_override=str(root),
            )
        )
        mail = list_mail(root, agent_id)
        notices = list_notices(Path(ref["home_path"]))
    except (HomeProblem, MailProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    by_source = {
        (str(item.get("source_kind") or ""), str(item.get("source_ref") or "")): item
        for item in notices.get("items") or []
    }
    items: list[dict[str, Any]] = []
    pending_count = 0
    unmapped_count = 0
    for item in mail.get("items") or []:
        if not isinstance(item, dict):
            continue
        projected = dict(item)
        try:
            source_ref = _mail_item_source_ref(item)
        except AttentionServiceProblem as problem:
            projected["input_state"] = "unmapped"
            projected["mapping_error"] = problem.code
            projected["recovery"] = (
                "保留原件；通过转换 manifest 修复稳定 source mapping 后再处理。"
            )
            items.append(projected)
            unmapped_count += 1
            continue
        notice = by_source.get(("mail", source_ref))
        projected.pop("handled", None)
        projected.pop("handling_state", None)
        projected.pop("handling_reason", None)
        projected.pop("handling_error", None)
        projected["source_ref"] = source_ref
        if notice is None:
            projected["notice_id"] = ""
            projected["input_state"] = "unmapped"
            projected["resolution"] = ""
            projected["action_ref"] = ""
            projected["mapping_error"] = "attention_notice_missing_for_mail"
            projected["recovery"] = (
                "原件仍在 mailbox；按同一 migration manifest 补 Notice mapping，"
                "不得回退 legacy .handled 作为第二权威。"
            )
            items.append(projected)
            unmapped_count += 1
            continue
        if notice.get("state") == "pending":
            pending_count += 1
        projected["notice_id"] = notice.get("notice_id")
        projected["input_state"] = notice.get("state")
        projected["resolution"] = notice.get("resolution")
        projected["action_ref"] = notice.get("action_ref")
        items.append(projected)
    return {
        "schema": "paos-mail-attention-list/v1",
        "home": ref,
        "count": len(items),
        "pending_count": pending_count,
        "unmapped_count": unmapped_count,
        "unresolved_count": pending_count + unmapped_count,
        "items": items,
    }

def _history_root(project_root: Path, value: str | Path) -> Path:
    raw = str(value or "").strip()
    if not raw:
        raise AttentionServiceProblem(
            "attention_history_root_required",
            "必须显式指定项目库外的历史批次目录。",
        )
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise AttentionServiceProblem(
            "attention_history_root_not_absolute",
            "历史批次目录必须是绝对路径。",
            {"history_root": raw},
        )
    candidate = candidate.resolve()
    project_root = project_root.resolve()
    try:
        candidate.relative_to(project_root)
    except ValueError:
        return candidate
    raise AttentionServiceProblem(
        "attention_history_root_inside_project",
        "历史批次目录不能位于当前项目库内；请显式指定库外批次。",
        {"history_root": str(candidate), "project_root": str(project_root)},
    )


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(_archive_bytes(path)).hexdigest()


def _archive_bytes(path: Path) -> bytes:
    from paos_notice import export_input
    return export_input(path, inbox.read(path)[0])


def _history_root_home(home_path: Path, value: str | Path) -> Path:
    raw = str(value or "").strip()
    if not raw:
        raise AttentionServiceProblem(
            "attention_history_root_required",
            "必须显式指定库外的历史批次目录。",
        )
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise AttentionServiceProblem(
            "attention_history_root_not_absolute",
            "历史批次目录必须是绝对路径。",
            {"history_root": raw},
        )
    candidate = candidate.resolve()
    home_path = home_path.resolve()
    try:
        candidate.relative_to(home_path)
    except ValueError:
        return candidate
    raise AttentionServiceProblem(
        "attention_history_root_inside_home",
        "历史批次目录不能位于当前 Home 内。",
        {"history_root": str(candidate), "home_path": str(home_path)},
    )


def _history_plan(
    *,
    project_root: Path,
    history_root: Path,
    home_id: str,
    sources: Iterable[Path],
) -> list[dict[str, Any]]:
    planned: list[dict[str, Any]] = []
    for source in sources:
        source = Path(source)
        try:
            relative = source.resolve().relative_to(project_root)
        except ValueError as exc:
            raise AttentionServiceProblem(
                "attention_history_source_outside_project",
                "待归档文件不在当前项目库内；拒绝移动。",
                {"agent_id": home_id, "path": str(source)},
            ) from exc
        if relative.parts[:2] != ("Workstations", home_id):
            raise AttentionServiceProblem(
                "attention_history_source_outside_home",
                "只能归档当前 Home 的 Mail/Notice 文件。",
                {"agent_id": home_id, "path": str(source)},
            )
        destination = history_root / relative
        if inbox.exists(source) and destination.is_file():
            if _file_sha256(source) != _file_sha256(destination):
                raise AttentionServiceProblem(
                    "attention_history_conflict",
                    "历史批次中已有同路径但内容不同的文件；拒绝覆盖。",
                    {"source": str(source), "destination": str(destination)},
                )
            state = "cleanup_verified_copy"
        elif inbox.exists(source):
            state = "move"
        elif destination.is_file():
            state = "already_moved"
        else:
            raise AttentionServiceProblem(
                "attention_history_source_missing",
                "待归档原件与历史副本都不存在。",
                {"source": str(source), "destination": str(destination)},
            )
        planned.append(
            {
                "source": source,
                "destination": destination,
                "relative_path": str(relative),
                "state": state,
            }
        )
    return planned


def _history_plan_home(
    *,
    home_path: Path,
    history_root: Path,
    home_id: str,
    sources: Iterable[Path],
) -> list[dict[str, Any]]:
    planned: list[dict[str, Any]] = []
    home_path = home_path.resolve()
    for source in sources:
        source = Path(source)
        try:
            relative = source.resolve().relative_to(home_path)
        except ValueError as exc:
            raise AttentionServiceProblem(
                "attention_history_source_outside_home",
                "待归档文件不在当前 Home 内；拒绝移动。",
                {"agent_id": home_id, "path": str(source)},
            ) from exc
        if relative.parts[:1] not in {("mailbox",), ("notices",)}:
            raise AttentionServiceProblem(
                "attention_history_source_outside_home",
                "Rooter 只能归档自身 mailbox/notices 文件。",
                {"agent_id": home_id, "path": str(source)},
            )
        destination = history_root / "Workstations" / home_id / relative
        if inbox.exists(source) and destination.is_file():
            if _file_sha256(source) != _file_sha256(destination):
                raise AttentionServiceProblem(
                    "attention_history_conflict",
                    "历史批次中已有同路径但内容不同的文件；拒绝覆盖。",
                    {"source": str(source), "destination": str(destination)},
                )
            state = "cleanup_verified_copy"
        elif inbox.exists(source):
            state = "move"
        elif destination.is_file():
            state = "already_moved"
        else:
            raise AttentionServiceProblem(
                "attention_history_source_missing",
                "待归档原件与历史副本都不存在。",
                {"source": str(source), "destination": str(destination)},
            )
        planned.append(
            {
                "source": source,
                "destination": destination,
                "relative_path": str(relative),
                "state": state,
            }
        )
    return planned


def _move_history_file(source: Path, destination: Path) -> str:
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


def archive_input(
    *,
    home_ref: dict[str, Any],
    history_root: str | Path,
    message_id: str = "",
    notice_id: str = "",
    recipient_aliases: set[str] | None = None,
) -> dict[str, Any]:
    """Move one already-read, handled input to an explicit external batch.

    The source files stay in place until each copy has been verified. Mail
    dispatch remains at its original path so same-message-id reentry still
    resolves the immutable envelope and cannot create a second delivery.
    """
    ref = _assert_home_current(home_ref)
    message_id = _mail_lookup_token(str(message_id or "").strip())
    notice_id = str(notice_id or "").strip()
    if bool(message_id) == bool(notice_id):
        raise AttentionServiceProblem(
            "attention_history_target_required",
            "必须且只能指定 --message-id 或 --notice-id 之一。",
        )
    project_root = Path(str(ref["project_root"])).resolve()
    home_path = Path(str(ref["home_path"])).resolve()
    batch = _history_root(project_root, history_root)
    home_id = str(ref["home_id"])

    if message_id and not message_id.startswith("legacy-mail-file:"):
        existing_archive = read_mail_archive(
            project_root, home_id, message_id, allow_legacy=True,
            recipient_aliases=recipient_aliases,
        )
        if existing_archive is not None:
            return {
                "schema": "paos-history-archive/v1",
                "home": ref,
                "history_root": str(existing_archive.get("history_root") or ""),
                "message_id": message_id,
                "notice_id": "",
                "state": "already_archived",
                "files": [],
            }

    sources: list[Path] = []
    selected_notice: dict[str, Any]
    source_ref = ""
    archive_id = message_id
    if message_id:
        mail_item = _find_mail_item(
            root=project_root,
            agent_id=home_id,
            lookup=message_id,
        )
        _read_mail_item_file(mail_item, agent_id=home_id, recipient_aliases=recipient_aliases)
        source_ref = _mail_item_source_ref(mail_item)
        archive_id = _mail_archive_id(mail_item)
        existing_archive = read_mail_archive(
            project_root, home_id, archive_id, allow_legacy=True,
            recipient_aliases=recipient_aliases,
        )
        if existing_archive is not None:
            return {
                "schema": "paos-history-archive/v1",
                "home": ref,
                "history_root": str(existing_archive.get("history_root") or ""),
                "message_id": archive_id,
                "notice_id": "",
                "state": "already_archived",
                "files": [],
            }
        notice_id, selected_notice = _read_mail_notice(
            home_ref=ref, source_ref=source_ref, aliases=recipient_aliases)
        if (
            selected_notice.get("source_kind") != "mail"
            or selected_notice.get("source_ref") != source_ref
        ):
            raise AttentionServiceProblem(
                "attention_history_notice_mismatch",
                "Mail 对应的 Notice identity 不一致，拒绝归档。",
                {"message_id": archive_id, "source_ref": source_ref},
            )
        sources.extend(
            mail_archive_files(
                project_root, home_id, archive_id, allow_legacy=True
            )
        )
    else:
        selected_notice = read_notice(home_path, notice_id)
        if selected_notice.get("source_kind") == "mail":
            raise AttentionServiceProblem(
                "attention_history_mail_requires_message_id",
                "Mail 来源的 Notice 必须用 --message-id 同时归档 Mail 与 Notice。",
                {"notice_id": notice_id},
            )

    if selected_notice.get("read") is not True:
        raise AttentionServiceProblem(
            "attention_history_unread",
            "Notice 尚未标记已读，拒绝移出活跃读面。",
            {"notice_id": notice_id},
        )
    if selected_notice.get("state") != "handled":
        raise AttentionServiceProblem(
            "attention_history_unhandled",
            "Notice 尚未处理完成，拒绝移出活跃读面。",
            {"notice_id": notice_id, "state": selected_notice.get("state")},
        )
    if not notice_id:
        notice_id = str(selected_notice.get("notice_id") or "")
    sources.extend(notice_archive_files(home_path, notice_id))
    if not sources:
        raise AttentionServiceProblem(
            "attention_history_source_missing",
            "没有找到可归档的 Mail/Notice 原件。",
            {"message_id": message_id, "notice_id": notice_id},
        )

    planned = _history_plan(
        project_root=project_root,
        history_root=batch,
        home_id=home_id,
        sources=sources,
    )
    moved = _execute_archive_plan(planned=planned, batch=batch)

    if message_id:
        try:
            record_mail_archive(
                project_root,
                home_id,
                archive_id,
                history_root=str(batch),
                allow_legacy=True,
            )
        except MailProblem as problem:
            raise AttentionServiceProblem(
                problem.code,
                str(problem),
                {
                    **dict(problem.details or {}),
                    "moved": moved,
                    "remaining": [],
                    "history_root": str(batch),
                },
            ) from problem

    return {
        "schema": "paos-history-archive/v1",
        "home": ref,
        "history_root": str(batch),
        "message_id": archive_id,
        "notice_id": notice_id,
        "state": "already_archived" if all(
            item["state"] == "already_moved" for item in planned
        ) else "archived",
        "files": moved,
    }


def archive_rooter_input(
    *,
    home_ref: dict[str, Any],
    history_root: str | Path,
    message_id: str = "",
    notice_id: str = "",
) -> dict[str, Any]:
    """Rooter Home variant of archive_input; same files/marker/history layout."""
    ref = _assert_home_current(home_ref)
    if str(ref.get("home_kind") or "") != "rooter":
        raise AttentionServiceProblem(
            "attention_history_not_rooter_home",
            "archive_rooter_input 只接受已登记 Rooter Home。",
            {"home_kind": ref.get("home_kind")},
        )
    message_id = str(message_id or "").strip()
    notice_id = str(notice_id or "").strip()
    if bool(message_id) == bool(notice_id):
        raise AttentionServiceProblem(
            "attention_history_target_required",
            "必须且只能指定 --message-id 或 --notice-id 之一。",
        )
    home_path = Path(str(ref["home_path"])).resolve()
    home_id = str(ref["home_id"])
    batch = _history_root_home(home_path, history_root)
    archive_id = message_id
    if message_id:
        existing_archive = read_mail_archive_home(
            home_path, home_id, message_id, allow_legacy=True
        )
        if existing_archive is not None:
            return {
                "schema": "paos-history-archive/v1",
                "home": ref,
                "history_root": str(existing_archive.get("history_root") or ""),
                "message_id": message_id,
                "notice_id": "",
                "state": "already_archived",
                "files": [],
            }
        if message_id.lower().endswith(".md"):
            stem = Path(message_id).stem
            if stem != message_id:
                existing_archive = read_mail_archive_home(
                    home_path, home_id, stem, allow_legacy=True
                )
                if existing_archive is not None:
                    return {
                        "schema": "paos-history-archive/v1",
                        "home": ref,
                        "history_root": str(existing_archive.get("history_root") or ""),
                        "message_id": stem,
                        "notice_id": "",
                        "state": "already_archived",
                        "files": [],
                    }

    sources: list[Path] = []
    source_ref = ""
    if message_id:
        mail_path, archive_id = _rooter_mail_item(home_path, message_id)
        try:
            meta = parse_mail_frontmatter(inbox.text(mail_path))
        except (OSError, UnicodeError) as exc:
            raise AttentionServiceProblem(
                "attention_mail_unreadable",
                "Rooter Mail 无法读取。",
                {"message_id": archive_id, "path": str(mail_path)},
            ) from exc
        declared = str(meta.get("message_id") or "").strip()
        source_ref = (
            declared
            if declared and MAIL_ID_RE.fullmatch(declared)
            else f"rooter-mail-file:{mail_path.name}"
        )
        notice_id = _mail_notice_id(home_ref=ref, source_ref=source_ref)
        try:
            selected_notice = read_notice(home_path, notice_id)
        except NoticeProblem as exc:
            raise AttentionServiceProblem(
                str(getattr(exc, "code", "attention_history_notice_missing")),
                str(exc),
                dict(getattr(exc, "details", {}) or {}),
            ) from exc
        if (
            selected_notice.get("source_kind") != "mail"
            or selected_notice.get("source_ref") != source_ref
        ):
            raise AttentionServiceProblem(
                "attention_history_notice_mismatch",
                "Rooter Mail 对应的 Notice identity 不一致。",
                {"message_id": archive_id, "source_ref": source_ref},
            )
        # A Rooter-held local reference copy may retain its original recipient.
        # It is accepted only when the exact matching Rooter Notice already
        # exists above; ordinary Project recipient validation is unchanged.
        sources.append(mail_path)
        handled = home_path / "mailbox" / ".handled" / f"{archive_id}.json"
        if inbox.exists(handled):
            sources.append(handled)
    else:
        selected_notice = read_notice(home_path, notice_id)
        if selected_notice.get("source_kind") == "mail":
            raise AttentionServiceProblem(
                "attention_history_mail_requires_message_id",
                "Mail 来源的 Notice 必须用 --message-id 同时归档 Mail 与 Notice。",
                {"notice_id": notice_id},
            )

    if selected_notice.get("read") is not True:
        raise AttentionServiceProblem(
            "attention_history_unread",
            "Notice 尚未标记已读，拒绝移出活跃读面。",
            {"notice_id": notice_id},
        )
    if selected_notice.get("state") != "handled":
        raise AttentionServiceProblem(
            "attention_history_unhandled",
            "Notice 尚未处理完成，拒绝移出活跃读面。",
            {"notice_id": notice_id, "state": selected_notice.get("state")},
        )
    sources.extend(notice_archive_files(home_path, notice_id))
    if not sources:
        raise AttentionServiceProblem(
            "attention_history_source_missing",
            "没有找到可归档的 Rooter Mail/Notice 原件。",
            {"message_id": message_id, "notice_id": notice_id},
        )
    planned = _history_plan_home(
        home_path=home_path,
        history_root=batch,
        home_id=home_id,
        sources=sources,
    )
    moved = _execute_archive_plan(planned=planned, batch=batch)
    if message_id:
        try:
            record_mail_archive_home(
                home_path,
                home_id,
                archive_id,
                history_root=str(batch),
                allow_legacy=True,
            )
        except MailProblem as problem:
            raise AttentionServiceProblem(
                problem.code,
                str(problem),
                {
                    **dict(problem.details or {}),
                    "moved": moved,
                    "remaining": [],
                    "history_root": str(batch),
                },
            ) from problem
    return {
        "schema": "paos-history-archive/v1",
        "home": ref,
        "history_root": str(batch),
        "message_id": archive_id,
        "notice_id": notice_id,
        "state": "already_archived" if all(
            item["state"] == "already_moved" for item in planned
        ) else "archived",
        "files": moved,
    }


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


def send_mail_source(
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
    request_activation: bool,
    installation_path: str | Path | None = None,
    sleep_turn: str = "",
) -> dict[str, Any]:
    """Persist Mail, then Notice; optionally persist one activation intent.

    No Runtime wake occurs here.  P3 consumes the explicit activation intent.
    Retrying the same Mail message_id reuses immutable Mail and the same initial
    activation request identity.
    """
    root = _runtime_root(root)
    lookup = resolve_home_by_registry if installation_path is None else (
        lambda agent: resolve_home_by_registry(agent, installation_file=str(installation_path)))
    try:
        persisted = send_mail(
            root=root,
            project=project,
            subject=subject,
            body=body,
            recipients=recipients,
            broadcast=broadcast,
            sender_kind=sender_kind,
            sender_id=sender_id,
            message_id=message_id,
            registry_lookup=lookup,
            installation_path=installation_path,
            sleep_turn=sleep_turn,
        )
        request_id = ""
        if request_activation:
            request_id = _stable_initial_activation_request_id(
                source_kind="mail",
                source_ref=str(persisted["message_id"]),
                targets=persisted.get("recipients") or [],
            )
        recipient_homes: dict[str, dict[str, Any]] = {}
        external_routes: list[dict[str, Any]] = []
        for agent_id in persisted.get("recipients") or []:
            agent_text = str(agent_id or "").strip()
            if not agent_text:
                continue
            try:
                home_ref = project_agent_home(
                    project=project,
                    agent_id=agent_text,
                    root_override=str(root),
                    require_existing=True,
                )
            except HomeProblem:
                home_ref = lookup(agent_text)
            recipient_homes[agent_text] = _assert_home_current(home_ref)
            if not _same_project_home(home_ref, project, root):
                external_routes.append(
                    _deliver_external_mail_copy(
                        home_ref=home_ref,
                        project=project,
                        envelope=persisted,
                        message_id=str(persisted.get("message_id") or ""),
                        request_activation=request_activation,
                        activation_request_id=request_id,
                    )
                )
        projected = persist_mail_dispatch_notices(
            root=root,
            dispatch={
                **persisted,
                "project_id": str(project.get("id") or ""),
            },
            recipient_homes=recipient_homes,
            request_activation=request_activation,
            activation_request_id=request_id,
            restrict_targets=[
                key
                for key, ref in recipient_homes.items()
                if str(ref.get("home_kind") or "") == "project_agent"
            ],
        )
        routes_by_agent = {
            str(route.get("recipient") or ""): route
            for route in external_routes
            if isinstance(route, dict)
        }
        # 外投回执回到同一 Mail 视图（仅返回面投影；immutable dispatch 不改写）:
        # 送达事实以本服务真实写入的 Home 副本为准，替换原按发送方 root 的
        # `workstation_missing` 行；notices 保持 paos-mail-notice-projection/v1
        # 的 dict schema（items/skipped/meta 正常），外投明细放 external_routes。
        mail_view = persisted
        if external_routes:
            merged: list[dict[str, Any]] = []
            for delivery in list(persisted.get("deliveries") or []):
                if not isinstance(delivery, dict):
                    merged.append(delivery)
                    continue
                agent_text = str(delivery.get("recipient_agent_id") or "")
                route = routes_by_agent.get(agent_text)
                if route is None:
                    merged.append(delivery)
                    continue
                merged.append(
                    {
                        "recipient_agent_id": agent_text,
                        "state": str(route.get("mail_state") or "delivered"),
                        "path": str(route.get("mail_path") or ""),
                    }
                )
            counts: dict[str, int] = {}
            for delivery in merged:
                state = str(delivery.get("state") or "unknown")
                counts[state] = counts.get(state, 0) + 1
            mail_view = {**persisted, "deliveries": merged, "counts": counts}
            skipped_view = [
                (
                    # skipped 同对象不再与 external_routes 自相矛盾：外投已由
                    # 真实 Home 副本承载（delivery_state 反映该外投事实）。
                    {**entry, "delivery_state": str(routes_by_agent[entry.get("agent_id")].get("mail_state")), "via": "external_route"}
                    if isinstance(entry, dict) and entry.get("agent_id") in routes_by_agent
                    else entry
                )
                for entry in projected.get("skipped") or []
            ]
            projected = {
                **projected,
                "skipped": skipped_view,
                "external_routes": [
                    route for route in external_routes if route
                ],
            }
    except (MailProblem, NoticeProblem, HomeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": "paos-attention-mail-send/v1",
        "mail": mail_view,
        "notices": projected,
        "activation_request_id": request_id,
        "runtime_wake_performed": False,
    }


def request_mail_activation(
    *,
    root: Path,
    project: dict[str, Any],
    message_id: str,
    agents: Iterable[str] | None = None,
    activation_request_id: str = "",
    installation_path: str | Path | None = None,
) -> dict[str, Any]:
    """Persist one activation intent for an existing durable Mail source (durable only; target Runtime wakes via an independent legitimate caller trigger)."""
    root = _runtime_root(root)
    project_id = str(project.get("id") or "").strip()
    lookup = resolve_home_by_registry if installation_path is None else (
        lambda agent: resolve_home_by_registry(agent, installation_file=str(installation_path)))
    if not project_id:
        raise AttentionServiceProblem(
            "attention_project_id_missing",
            "Project 缺少 id。",
        )
    try:
        status = dispatch_status(root, message_id, installation_path=installation_path, project_id=project_id,
                                 registry_lookup=lookup if installation_path is not None else None)
    except MailProblem as problem:
        raise _map_problem(problem) from problem
    if str(status.get("project_id") or "") != project_id:
        raise AttentionServiceProblem(
            "attention_source_project_mismatch",
            "Mail dispatch 不属于当前 Project。",
            {
                "project_id": project_id,
                "source_project_id": status.get("project_id"),
                "message_id": message_id,
            },
        )
    frozen = [str(value) for value in status.get("recipients") or []]
    requested = [str(value) for value in agents or [] if str(value)]
    selected = frozen if not requested else [value for value in frozen if value in set(requested)]
    unknown = [value for value in requested if value not in frozen]
    if unknown:
        raise AttentionServiceProblem(
            "attention_recipient_not_in_source",
            "指定 Home 不属于该 Mail 的冻结接收集合。",
            {"unknown_agents": unknown, "frozen_recipients": frozen},
        )
    request_id = activation_request_id.strip() or new_activation_request_id()
    # 冻结 recipients 仍按 immutable dispatch（原 dispatch 内容不变，读取作用面
    # 不受影响）；投递事实与 Notice 身份改沿真实收件 Home 层做，避免发送方
    # root 的 dispatch 投递投影误挡跨 Project 正常读取与 notify 同根：
    #   - 送达事实读收件 Home durable Mail（缺失/不可操作未按原 dispatch 误报）；
    #   - Notice 身份 isomorphic 于 send 正式 source-status（home_kind/home_id/
    #     project_id 按实际收件 Home，跨 Project 是收件方自己的 Project）。
    same_session_ids = {
        str((item or {}).get("id") or "")
        for item in project.get("sessions") or []
    }
    results: list[dict[str, Any]] = []
    subject = str(status.get("subject") or message_id)
    if not activation_request_id.strip():
        # 与 send --request-activation 的初始意图同 derivation（frozen 全集），
        # 同 mail notify 复用同一 activation_request_id，不派生新随机值。
        request_id = _stable_initial_activation_request_id(
            source_kind="mail",
            source_ref=message_id,
            targets=frozen,
        )
    for agent_id in selected:
        if agent_id in same_session_ids:
            try:
                ref = _assert_home_current(
                    project_agent_home(
                        project=project,
                        agent_id=agent_id,
                        root_override=str(root),
                    )
                )
            except HomeProblem as problem:
                raise _map_problem(problem) from problem
        else:
            try:
                ref = _assert_home_current(lookup(agent_id))
            except (HomeProblem, AttentionServiceProblem) as problem:
                raise AttentionServiceProblem(
                    "attention_recipient_home_unresolved",
                    f"接收者 Home 无法按安装 registry 解析：{agent_id}",
                    {"agent_id": agent_id, "cause": str(problem)},
                ) from problem
        home_path = Path(str(ref["home_path"]))
        mail_path = home_path / "mailbox" / f"{message_id}.md"
        if not inbox.exists(mail_path):
            results.append(
                {
                    "agent_id": agent_id,
                    "state": "blocked_source_not_delivered",
                    "delivery_state": "missing",
                }
            )
            continue
        try:
            mail_text = inbox.text(mail_path)
        except (OSError, UnicodeError) as problem:
            raise AttentionServiceProblem(
                "attention_source_mail_unreadable",
                f"收件 Home durable Mail 无法读取：{mail_path}",
                {"agent_id": agent_id, "message_id": message_id, "path": str(mail_path)},
            ) from problem
        meta = parse_mail_frontmatter(mail_text)
        if (
            str(meta.get("message_id") or "") != message_id
            or str(meta.get("recipient_agent_id") or "") != agent_id
        ):
            raise AttentionServiceProblem(
                "attention_source_mail_mismatch",
                "收件 Home durable Mail 与 message_id/recipient 不一致，拒绝登记激活 intent。",
                {
                    "agent_id": agent_id,
                    "message_id": message_id,
                    "mail_path": str(mail_path),
                },
            )
        # 内容级核验沿既有 Mail 合同（dispatch expected sha 唯一事实，二 ID 不足以证原件）：不一致=源被改，诚实拒绝。
        actual_sha = _sha256_text(mail_text)
        expected_sha = expected_mail_sha(root, message_id, agent_id,
            installation_path=installation_path, project_id=project_id)
        if expected_sha and actual_sha != expected_sha:
            raise AttentionServiceProblem(
                "attention_source_mail_content_conflict",
                "收件 Home durable Mail 正文与原 dispatch 不一致（内容被改），已拒绝。",
                {
                    "agent_id": agent_id,
                    "message_id": message_id,
                    "mail_path": str(mail_path),
                    "actual_sha256": actual_sha,
                    "expected_sha256": expected_sha,
                },
            )
        try:
            home_kind = str(ref.get("home_kind") or "project_agent")
            home_id = str(ref.get("home_id") or agent_id)
            ref_project_id = str(ref.get("project_id") or "")
            identity = input_identity(
                home_kind=home_kind,
                home_id=home_id,
                project_id=ref_project_id,
                source_kind="mail",
                source_ref=message_id,
            )
            nid = notice_id_for(identity)
            try:
                read_notice(home_path, nid)
            except NoticeProblem as problem:
                if problem.code != "notice_missing":
                    raise
                create_notice(
                    home_path=home_path,
                    home_kind=home_kind,
                    home_id=home_id,
                    project_id=ref_project_id,
                    source_kind="mail",
                    source_ref=message_id,
                    summary=subject,
                )
            requested_notice = request_notice_activation(
                home_path=home_path,
                notice_id=nid,
                activation_request_id=request_id,
            )
        except (HomeProblem, NoticeProblem) as problem:
            raise _map_problem(problem) from problem
        results.append(
            {
                "agent_id": agent_id,
                "home_kind": home_kind,
                "home_id": home_id,
                "home_project_id": ref_project_id,
                "state": "activation_requested",
                "notice_id": requested_notice.get("notice_id"),
                "activation_request_id": request_id,
            }
        )
    return {
        "schema": "paos-attention-activation-request/v1",
        "project_id": project_id,
        "source_kind": "mail",
        "source_ref": message_id,
        "activation_request_id": request_id,
        "results": results,
        "runtime_wake_performed": False,
    }


def register_source_input(
    *,
    home_ref: dict[str, Any],
    source_kind: str,
    source_ref: str,
    summary: str,
    request_activation: bool,
    activation_request_id: str = "",
) -> dict[str, Any]:
    """Register a verified CAT/direct source after its transport layer persists it."""
    try:
        ref = _assert_home_current(home_ref)
        request_id = activation_request_id.strip()
        if request_activation and not request_id:
            request_id = new_activation_request_id()
        item = create_notice(
            home_path=Path(ref["home_path"]),
            home_kind=ref["home_kind"],
            home_id=ref["home_id"],
            project_id=ref["project_id"],
            source_kind=source_kind,
            source_ref=source_ref,
            summary=summary,
            activation_request_id=request_id if request_activation else "",
        )
    except (HomeProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": ATTENTION_SERVICE_SCHEMA,
        "home": ref,
        "notice": item,
        "activation_request_id": request_id,
        "runtime_wake_performed": False,
    }


def activation_work(home_ref: dict[str, Any]) -> dict[str, Any]:
    """Read P3 work without performing any native side effect."""
    try:
        ref = normalize_home_ref(home_ref)
        items = activation_candidates(Path(ref["home_path"]))
    except (HomeProblem, NoticeProblem) as problem:
        raise _map_problem(problem) from problem
    return {
        "schema": "paos-attention-activation-work/v1",
        "home": ref,
        "items": items,
    }






def _takeover_mail_source(home_ref: dict[str, Any], source_ref: str,
                          recipient_aliases: set[str] | None) -> dict[str, Any]:
    home_path = Path(str(home_ref["home_path"]))
    try:
        if str(home_ref.get("home_kind") or "") == "project_agent":
            root = Path(str(home_ref.get("project_root") or ""))
            item = _find_mail_item(root=root, agent_id=str(home_ref["home_id"]), lookup=source_ref)
        else:
            filename = (
                source_ref[len("legacy-mail-file:"):]
                if source_ref.startswith("legacy-mail-file:")
                else f"{source_ref}.md"
            )
            path = home_path / "mailbox" / filename
            if not inbox.exists(path):
                raise MailProblem(
                    "mail_message_missing",
                    f"Mail message 不存在：{path}",
                    {"agent_id": str(home_ref["home_id"]), "path": str(path)},
                )
            item = {"filename": path.name, "path": str(path), "message_id": path.stem}
        return _read_mail_item_file(item, agent_id=str(home_ref["home_id"]),
                                    recipient_aliases=recipient_aliases)
    except (MailProblem, AttentionServiceProblem) as problem:
        code = "attention_takeover_source_missing"
        if isinstance(problem, AttentionServiceProblem) and problem.code.endswith("recipient_mismatch"):
            code = problem.code
        raise AttentionServiceProblem(
            code,
            "Notice 的 Mail durable 来源无法读取；未标读、未写 Current。",
            {"source_ref": source_ref, "cause": str(problem)},
        ) from problem


def takeover_input(
    *,
    home_ref: dict[str, Any],
    notice_id: str,
    updates: dict[str, Any],
    expected_fingerprint: str | None = None,
    recipient_aliases: set[str] | None = None,
) -> dict[str, Any]:
    """Read one durable input, mark its Notice read, then switch this Home's Current."""
    try:
        ref = normalize_home_ref(home_ref)
    except HomeProblem as problem:
        raise _map_problem(problem) from problem
    if not updates:
        raise AttentionServiceProblem(
            "attention_takeover_current_empty",
            "接手必须明确提交本次 Current 字段（--set field=value）。",
            {"valid_fields": list(TODO_CURRENT_FIELDS)},
        )
    unknown = sorted(k for k in updates if k not in TODO_CURRENT_FIELDS)
    if unknown:
        raise AttentionServiceProblem(
            "attention_takeover_current_unknown",
            "存在未知 Current 字段；未读取、未标读、未写 Current。",
            {"unknown_fields": unknown, "valid_fields": list(TODO_CURRENT_FIELDS)},
        )
    try:
        notice = read_notice(Path(str(ref["home_path"])), notice_id)
    except NoticeProblem as problem:
        raise _map_problem(problem) from problem
    if expected_fingerprint:
        current_fp = fingerprint_todo(todo_path(ref))
        if current_fp != expected_fingerprint:
            raise AttentionServiceProblem(
                "attention_takeover_todo_changed",
                "TODO 指纹已变化；未读取、未标读、未写 Current。",
                {"expected": expected_fingerprint, "actual": current_fp},
            )
    source_kind = str(notice.get("source_kind") or "")
    source_ref = str(notice.get("source_ref") or "")
    if source_kind != "mail":
        raise AttentionServiceProblem(
            "attention_takeover_source_unsupported",
            "本入口目前只支持可读取的 Mail durable 来源；未标读、未写 Current。",
            {"source_kind": source_kind, "source_ref": source_ref},
        )
    try:
        update_home_todo_fields(
            home_ref=ref, updates=updates,
            expected_fingerprint=expected_fingerprint, dry_run=True,
        )
    except AttentionServiceProblem:
        raise
    source = _takeover_mail_source(ref, source_ref, recipient_aliases)
    stages = {"source": "read", "notice_read": False, "current": False}
    try:
        marked = mark_input_read(home_ref=ref, notice_id=notice_id,
                                 recipient_aliases=recipient_aliases)
        stages["notice_read"] = True
    except AttentionServiceProblem as problem:
        details = dict(getattr(problem, "details", {}) or {})
        details["stages"] = stages
        raise AttentionServiceProblem(
            "attention_takeover_notice_read_failed",
            "原输入已读取，但 Notice 标读失败；Current 未切换。",
            details,
        ) from problem
    try:
        updated = update_home_todo_fields(
            home_ref=ref, updates=updates, expected_fingerprint=expected_fingerprint,
        )
        stages["current"] = True
    except AttentionServiceProblem as problem:
        details = dict(getattr(problem, "details", {}) or {})
        details["stages"] = stages
        raise AttentionServiceProblem(
            "attention_takeover_current_failed",
            "原输入已读取且 Notice 已标读，但 Current 切换失败；请从这两步事实接续。",
            details,
        ) from problem
    return {
        "schema": ATTENTION_SERVICE_SCHEMA,
        "home": ref,
        "input": source,
        "notice": marked.get("notice") or notice,
        "current": updated.get("current") or {},
        "tasks_count": updated.get("tasks_count"),
        "stages": stages,
    }
