#!/usr/bin/env python3
"""从命令到业务回执。第一次读代码，可沿一封来信走一遍。

paos_cli_parser.build_parser 定义允许的参数。main 负责解析和输出，
execute 选择业务入口。比如 execute_mail 先找对工位，再交给
paos_mail_claim 写入接手人的 TODO。改某一条行为时，从对应入口继续
往下读，避免把工位身份、业务规则和输出格式混在同一处分支里。
"""
from __future__ import annotations


import argparse
import re
import json
import locale
import os
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import paos_inbox as inbox
from paos_registry import ProjectRegistry, RegistryProblem
from paos_library import search_library_resources, _validate_tool_catalog_file

from paos_workstation import posix_windows_drive_locator, WorkstationProblem, render_fixed_entry, ensure_fixed_workstation, read_fixed_workstation
from paos_guide import GuideProblem, build_guide_diff
from paos_mail import (  # noqa: E402
    MailProblem,
    dispatch_status,
    list_mail,
    mark_mail_handled,
    parse_mail_frontmatter,
    read_mail,
    resolve_recipients,
    send_mail,
)
from paos_notice import NoticeProblem  # noqa: E402
from paos_todo import TodoProblem  # noqa: E402
from paos_mail_tracking import handoff_status, sent_task_status, track_sent_mail  # noqa: E402
from paos_mail_claim import (  # noqa: E402
    claim_mail, claim_rooter_mail, result_mail, result_rooter_mail,
)
from paos_agent_activation import (  # noqa: E402
    AgentActivationProblem,
    activate_mail_dispatch,
    send_agent_mail,
)
from paos_home import HomeProblem, agent_project_id, project_agent_home
from paos_attention_service import (  # noqa: E402
    ATTENTION_SERVICE_SCHEMA,
    resolve_home_by_registry,
    AttentionServiceProblem,
    read_source_status as attention_read_source_status,
    register_direct_input as attention_register_direct_input,
    request_cat_activation as attention_request_cat_activation,
    send_cat_source as attention_send_cat_source,
    write_home_todo as attention_write_home_todo,
    update_home_todo_fields as attention_update_home_todo_fields,
    TODO_LIST_FIELDS as attention_todo_list_fields,
    handle_input as attention_handle_input,
    takeover_input as attention_takeover_input,
    mark_input_read as attention_mark_input_read,
    archive_input as attention_archive_input,
    archive_rooter_input as attention_archive_rooter_input,
    read_history_input as attention_read_history_input,
    organize_input as attention_organize_input,
    handle_mail_input as attention_handle_mail_input,
    list_project_mail_inputs as attention_list_project_mail_inputs,
    read_project_mail_input as attention_read_project_mail_input,
    read_home_state as attention_read_home_state,
    request_mail_activation as attention_request_mail_activation,
    resolve_project_home as attention_resolve_project_home,
    resolve_rooter_home as attention_resolve_rooter_home,
    resolve_home_by_registry,
    send_mail_source as attention_send_mail_source,
)
from paos_cat_activation import (  # noqa: E402
    CatActivationProblem,
    activate_cat_exchange,
    send_cat_agent_message,
    verify_cat_exchange_source,
)
from runtime_injection import (  # noqa: E402
    InjectionError,
    inject as native_inject,
)
from paos_wake_delivery import (  # noqa: E402
    deliver, delivery_data, read_reminder, target_for_home as _native_target_for_home,
)
from paos_wakeup import WakeProblem, bind_wakeup  # noqa: E402
from paos_contact import (  # noqa: E402
    load_native_targets,
    save_native_targets,
)
from paos_library import (  # noqa: E402
    LibraryProblem,
    ensure_skill_library,
    ensure_workflow_library,
    load_library_roots,
    record_skill_use,
    refresh_skill_catalog,
    refresh_workflow_catalog,
    register_library_roots,
)
from paos_installation import (
    effective_data_root,  # noqa: E402
    InstallationProblem,
    load_installation_descriptor,
    resolve_installation_path,
    resolve_library_roots_path,
    write_installation_descriptor,
)
ORIENT_SCHEMA = "paos-orient/v1"
INBOX_SCHEMA = "paos-inbox/v1"
from paos_agent_numbers import (
    NumbersProblem,
    agent_id_for_staff_number,
    allocate_number,
    load_numbers,
    resolve_numbers_path,
    staff_number as agent_staff_number,
)
from paos_contact import (  # noqa: E402
    CONTACT_SCHEMA,
    build_team_rows,
    summarize_team_row,
    team_member_statuses,
    parse_team_payload,
    runtime_contact,
)
from paos_cli_parser import build_parser
from paos_cat_cli import execute_cat  # noqa: E402
from paos_phase_cli import execute_phase  # noqa: E402
from paos_data_cli import execute_data
from paos_team_plan_cli import execute_team_actions
from paos_input_cleanup import execute_cleanup
from paos_todo import TodoProblem
from sqlite3 import Error as SqliteError
PEERS_SCHEMA = "paos-peers/v2"

from paos_orient import (
    _orient_source_root, _orient_library_roots, _orient_next_action,
    _todo_current_view, _todo_open_tasks, _orient_todo_contract_issues, render_orient,
    read_recovery_inputs, render_recovery_read,
)


class CliError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        error_code: str = "",
        hint: str = "",
        details: dict[str, Any] | None = None,
        operation_id: str | None = None,
        revision: int | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.error_code = error_code
        self.hint = hint
        self.details = dict(details or {})
        self.operation_id = operation_id
        self.revision = revision

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": False,
            "error": str(self),
            "error_code": self.error_code or "cli_error",
            "hint": self.hint,
            "details": self.details,
        }
        if self.status is not None:
            result["status"] = self.status
        if self.operation_id:
            result["operation_id"] = self.operation_id
        if self.revision is not None:
            result["revision"] = self.revision
        return result


class RestClient:
    def __init__(self, base_url: str, timeout: float = 8.0, *, service: str = "PAOS"):
        self.base_url = normalize_base_url(base_url, "base URL")
        self.timeout = timeout
        self.service = service

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            body: dict[str, Any] = {}
            try:
                candidate = json.loads(raw)
                if isinstance(candidate, dict):
                    body = candidate
            except json.JSONDecodeError:
                pass
            error = body.get("error")
            message = str(error.get("message") if isinstance(error, dict) else error or raw or exc)
            details = body.get("details")
            if not isinstance(details, dict):
                details = {}
            raise CliError(
                message,
                status=exc.code,
                error_code=str(error.get("code") if isinstance(error, dict) else body.get("error_code") or "http_error"),
                hint=str(body.get("hint") or ""),
                details=details,
            ) from exc
        except URLError as exc:
            raise CliError(
                f"{self.service} unreachable: {exc.reason}",
                error_code="unreachable",
                hint=f"Check that {self.service} is running and that the configured base URL is reachable.",
            ) from exc
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CliError(
                f"{self.service} returned non-JSON response",
                error_code="invalid_response",
            ) from exc
        if not isinstance(body, dict):
            raise CliError(
                f"{self.service} returned a non-object JSON response",
                error_code="invalid_response",
            )
        return body


def normalize_base_url(value: str, label: str) -> str:
    text = str(value or "").strip().rstrip("/")
    parsed = urlsplit(text)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise CliError(
            f"{label} must be an http(s) origin such as http://127.0.0.1:8766",
            error_code="invalid_base_url",
        )
    return f"{parsed.scheme}://{parsed.netloc}"


def _decode_stdin_bytes(data: bytes, label: str) -> str:
    """Decode native CLI stdin without inheriting surrogateescape artifacts.

    UTF-8 is the PAOS interchange default. Common Windows native-pipe
    encodings are accepted only as strict fallbacks when the bytes are not
    valid UTF-8.
    """
    if not data:
        return ""

    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass

    candidates: list[str] = ["utf-8"]
    stream_encoding = str(getattr(sys.stdin, "encoding", "") or "").strip()
    if stream_encoding:
        candidates.append(stream_encoding)
    try:
        preferred = locale.getpreferredencoding(False)
    except Exception:
        preferred = ""
    if preferred:
        candidates.append(preferred)
    if os.name == "nt":
        candidates.append("mbcs")

    seen: set[str] = set()
    for encoding in candidates:
        key = encoding.lower().replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        try:
            return data.decode(encoding, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue

    raise CliError(
        f"Cannot decode {label} from stdin as UTF-8/native Windows text",
        error_code="text_input_encoding_error",
        hint="Pipe UTF-8 text or use @FILE with a UTF-8 file.",
    )


def _read_stdin_text(label: str) -> str:
    stream = sys.stdin
    binary = getattr(stream, "buffer", None)
    if binary is not None:
        try:
            data = binary.read()
        except OSError as exc:
            raise CliError(
                f"Cannot read {label} from stdin",
                error_code="text_input_error",
            ) from exc
        return _decode_stdin_bytes(data, label)

    # StringIO/test/custom streams have no binary buffer. If a text wrapper
    # already produced surrogateescape code points, recover the original
    # bytes and run them through the same strict decoder.
    text = stream.read()
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        encoding = str(getattr(stream, "encoding", "") or "utf-8")
        try:
            data = text.encode(encoding, errors="surrogateescape")
        except (LookupError, UnicodeEncodeError) as exc:
            raise CliError(
                f"Cannot recover {label} stdin bytes",
                error_code="text_input_encoding_error",
            ) from exc
        return _decode_stdin_bytes(data, label)
    return text


def text_arg(value: str | None, label: str, *, required: bool = False) -> str:
    """Resolve one text argument from literal text, @FILE, or '-' stdin."""
    if value is None:
        text = ""
    else:
        raw = str(value)
        if raw == "-":
            text = _read_stdin_text(label)
        elif raw.startswith("@@"):
            text = raw[1:]
        elif raw.startswith("@"):
            path = Path(raw[1:]).expanduser()
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise CliError(
                    f"Cannot read {label} from {path}",
                    error_code="text_input_error",
                ) from exc
        else:
            text = raw
    text = text.strip()
    if required and not text:
        raise CliError(
            f"{label} cannot be empty",
            error_code="text_input_error",
        )
    return text


def todo_text_arg(value: str | None, label: str, *, required: bool = False) -> str:
    """Resolve TODO payload without normalizing line endings or outer whitespace."""
    if value is None:
        text = ""
    else:
        raw = str(value)
        if raw == "-":
            text = _read_stdin_text(label)
        elif raw.startswith("@@"):
            text = raw[1:]
        elif raw.startswith("@"):
            path = Path(raw[1:]).expanduser()
            try:
                text = path.read_bytes().decode("utf-8")
            except OSError as exc:
                raise CliError(
                    f"Cannot read {label} from {path}",
                    error_code="text_input_error",
                ) from exc
            except UnicodeError as exc:
                raise CliError(
                    f"Cannot decode {label} from {path} as UTF-8",
                    error_code="text_input_encoding_error",
                ) from exc
        else:
            text = raw
    if required and not text.strip():
        raise CliError(
            f"{label} cannot be empty",
            error_code="text_input_error",
        )
    return text


def get_session_detail(registry, project_id, session_id):
    project = registry.read(project_id)
    session = next((item for item in project["sessions"] if item["id"] == session_id), None)
    if session is None:
        raise CliError("工位成员未登记。", error_code="home_agent_unknown")
    return {"session": session, "project_revision": project.get("revision")}


def find_by_id(
    items: list[dict[str, Any]], object_id: str, label: str
) -> dict[str, Any]:
    for item in items:
        if item.get("id") == object_id:
            return item
    raise CliError(
        f"{label} not found: {object_id}",
        error_code="not_found",
    )


def _read_orient_inputs(
    registry: ProjectRegistry,
    project_id: str,
    agent_id: str,
    *,
    root_override: str | None,
    installation_path: Path,
) -> dict[str, Any]:
    project = registry.read(project_id)
    if not isinstance(project, dict):
        raise CliError("Project response is missing project", error_code="invalid_response")
    detail = get_session_detail(registry, project_id, agent_id)
    session = detail.get("session")
    if not isinstance(session, dict):
        raise CliError("Session Detail is missing session", error_code="invalid_response")

    root_raw = str(root_override or project.get("root_path") or "").strip()
    root = (
        Path(posix_windows_drive_locator(root_raw)).expanduser()
        if root_raw
        else None
    )
    issues: list[dict[str, str]] = []
    workstation_view: dict[str, Any] = {}
    if root is None:
        issues.append(
            {
                "kind": "project_root_missing",
                "detail": "Project 未登记 root_path，且未提供 --root；固定工位不可读。",
            }
        )
    else:
        try:
            workstation_view = read_fixed_workstation(
                root, agent_id, tolerate_todo_errors=True
            )
        except WorkstationProblem as problem:
            issues.append(
                {
                    "kind": "workstation",
                    "code": str(problem.code),
                    "detail": f"固定工位不可读（{problem.code}）：{problem}",
                }
            )
            workstation = root / "Workstations" / agent_id
            workstation_view = {
                "workstation_path": str(workstation),
                "entry_path": str(workstation / "ENTRY.md"),
                "entry_exists": (workstation / "ENTRY.md").is_file(),
                "todo_path": str(workstation / "TODO.md"),
                "todo": {},
                "todo_error": {"code": problem.code, "detail": str(problem)},
                "mailbox": {},
            }

    todo = workstation_view.get("todo") if isinstance(workstation_view.get("todo"), dict) else {}
    todo_error = workstation_view.get("todo_error")
    contract_issues = (
        _orient_todo_contract_issues(todo, project_id, agent_id)
        if workstation_view and not todo_error
        else []
    )
    todo_trusted = bool(workstation_view) and not bool(todo_error) and not contract_issues
    current = _todo_current_view(todo) if todo_trusted else {}
    open_tasks = _todo_open_tasks(todo) if todo_trusted else []
    if todo_error:
        issues.append(
            {
                "kind": "todo_read",
                "code": str(todo_error.get("code") or "todo_unavailable"),
                "detail": str(todo_error.get("detail") or "固定工位 TODO 不可读取。"),
            }
        )
    if contract_issues:
        issues.append(
            {
                "kind": "todo_contract",
                "code": "todo_contract_invalid",
                "detail": "TODO 当前区格式或身份不完整；仍显示固定工位 ENTRY，不从 TODO 历史推断下一步。",
            }
        )

    try:
        installation = load_installation_descriptor(installation_path)
    except InstallationProblem as problem:
        installation = None
        issues.append(
            {
                "kind": "installation_descriptor_invalid",
                "code": problem.code,
                "detail": str(problem),
            }
        )
    installation_roots = _orient_library_roots(installation, issues)
    source_root = _orient_source_root(installation, issues)
    workstation_mailbox = workstation_view.get("mailbox") or {}
    mail_count = int(workstation_mailbox.get("message_count") or 0)
    unhandled_mail_count = 0
    if root is not None and workstation_mailbox.get("ready"):
        try:
            if todo.get("schema") == "paos-todo/v4":
                mail_listing = attention_list_project_mail_inputs(
                    root=root,
                    project=project,
                    agent_id=agent_id,
                )
                mail_count = int(mail_listing.get("count") or 0)
                unhandled_mail_count = int(
                    mail_listing.get("unresolved_count")
                    if mail_listing.get("unresolved_count") is not None
                    else mail_listing.get("pending_count") or 0
                )
            else:
                mail_listing = list_mail(root, agent_id)
                mail_count = int(mail_listing.get("count") or 0)
                unhandled_mail_count = int(mail_listing.get("unhandled_count") or 0)
                for item in mail_listing.get("items") or []:
                    if isinstance(item, dict) and item.get("handling_error"):
                        issues.append(
                            {
                                "kind": "mail_handling_record",
                                "detail": str((item.get("handling_error") or {}).get("detail") or "Mail handled 记录无效。"),
                            }
                        )
        except (MailProblem, AttentionServiceProblem) as problem:
            issues.append(
                {
                    "kind": "durable_mail",
                    "code": str(getattr(problem, "code", "mail_unavailable")),
                    "detail": str(problem),
                }
            )
            unhandled_mail_count = mail_count
    project_root = str(root) if root is not None else ""
    payload = {
        "ok": True,
        "schema": ORIENT_SCHEMA,
        "project_revision": project.get("revision"),
        "identity": {
            "project_id": project_id,
            "project_name": project.get("name"),
            "agent_id": agent_id,
            "identity_id": session.get("identity_id"),
            "agent_label": session.get("agent_label"),
            "status": session.get("status"),
            "registered_home": agent_id in set(project.get("homes") or []),
        },
        "project": {
            "root_path": project_root,
            "source_root": source_root,
            "library_roots": installation_roots,
        },
        "entry": {
            "path": workstation_view.get("entry_path", ""),
            "available": bool(workstation_view.get("entry_exists")),
        },
        "todo": {
            "workstation_path": workstation_view.get("workstation_path", ""),
            "path": workstation_view.get("todo_path", ""),
            "schema": todo.get("schema", ""),
            "trusted": todo_trusted,
            "current": current,
            "open_tasks": open_tasks,
            "counts": todo.get("counts") or {},
            "missing_sections": todo.get("missing_sections") or [],
            "issues": contract_issues,
            "read_error": todo_error,
        },
        "communication": {
            "durable_mail": {
                "state": "ready" if workstation_mailbox.get("ready") else "unavailable",
                "count": mail_count,
                "unhandled_count": unhandled_mail_count,
                "path": workstation_mailbox.get("path", ""),
            },
        },
        "runtime_reachability": "unknown",
        "inconsistencies": issues,
        "next_action": _orient_next_action(
            unhandled_mail_count,
            current,
            open_tasks,
            todo_trusted,
        ),
        "expand": {
            "inbox": f"paos inbox {project_id} {agent_id}",
            "project": f"paos project show {project_id}",
        },
    }
    return payload


def _execute_orient_read(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path,
) -> Any:
    """Short read-only path: resolve Home and read the five originals only."""
    project = registry.read(args.project_id)
    root_raw = str(args.root or project.get("root_path") or "").strip()
    if not root_raw:
        raise CliError("Project 未登记 root_path，无法读取恢复原文。",
                       error_code="orient_project_root_missing")
    root = Path(posix_windows_drive_locator(root_raw)).expanduser()
    try:
        ref = project_agent_home(project=project, agent_id=args.agent_id,
                                 root_override=str(root), require_existing=True)
    except HomeProblem as problem:
        raise CliError(str(problem), error_code=getattr(problem, "code", "home_unavailable"),
                       details=getattr(problem, "details", {})) from problem
    home = Path(ref["home_path"])
    recovery = read_recovery_inputs(project_root=root, home_path=home)
    failed = [item for item in recovery["documents"]
              if not item["present"] and item["state"] != "optional_missing"]
    if failed:
        detail = [{"key": item.get("key"), "label": item.get("label"),
                   "path": item["path"], "state": item.get("state"), "error": item.get("error")}
                  for item in failed]
        raise CliError(
            "恢复原文缺失或不可读：" + ", ".join(item["path"] for item in failed),
            error_code="orient_read_source_unavailable",
            details={"documents": detail},
        )
    payload = {
        "ok": True,
        "schema": ORIENT_SCHEMA,
        "identity": {
            "project_id": args.project_id,
            "agent_id": args.agent_id,
            "registered_home": args.agent_id in set(project.get("homes") or []),
        },
        "project": {"root_path": str(root)},
        "recovery": recovery,
    }
    label = agent_staff_number(
        args.agent_id,
        explicit_path=str(getattr(args, "agent_numbers_file", None) or ""),
        installation_path=installation_path,
    )
    if label:
        payload["identity"]["staff_number"] = label
        payload["staff_number"] = label
    receiver = None
    if getattr(args, "resume_owner", False):
        payload.update(_resume_owner(installation_path, ref))
        receiver = payload["receiver_preparation"]
    if args.json_output:
        return payload
    originals = render_recovery_read(payload)
    if hints := payload.get("closeout_hints"):
        from paos_mint_closeout import render_hints
        originals += "\n\n" + render_hints(hints)
    return f"{receiver['systemMessage']}\n\n{originals}" if receiver else originals


def _resume_owner(installation_path, home):
    receiver = _prepare_resume_receiver(installation_path, home)
    result = {"receiver_preparation": receiver}
    if receiver["ok"]:
        from paos_mint_closeout import on_resume

        data = effective_data_root(load_installation_descriptor(installation_path))
        if hints := on_resume(data, home):
            result["closeout_hints"] = hints
    return result


def _prepare_resume_receiver(installation_path, home):
    from codex_receiver_session_start import prepare_current
    from wakeup_native.codex_receiver import ReceiverError

    try:
        message = prepare_current(installation_path=installation_path, expected_home=home)
    except (ReceiverError, InjectionError, InstallationProblem, AttentionServiceProblem,
            HomeProblem, RegistryProblem, WorkstationProblem, OSError, ValueError, KeyError) as problem:
        message = f"receiver_prepare_unavailable: {getattr(problem, 'code', str(problem))}"
    return {
        "ok": message.startswith(("receiver_prepare_started:", "receiver_prepare_reused:")),
        "systemMessage": message,
    }


def execute_orient(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path,
) -> Any:
    if getattr(args, "resume_owner", False):
        if args.root:
            raise CliError("复工使用本人登记的 Project root。", error_code="orient_resume_root_override")
        return _execute_orient_read(args, registry, installation_path)
    if getattr(args, "read_originals", False):
        return _execute_orient_read(args, registry, installation_path)
    payload = _read_orient_inputs(
        registry,
        args.project_id,
        args.agent_id,
        root_override=args.root,
        installation_path=installation_path,
    )
    label = agent_staff_number(
        args.agent_id,
        explicit_path=str(getattr(args, 'agent_numbers_file', None) or ''),
        installation_path=installation_path,
    )
    if label:
        payload["identity"]["staff_number"] = label
        payload["staff_number"] = label
    return payload if args.json_output else render_orient(payload)


def execute_status(args, registry, installation_path):
    """工位事实 + Contact；不查询已经退出包的 Core HTTP 服务。"""
    view = _read_orient_inputs(registry, args.project_id, args.agent_id,
                               root_override=args.root, installation_path=installation_path)
    root = Path(view["project"]["root_path"])
    result = {"ok": view["ok"], "schema": "paos-status/v2", "work": view,
              "contact": runtime_contact(root, args.agent_id, installation_path=installation_path),
              "backend": "local_files", "http_service_required": False}
    if args.message_id:
        result["delivery"] = dispatch_status(root, args.message_id,
            installation_path=installation_path, project_id=args.project_id,
            registry_lookup=_registry_authoritative_or_none(str(installation_path)))
    return result


def _remind_via_native(
    *,
    root: Path,
    project: dict[str, Any],
    agent_id: str,
    message_id: str,
    sender_id: str,
    subject: str,
    installation_path: Path | None = None,
) -> dict[str, Any]:
    """按本安装的 Home 登记和中央 Contact 向原会话显式提醒一次。"""
    installation_path = installation_path or resolve_installation_path(None)
    route = _rooter_home_root(installation_path)
    if route and agent_id == route[0]:
        # Rooter 身份来自本安装，运行入口走同一 Data Store。
        return _inject_from_contact_store(
            route[1],
            installation_path=installation_path,
            agent_id=agent_id,
            message_id=message_id,
            sender_id=sender_id,
            subject=subject,
        )
    if agent_id == "rooter-001":
        return {
            "agent_id": agent_id,
            "state": "manual_required",
            "reason": (
                "Rooter Home 未在本安装登记（installation descriptor 无 "
                "rooter_home）；不伪造 cross-Installation 目标。"
            ),
        }
    invoked_members = {
        str(s.get("id") or "")
        for s in (project.get("sessions") or [])
        if isinstance(s, dict)
    }
    is_cross_project = agent_id not in invoked_members
    contact_home_root = None
    if is_cross_project:
        # 先核对跨项目工位属于所选安装，再使用中央 Contact。
        # registry Home 提供真实 project_root（Windows C:/ 形态），按现有
        # posix_windows_drive_locator 转换为实际可读取的真实磁盘定位。
        try:
            home_ref = resolve_home_by_registry(agent_id, installation_file=str(installation_path))
            project_root_text = str(home_ref.get("project_root") or "").strip()
            contact_home_root = (
                Path(posix_windows_drive_locator(project_root_text))
                if project_root_text else None
            )
        except AttentionServiceProblem as problem:
            return {
                "agent_id": agent_id,
                "state": "manual_required",
                "reason": f"跨 Project Home 未能按 registry 解析：{problem}",
            }
        if contact_home_root is None or not contact_home_root.is_dir():
            return {
                "agent_id": agent_id,
                "state": "manual_required",
                "reason": "跨 Project Home 的 Contact 文件目录真实不存在。",
            }
    else:
        # 本 Project：execute_agent 已经拿到真实 root；无需读全局 registry。
        contact_home_root = Path(root)
    return _inject_from_contact_store(
        contact_home_root,
        installation_path=installation_path,
        agent_id=agent_id,
        message_id=message_id,
        sender_id=sender_id,
        subject=subject,
    )


def _inject_from_contact_store(
    contact_home_root: Path,
    *,
    agent_id: str,
    message_id: str,
    sender_id: str,
    subject: str,
    installation_path: Path | None = None,
) -> dict[str, Any]:
    targets = load_native_targets(contact_home_root, installation_path=installation_path) or {}
    target = _native_target_for_home(targets, agent_id, installation_path)
    source = "mail:" + message_id
    message = f"{sender_id} 发来新消息：{subject}\n请读原信，接着处理。\n（原信：{message_id}）"
    return deliver(delivery_data(contact_home_root, installation_path), agent_id, source, target,
                   message, source_refs=(source,), sender=native_inject)


def _mail_item_pending(item: dict[str, Any]) -> bool:
    if str(item.get("input_state") or "") in {"pending", "handled"}:
        return str(item.get("input_state")) == "pending"
    return not bool(item.get("handled"))


def _rank_inbox_mail_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pending input first, both groups newest-first by created_at."""

    def newest_first(item: dict[str, Any]) -> str:
        return str(item.get("created_at") or "")

    pending = sorted(
        (item for item in items if _mail_item_pending(item)),
        key=newest_first,
        reverse=True,
    )
    handled = sorted(
        (item for item in items if not _mail_item_pending(item)),
        key=newest_first,
        reverse=True,
    )
    return pending + handled


def execute_inbox(
    args: argparse.Namespace,
    registry: ProjectRegistry,
) -> Any:
    project = registry.read(args.project_id)
    if not isinstance(project, dict):
        raise CliError("Project response is missing project", error_code="invalid_response")
    get_session_detail(registry, args.project_id, args.agent_id)
    root_raw = str(args.root or project.get("root_path") or "").strip()
    durable_mail: dict[str, Any] = {
        "state": "unavailable",
        "path": "",
        "count": 0,
        "items": [],
    }
    if root_raw:
        root = Path(posix_windows_drive_locator(root_raw)).expanduser()
        try:
            workstation = read_fixed_workstation(
                root,
                args.agent_id,
                tolerate_todo_errors=True,
            )
            todo_schema = str((workstation.get("todo") or {}).get("schema") or "")
            if todo_schema == "paos-todo/v4":
                listed = attention_list_project_mail_inputs(
                    root=root,
                    project=project,
                    agent_id=args.agent_id,
                )
                pending_count = int(
                    listed.get("unresolved_count")
                    if listed.get("unresolved_count") is not None
                    else listed.get("pending_count") or 0
                )
                path_value = str(root / "Workstations" / args.agent_id / "mailbox")
            else:
                listed = list_mail(root, args.agent_id)
                pending_count = int(listed.get("unhandled_count") or 0)
                path_value = str(listed.get("mailbox_path") or "")
            ranked = _rank_inbox_mail_items(listed.get("items", []) or [])
            shown = ranked[:6]
            pending_shown = sum(1 for item in shown if _mail_item_pending(item))
            durable_mail = {
                "state": "ready",
                "path": path_value,
                "count": listed.get("count", 0),
                "unhandled_count": pending_count,
                "items": shown,
                "items_shown": len(shown),
                "unhandled_hidden": max(0, pending_count - pending_shown),
                "omitted": max(0, int(listed.get("count", 0)) - 6),
                "ordering": "pending first, then by created_at descending",
                "expand_with": f"paos mail list {args.project_id} {args.agent_id}",
            }
        except (MailProblem, AttentionServiceProblem, WorkstationProblem) as problem:
            durable_mail.update(
                {
                    "state": "missing" if problem.code == "mailbox_missing" else "unreadable",
                    "error_code": problem.code,
                    "detail": str(problem),
                    "path": (problem.details or {}).get("path", ""),
                }
            )
    else:
        durable_mail["detail"] = "Project 未登记 root_path，且未提供 --root。"

    payload = {
        "ok": durable_mail["state"] == "ready",
        "schema": INBOX_SCHEMA,
        "project_id": args.project_id,
        "agent_id": args.agent_id,
        "project_revision": project.get("revision"),
        "durable_mail": durable_mail,
        "runtime_reachability": {"state": "unknown", "checked": False},
        "message_consumption": {"state": "not_observed", "source": "inbox read does not inspect CAT Exchanges or native Runtime turns"},
        "business_result_delivery": {"state": "not_inferred"},
        "business_acceptance": {"state": "not_inferred"},
        "expand": {
            "mail_list": f"paos mail list {args.project_id} {args.agent_id}",
            "project": f"paos project show {args.project_id}",
        },
    }
    if args.json_output:
        return payload
    lines = [
        f"PAOS inbox — {args.agent_id} @ {args.project_id}",
        f"Durable Workstation Mail: {durable_mail.get('state')} ({durable_mail.get('count', 0)})；未处理 {durable_mail.get('unhandled_count', 0)}；其余用 {durable_mail.get('expand_with', 'paos mail list …')} 查看",
        "Runtime reachability: unknown (not probed)",
        "Message consumption/reply: not observed by this read",
        "Business result delivery/acceptance: not inferred from Mail presence",
    ]
    for item in durable_mail.get("items") or []:
        marker = " [未处理]" if _mail_item_pending(item) else ""
        lines.append(f"  Mail{marker} · {item.get('message_id')}: {item.get('subject') or ''}")
    if durable_mail.get("omitted"):
        lines.append(
            f"  …其余 {durable_mail['omitted']} 封用 {durable_mail.get('expand_with', 'paos mail list …')} 查看"
            f"（未处理隐藏 {durable_mail.get('unhandled_hidden', 0)} 封）"
        )
    return "\n".join(lines)


def _roster_root(
    args: argparse.Namespace,
    registry: ProjectRegistry,
) -> tuple[Path, dict[str, Any]]:
    project = registry.read(args.project_id)
    root_raw = str(getattr(args, "root", None) or project.get("root_path") or "").strip()
    if not root_raw:
        raise CliError(
            "未提供 --root，且 Project 没有 root_path；无法定位 Workstations。",
            error_code="contact_project_root_missing",
        )
    root = Path(posix_windows_drive_locator(root_raw)).expanduser()
    return root, project


def _apply_fresh_probe(root: Path, entry: dict[str, Any]) -> None:
    """Workless: no automatic probing；状态保持 never probed。"""
    runtime = entry["runtime_contact"]
    runtime.update({"state_basis": "probe_never_run", "checked_at": None})


def _installation_support_contacts(registry: ProjectRegistry,
                                   numbers_map: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Expose the registered Rooter locator, not a fake Project member or live status."""
    descriptor = load_installation_descriptor(registry.installation_path)
    raw = str(descriptor.get("rooter_home") or "").strip()
    if not raw:
        return []
    home = Path(posix_windows_drive_locator(raw)).expanduser()
    entry = home / "ENTRY.md"
    rooter_label = (numbers_map or {}).get("rooter-001") or "rooter-001"
    return [{
        "agent_id": "rooter-001",
        "home_kind": "rooter",
        "scope": "installation",
        "purpose": "安装、Runtime 入口与恢复维护",
        "home_path": str(home),
        "entry_path": str(entry),
        "entry_exists": entry.is_file(),
        "runtime_state": "not_probed",
        "send_hint": f"agent send <本人项目ID> --to {rooter_label} --remind",
        "contact_hint": f"wake status rooter {rooter_label}",
    }]


def execute_team(
    args: argparse.Namespace,
    registry: ProjectRegistry,
) -> Any:
    root, project = _roster_root(args, registry)
    numbers_map = _staff_numbers_map(args)
    agents = build_team_rows(project, root, installation_path=registry.installation_path, numbers_map=numbers_map)["agents"]
    if bool(getattr(args, "summary", False)):
        statuses = team_member_statuses(
            str(root / "TEAM.md"), [str(entry.get("agent_id") or "") for entry in agents],
            numbers_map=numbers_map)
        agents = [summarize_team_row(entry, statuses) for entry in agents]
    for entry in agents:
        if bool(getattr(args, "probe", False)):
            _apply_fresh_probe(root, entry)
    installation = load_installation_descriptor(registry.installation_path)
    payload = {
        "ok": True,
        "schema": CONTACT_SCHEMA,
        "project_id": args.project_id,
        "agent_id": args.agent_id,
        "roster_filter": "fixed_workstation",
        "roster_scope": "project_registry",
        "agents": agents,
        "coordinator_home_id": project.get("coordinator_home_id"),
        "team_source": {"path": str(root / "TEAM.md"), "exists": (root / "TEAM.md").is_file()},
        "installation_support": _installation_support_contacts(registry, numbers_map),
        "meta": {
            "backend": "local_files",
            "installation": installation,
            "note": (
                "TEAM=长期固定工位名册，与 Session 状态分离；本读面不探测原生 Runtime，"
                "--probe 是兼容性 no-op；Contact 只显示已登记的事实，不据此声称在线或实际接手。"
                "人工打开会话与实际提醒分开；本命令不启动 Harness。"
            ),
        },
    }
    if bool(getattr(args, "summary", False)):
        payload["summary"] = True
    if args.json_output:
        return payload
    return render_contact(
        payload, include_self=True,
        subject_label=numbers_map.get(str(args.agent_id)) or "员工号未登记")


def execute_peers(args: argparse.Namespace, registry: ProjectRegistry) -> Any:
    root, project = _roster_root(args, registry)
    numbers_map = _staff_numbers_map(args)
    # peers 与 team 共用 TEAM 长期固定工位名册（fixed_workstation 接线），
    # 排除请求本人；既有 JSON 读面键保留。Session 状态退为历史事实
    # （completed/abandoned 但正式 Home 在 → 仍列出）；名册在场不冒称在线
    # （无 --probe 不探测/启动模型、online 状态保持未知）。读面不写数据。
    roster = build_team_rows(project, root, installation_path=registry.installation_path, numbers_map=numbers_map)["agents"]
    if bool(getattr(args, "summary", False)):
        statuses = team_member_statuses(
            str(root / "TEAM.md"), [str(entry.get("agent_id") or "") for entry in roster],
            numbers_map=numbers_map)
        roster = [summarize_team_row(entry, statuses) for entry in roster]
    peers: list[dict[str, Any]] = [
        entry
        for entry in roster
        if str(entry.get("agent_id") or "") != str(args.agent_id)
    ]
    if bool(getattr(args, "probe", False)):
        for entry in peers:
            _apply_fresh_probe(root, entry)
    payload = {
        "ok": True,
        "schema": PEERS_SCHEMA,
        "project_id": args.project_id,
        "agent_id": args.agent_id,
        "roster_filter": "fixed_workstation",
        "roster_scope": "project_registry",
        "peers": peers,
        "coordinator_home_id": project.get("coordinator_home_id"),
        "team_source": {"path": str(root / "TEAM.md"), "exists": (root / "TEAM.md").is_file()},
        "installation_support": _installation_support_contacts(registry, numbers_map),
    }
    if bool(getattr(args, "summary", False)):
        payload["summary"] = True
    if args.json_output:
        return payload
    return render_contact(
        payload, include_self=False,
        subject_label=numbers_map.get(str(args.agent_id)) or "员工号未登记")


def _staff_numbers_map(args: argparse.Namespace) -> dict[str, str]:
    """Read-only staff-number lookup for contact rows; unknown agents stay blank."""
    try:
        resolved_installation_path = resolve_installation_path(
            getattr(args, "installation_file", None)
        )
        numbers_path = resolve_numbers_path(
            getattr(args, "agent_numbers_file", None),
            resolved_installation_path,
        )
        from paos_agent_numbers import load_numbers

        return load_numbers(numbers_path)
    except Exception:
        return {}


def render_contact(payload: dict[str, Any], *, include_self: bool,
                   subject_label: str = "") -> str:
    label = "team" if (payload.get("schema") or "") == CONTACT_SCHEMA else "peers"
    agents = payload.get("agents") if include_self else (payload.get("peers") or [])
    body = dict(payload)
    body["agents"] = agents
    body["agent_id"] = payload.get("agent_id")
    filter_note = payload.get("roster_filter") or "unknown"
    lines = [
        f"PAOS {label} — {subject_label or payload.get('agent_id')} @ {payload.get('project_id')}",
        f"Roster ({filter_note}): {len(agents)}",
    ]
    parse_team_payload(body, lines)
    source = payload.get("team_source") or {}
    if source.get("path"):
        lines.append(f"TEAM roles source: {source['path']} (exists={source.get('exists', False)})")
    for support in payload.get("installation_support") or []:
        lines.append(
            f"Installation support: {support['agent_id']} ({support['purpose']}); "
            f"ENTRY={support['entry_path']} (exists={support['entry_exists']}); "
            f"contact={support['contact_hint']}; runtime={support['runtime_state']}"
        )
    meta = payload.get("meta") or {}
    installation = meta.get("installation") or {}
    if isinstance(installation, dict) and installation:
        lines.append(f"Installation locator: {installation.get('path') or 'not configured'}")
        if installation.get("source_root"):
            lines.append(f"Source root: {installation.get('source_root')}")
    note = str(meta.get("note") or "")
    if note:
        lines.append(f"Note: {note}")
    return "\n".join(lines)


def _validate_new_staff_homes(registry: ProjectRegistry, project_id: str, homes: list[str],
                              installation_path: Path) -> None:
    staff = {home for home in homes if re.fullmatch(r"S\d{3,}", home)}
    if not staff:
        return
    numbers = load_numbers(resolve_numbers_path(None, installation_path))
    directory = registry._path(project_id).parent
    existing = set()
    for path in directory.glob("*.json"):
        registered = staff.intersection(registry.read_record(path.stem)["homes"])
        if registered and path.stem == project_id:
            existing.update(registered)
        elif registered:
            raise CliError(f"员工号已在项目 {path.stem}：{', '.join(sorted(registered))}",
                           error_code="staff_home_already_registered")
    reserved = (staff - existing).intersection(label for home, label in numbers.items() if home != label)
    if reserved:
        raise CliError(f"员工号已分配给原工位：{', '.join(sorted(reserved))}",
                       error_code="staff_home_requires_migration")


def _allocate_staff_number(args: argparse.Namespace, installation_path: Path) -> str:
    try:
        session_id = str(args.session_id or "").strip()
        numbers_path = resolve_numbers_path(
            getattr(args, "agent_numbers_file", None),
            installation_path,
        )
        if re.fullmatch(r"S\d{3,}", session_id):
            # New physical workstations are born with their global S number;
            # migrated staff already have that S as a value under the old key.
            # Do not add a duplicate S->S entry for them.
            if session_id in load_numbers(numbers_path).values():
                return session_id
            return allocate_number(numbers_path, session_id, explicit_label=session_id)
        return allocate_number(numbers_path, session_id)
    except NumbersProblem as exc:
        if getattr(exc, "code", None) == "agent_numbers_not_configured":
            return ""
        raise


def execute_workstation(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path,
) -> dict[str, Any]:
    """Create/read files for an already registered stable Home."""
    project = registry.read(args.project_id)
    root_raw = args.root or str(project.get("root_path") or "").strip()
    if not root_raw:
        raise CliError(
            "未提供 --root，且 Project 没有 root_path；无法选择工作区。",
            error_code="workstation_root_missing",
            hint="请显式传入 --root，或在 Project 中登记 root_path。",
        )
    root_raw = posix_windows_drive_locator(root_raw)
    root = Path(root_raw).expanduser()

    if args.workstation_command == "init":
        if getattr(args, "protocols_root", None):
            raise CliError(
                "--protocols-root 已退役；请指定实际 System/Guide 目录的 --guide-root。",
                error_code="workstation_protocols_root_retired",
            )
        detail = get_session_detail(registry, args.project_id, args.session_id)
        session = detail.get("session") or {}
        workflow_library = str(getattr(args, "workflow_library", None) or "")
        skill_library = str(getattr(args, "skill_library", None) or "")
        try:
            installation = load_installation_descriptor(installation_path)
            roots_path = resolve_library_roots_path(installation=installation)
            roots = load_library_roots(roots_path)
            if not workflow_library:
                workflow_library = str(roots.get("workflow_root") or "")
            if not skill_library:
                skill_library = str(roots.get("skill_root") or "")
            entry_args = dict(
                workflow_library=workflow_library,
                guide_root=str(getattr(args, "guide_root", None) or ""),
                entry_template=str(getattr(args, "entry_template", None) or ""),
                skill_library=skill_library,
                tool_index_ref=str(roots.get("tool_catalog") or ""),
                installation_file=str(installation_path),
                library_roots_config=str(roots_path),
                source_root=str(installation.get("source_root") or ""),
            )
            # Reject broken/missing templates before even allocating a number.
            render_fixed_entry(project=project, session=session,
                               workstation_path=root / "Workstations" / args.session_id,
                               **entry_args)
            staff = _allocate_staff_number(args, installation_path)
            result = ensure_fixed_workstation(
                root=root, project=project, session=session,
                objective=str(getattr(args, "objective", None) or ""),
                staff_number=staff, **entry_args,
            )
        except (WorkstationProblem, LibraryProblem, InstallationProblem) as problem:
            raise CliError(
                str(problem),
                error_code=getattr(problem, "code", "workstation_error"),
                details=problem.details,
            ) from None
        return {
            "ok": True,
            "schema": "paos-workstation-home/v1",
            **result,
        }

    if args.workstation_command == "show":
        try:
            result = read_fixed_workstation(root, args.session_id)
        except WorkstationProblem as problem:
            raise CliError(
                str(problem),
                error_code=problem.code,
                details=problem.details,
            ) from None
        return {
            "ok": True,
            "schema": "paos-workstation-home-view/v1",
            "project_id": args.project_id,
            "agent_id": args.session_id,
            **result,
        }

    if args.workstation_command == "guide-diff":
        try:
            result = build_guide_diff(
                Path(posix_windows_drive_locator(str(args.candidate))).expanduser(),
                canonical_src=Path(
                    posix_windows_drive_locator(str(args.canonical))
                ).expanduser(),
            )
        except GuideProblem as problem:
            raise CliError(
                str(problem), error_code=problem.code, details=problem.details
            ) from None
        return {"ok": True, **result}

def _home_uses_todo(root: Path, agent_id: str) -> bool:
    """Verify the registered v4 TODO marker; unknown Homes fail closed."""

    def _frontmatter_schema(raw: bytes) -> str:
        for line in raw.splitlines():
            text = line.decode("utf-8", "replace").strip()
            if text.startswith("schema:"):
                return text.split(":", 1)[1].strip().strip('"')
        return ""

    legacy_entry = root / ".paos" / "agents" / agent_id / "ENTRY.md"
    if legacy_entry.exists():
        raise WorkstationProblem(
            "workstation_dual_entry_detected",
            "同时发现 V1.1 固定工位与旧 .paos Agent ENTRY；拒绝静默选择入口。",
            {
                "legacy_entry_path": str(legacy_entry),
                "fixed_entry_path": str(root / "Workstations" / agent_id / "ENTRY.md"),
                "recovery": "运行 workstation init 完成旧生成入口退役；若旧文件含人为内容，先人工确认并移走。",
            },
        )
    todo_file = root / "Workstations" / agent_id / "TODO.md"
    if todo_file.is_symlink() or (not todo_file.is_file() and todo_file.exists()):
        raise WorkstationProblem(
            "workstation_todo_unreadable",
            f"固定工位 TODO.md 定位异常（符号链接/目录冲突），拒绝解读合同：{todo_file}",
            {"todo_path": str(todo_file)},
        )
    if not todo_file.is_file():
        raise WorkstationProblem("workstation_todo_missing", f"TODO 不存在：{todo_file}")
    try:
        raw = todo_file.read_bytes()[:4096]
    except OSError as exc:
        # 真实读取失败必须可定位拒绝，不得用 False 掩盖成 legacy。
        raise WorkstationProblem(
            "workstation_todo_unreadable",
            f"无法读取固定工位 TODO.md：{todo_file}",
            {"todo_path": str(todo_file), "reason": str(exc)},
        ) from exc
    schema = _frontmatter_schema(raw)
    if schema != "paos-todo/v4":
        raise WorkstationProblem("workstation_todo_schema_invalid", f"TODO 需要 paos-todo/v4，实际为 {schema or '缺失'}")
    return True


def _resolve_agent_identity(
    identity: str, *, installation_path: Path | None = None,
) -> dict[str, Any]:
    """Read-only identity entry for the independent CAT adapter.

    The CAT backend may ask with its historical `home_id` or the canonical
    S number. This returns the one registered Home and Project; it never
    creates a seat, a mapping, or a Runtime.
    """
    try:
        ref = resolve_home_by_registry(
            identity, installation_file=str(installation_path or "") or None)
    except AttentionServiceProblem as problem:
        raise CliError(str(problem), error_code=problem.code,
                       details=problem.details) from problem
    except HomeProblem as problem:
        raise CliError(str(problem), error_code=problem.code,
                       details=problem.details) from problem
    try:
        numbers = load_numbers(resolve_numbers_path(
            None, installation_path or Path(__file__).parent))
    except NumbersProblem as problem:
        raise CliError(f"员工号登记不可用：{problem}",
                       error_code=problem.code,
                       details=problem.details) from problem
    home_id = str(ref["home_id"])
    if home_id.upper().startswith("S") and home_id[1:].isdigit():
        staff_number = home_id
        aliases = sorted(
            key for key, value in numbers.items()
            if value.upper() == home_id.upper() and key != home_id)
    else:
        staff_number = str(numbers.get(home_id) or "")
        aliases = [home_id] if home_id in numbers else []
    if len(aliases) > 1:
        raise CliError(
            f"员工 {home_id} 对应多个历史 Home，无法给出唯一遗留别名：{aliases}",
            error_code="attention_recipient_home_ambiguous",
            details={"home_id": home_id, "matches": aliases},
        )
    return {
        "ok": True,
        "schema": "paos-agent-identity/v1",
        "input": identity,
        "home_id": home_id,
        "staff_number": staff_number,
        "legacy_home_id": aliases[0] if aliases else "",
        "project_id": ref["project_id"],
        "home_kind": ref["home_kind"],
        "home_path": ref["home_path"],
    }


def _resolve_staff_number_recipients(args: argparse.Namespace) -> list[str]:
    """Resolve S numbers through the registered local staff map.

    This is the one CLI identity boundary for normal Home and recipient
    parameters. Home ids stay machine locators; an explicit Sxxx token resolves
    through the current registry (or the still-registered old Home before
    migration). Unknown/ambiguous mappings raise instead of falling back.
    """
    installation_path = getattr(args, "installation_file", None) or resolve_installation_path()
    resolved: list[str] = []

    def _swap(token: str) -> str:
        token = str(token).strip()
        if token.upper().startswith("S") and token[1:].isdigit():
            # resolve_home_by_registry returns the real current Home: post-
            # migration Sxxx, or the still-registered old Home pre-migration.
            try:
                ref = resolve_home_by_registry(
                    token, installation_file=str(installation_path))
                return str(ref["home_id"])
            except AttentionServiceProblem as problem:
                # Preserve the CLI's existing precise number errors for an
                # unknown/history-only S. Broken number config is not caught.
                if problem.code != "attention_recipient_home_not_registered":
                    raise
                return agent_id_for_staff_number(
                    token,
                    explicit_path=getattr(args, "agent_numbers_file", None),
                    installation_path=installation_path)
        return token

    to_value = getattr(args, "to", None)
    if isinstance(to_value, list):
        args.to = [_swap(raw) for raw in list(to_value)]
        resolved = list(args.to)
    elif isinstance(to_value, (str, bytes)) and str(to_value or "").strip():
        args.to = _swap(str(to_value))
    agents = getattr(args, "agents", None)
    if isinstance(agents, list):
        args.agents = [_swap(raw) for raw in list(agents)]
    resolved_fields: dict[str, tuple[str, str]] = {}
    for field in ("agent_id", "session_id", "sender_id", "from_agent",
                  "home_id", "coordinator"):
        value = getattr(args, field, None)
        if isinstance(value, (str, bytes)) and str(value or "").strip():
            original = str(value).strip()
            mapped = _swap(original)
            setattr(args, field, mapped)
            if mapped != original and original.upper().startswith("S") and original[1:].isdigit():
                resolved_fields[field] = (original.upper(), mapped)
    args._staff_number_resolved = resolved_fields
    home_values = getattr(args, "home", None)
    if isinstance(home_values, list):
        args.home = [_swap(raw) for raw in list(home_values)]
    elif isinstance(home_values, (str, bytes)) and str(home_values or "").strip():
        original = str(home_values).strip()
        mapped = _swap(original)
        args.home = mapped
        if mapped != original and original.upper().startswith("S") and original[1:].isdigit():
            resolved_fields["home"] = (original.upper(), mapped)
    return resolved


def _validate_resolved_identity_subject(args: argparse.Namespace,
                                         registry: ProjectRegistry,
                                         installation_path: Path) -> None:
    """Reject a direct/resolved Home that is not currently registered.

    Sxxx maps through the installation SSOT; direct Home IDs are checked too, so
    a historical Home cannot bypass a normal read/wake command. Creation and
    explicit registration commands are excluded.
    """
    resolved_fields = getattr(args, "_staff_number_resolved", {}) or {}
    if args.command == "cat":
        home_pattern = re.compile(r"^(?:\d+-s\d+|rooter-001)$")
        for field in ("home", "sender_id"):
            value = str(getattr(args, field, "") or "").strip()
            entry = resolved_fields.get(field)
            if not value or not (entry or home_pattern.match(value)):
                continue
            label = entry[0] if entry else value
            try:
                resolve_home_by_registry(value, installation_file=str(installation_path))
            except (AttentionServiceProblem, HomeProblem, CliError) as exc:
                raise CliError(
                    f"员工号/Home {label} 未登记或已退役。",
                    error_code=("staff_number_history_unregistered" if entry else "home_agent_unknown"),
                    details={"staff_number": label, "agent_id": value},
                ) from exc
        return
    if args.command not in {"status", "orient", "inbox", "peers", "team", "wake"}:
        return
    home = str(getattr(args, "agent_id", "") or "").strip()
    if not home:
        return
    entry = resolved_fields.get("agent_id")
    label = entry[0] if entry else home
    error_code = "staff_number_history_unregistered" if entry else "home_agent_unknown"
    project_id = str(getattr(args, "project_id", "") or "").strip()
    if project_id == "rooter":
        route = _rooter_home_root(installation_path)
        if route and home == route[0]:
            return
        raise CliError(
            f"员工号/Home {label} 映射到 {home}，但不是本安装 Rooter Home。",
            error_code=error_code,
            details={"staff_number": label, "agent_id": home, "project_id": project_id},
        )
    try:
        project = registry.read(project_id)
    except (CliError, RegistryProblem):
        return
    # The installation Rooter may consult a registered roster without joining it.
    # This exception is only for reads of the registered project, never another path.
    if args.command in {"team", "peers"} and home == "rooter-001":
        route = _rooter_home_root(installation_path)
        override = getattr(args, "root", None)
        if override and Path(posix_windows_drive_locator(override)).expanduser().resolve() != Path(
                posix_windows_drive_locator(project["root_path"])).expanduser().resolve():
            raise CliError("Rooter 只读取项目登记目录。", error_code="project_root_mismatch")
        if route and route[1].is_dir():
            return
        raise CliError("本安装没有可用的 Rooter 工位。", error_code=error_code)
    if home not in set(project.get("homes") or []):
        raise CliError(
            f"员工号/Home {label} 映射到未登记 Home {home}；不能当普通未绑定目标。",
            error_code=error_code,
            details={"staff_number": label, "agent_id": home, "project_id": project_id},
        )


def _cross_project_target_lookup(
    registry: ProjectRegistry,
    root: Path,
    target_agent_id: str,
) -> Callable[[str], dict[str, Any]] | None:
    """Cross-project targeted CAT lookup: routes only when the recipient is
    a PRECISE registered member of its own project (deterministic `<pid>-sxxx`
    convention) whose registered Home actually exists — never a guessed
    home/participant.  paos-todo/v4 enforcement is done by the service
    (`_assert_home_current` → `attention_home_not_v4`), so callers verify
    membership + house existence only.  Returns a lookup callable or None
    (None => keep the invoked-project path unchanged)."""
    try:
        home_ref = resolve_home_by_registry(
            target_agent_id, installation_file=str(registry.installation_path))
        project_id = str(home_ref.get("project_id") or "")
        project = registry.read(project_id)
    except (CliError, AgentActivationProblem, AttentionServiceProblem, HomeProblem):
        # Non-project ids (rooter-001 etc.) never enter the cross-project
        # branch: keep the invoked-project path unchanged instead of leaking.
        return None
    if not isinstance(project, dict):
        return None
    sessions = [i for i in (project.get("sessions") or []) if isinstance(i, dict)]
    if not any(str(i.get("id") or "") == target_agent_id for i in sessions):
        return None
    # NOTE: v4 enforcement happens in the service (`_assert_home_current` raises
    # `attention_home_not_v4`), so non-v4 targets get the precise error code
    # instead of a misleading home_agent_unknown.
    return lambda _pid: project

def _recipient_contract(*, root: Path, recipients: list[str]) -> str:
    """Only the current Home contract is routable; unknown/missing Homes fail.

    No legacy mail/activation fallback is created for newly registered Homes.
    """
    if not recipients:
        return "empty"
    for agent_id in recipients:
        _home_uses_todo(root, agent_id)
    return "v4"


def _registered_rooter_home(
    installation_path: Path,
    *,
    home_id: str = "rooter-001",
    require_todo_current: bool = True,
) -> dict[str, Any]:
    try:
        descriptor = load_installation_descriptor(installation_path)
    except InstallationProblem as problem:
        raise CliError(
            str(problem),
            error_code=problem.code,
            details=problem.details,
        ) from None
    rooter_home = str(descriptor.get("rooter_home") or "").strip()
    if not descriptor.get("configured") or not rooter_home:
        raise CliError(
            "installation descriptor 未登记 Rooter Home。",
            error_code="rooter_home_not_registered",
            hint="先用 paos install configure --rooter-home <absolute-path> 登记。",
        )
    try:
        return attention_resolve_rooter_home(
            home_path=rooter_home,
            home_id=home_id,
            require_todo_current=require_todo_current,
        )
    except AttentionServiceProblem as problem:
        raise CliError(
            str(problem),
            error_code=problem.code,
            details=problem.details,
        ) from None


def _rooter_home_root(installation_path: Path) -> tuple[str, Path] | None:
    """Resolve the installation-registered Rooter Home as (home_id, real root).

    Returns None when the descriptor is unconfigured or has no rooter_home.
    Callers route wake/reminder by Home type instead of assuming a Project
    Session; this never fabricates a Rooter Home or its native-target store.
    """
    try:
        descriptor = load_installation_descriptor(installation_path)
    except InstallationProblem:
        return None
    if not descriptor.get("configured"):
        return None
    rooter_home = str(descriptor.get("rooter_home") or "").strip()
    if not rooter_home:
        return None
    root = Path(posix_windows_drive_locator(rooter_home)).expanduser()
    return ("rooter-001", root)


def _registry_authoritative_or_none(explicit_installation_file: str | None = None):
    """安装配置缺席（无描述文件）时返回 None：显式走既有桌面同 Project 合同。
    配置存在 → 返回 registry resolver；登记失败如实传播（不静默降级）。
    路径解析全部沿 paos_installation 既有服务工具，不在 CLI 里自建第二份
    安装/registry 目录判断。"""
    installation_path = resolve_installation_path(explicit_installation_file)
    if not installation_path.is_file():
        return None
    return lambda agent_id: resolve_home_by_registry(
        agent_id, installation_file=str(installation_path)
    )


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


def execute_agent(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path | None = None,
) -> dict[str, Any]:
    """让接收人有可追溯的原信，并按请求决定是否提醒原会话。

    发信和提醒有各自的回执。要判断同事是否接手，沿原号查认领记录。
    遇到宿主忙或失去响应，不要换一个消息号再发一封相同的信。
    """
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
    _resolve_staff_number_recipients(args)

    try:
        if args.agent_command == "send":
            frozen = resolve_recipients(
                project,
                recipients=list(args.to or []),
                broadcast=bool(args.broadcast),
                registry_lookup=_registry_authoritative_or_none(getattr(args, "installation_file", None)),
            )
            invoked_members = {
                str(item.get("id") or "")
                for item in (project.get("sessions") or [])
                if isinstance(item, dict)
            }
            local_recipients = [value for value in frozen if value in invoked_members]
            cross_present = len(local_recipients) < len(frozen)
            # 统一 S 号/跨 Project 合同：任一 recipient 经 registry 定位出
            # 对方真实 Home 时走 Home 轴服务路径（逐 recipient 分流：本 Project
            # 工位直接投递+Notice，跨 Project/Rooter 走 registry 外投）；纯本
            # Project 维持原 v3/legacy 合同判断。
            send_remind = bool(getattr(args, "remind", False))
            mail_sender_id = str(args.sender_id or "")
            lead_task = getattr(args, "task", None)
            if lead_task:
                from paos_stage import task_snapshot
                if args.sender_kind != "agent" or not mail_sender_id:
                    raise ValueError("分工须由负责人的 Agent 工位发出")
                lookup = _registry_authoritative_or_none(installation_path)
                if lookup is None:
                    raise ValueError("分工需要登记工位")
                lead_home = lookup(mail_sender_id)
                if lead_home["project_id"] and lead_home["project_id"] != args.project_id:
                    raise ValueError("发件工位不在本项目")
                if task_snapshot(lead_home, lead_task)[3]["state"] in {"done", "cancelled"}:
                    raise ValueError("已结束主线不能新增分工")
            mail_subject = text_arg(args.subject, "mail subject", required=True)
            normal_delivered = set()
            if cross_present or _recipient_contract(root=root, recipients=local_recipients or frozen) == "v4":
                send_result = {
                    "ok": True,
                    **attention_send_mail_source(
                        installation_path=installation_path,
                        root=root,
                        project=project,
                        subject=mail_subject,
                        body=text_arg(args.body, "mail body"),
                        recipients=list(args.to or []),
                        broadcast=bool(args.broadcast),
                        sender_kind=str(args.sender_kind or "human"),
                        sender_id=mail_sender_id,
                        message_id=str(args.message_id or ""),
                        request_activation=True,
                    ),
                }
            else:
                send_result = {
                    "ok": True,
                    **send_agent_mail(
                        installation_path=installation_path,
                        root=root,
                        project=project,
                        subject=mail_subject,
                        body=text_arg(args.body, "mail body"),
                        recipients=list(args.to or []),
                        broadcast=bool(args.broadcast),
                        sender_kind=str(args.sender_kind or "human"),
                        sender_id=mail_sender_id,
                        message_id=str(args.message_id or ""),
                    ),
                }
            message_id_used = str((send_result.get("mail") or {}).get("message_id") or "")
            if lead_task:
                from paos_task_links import READ_ERRORS
                try:
                    linked = track_sent_mail(root, args.project_id, message_id_used, lead_home, lead_task,
                                             lookup, installation_path, assign=True)
                except READ_ERRORS as error:
                    return {**send_result, "ok": False, "error_code": "assignment_link_pending",
                            "error": str(error), "message_id": message_id_used,
                            "next_action": f"paos mail track {args.project_id} {mail_sender_id} {message_id_used} --task {lead_task} --assign"}
                send_result["assignment"] = {k: v for k, v in linked.items() if k != "dispatch"}
            # 同一封信可能只送达了部分收件人。补投时只提醒本次新收到信的人，
            # 已收到信的项目成员和外部收件人都保留原回执，避免接到两次相同提醒。
            normal_delivered: set[str] = set()
            for entry in (send_result.get("mail") or {}).get("deliveries") or []:
                if isinstance(entry, dict):
                    agent_id = str(entry.get("recipient_agent_id") or "")
                    state_field = str(entry.get("state") or entry.get("delivery_state") or "")
                    if agent_id and state_field in {"delivered"}:
                        normal_delivered.add(agent_id)
            for route in (send_result.get("notices") or {}).get("external_routes") or []:
                if isinstance(route, dict):
                    mail_state = str(route.get("mail_state") or "")
                    if mail_state == "delivered":
                        normal_delivered.add(str(route.get("recipient") or ""))
                    # already_delivered → 已投递的 replay 件仅报告，不注入
            reminders: list[dict[str, Any]] = []
            if send_remind:
                reminders.extend(
                    _remind_via_native(
                        root=root,
                        project=project,
                        agent_id=agent_id,
                        message_id=message_id_used,
                        sender_id=mail_sender_id,
                        subject=mail_subject,
                        installation_path=installation_path,
                    )
                    for agent_id in sorted(normal_delivered)
                )
            new_reminders = [r for r in reminders if not r.get("replayed")]
            confirmed_wake = any(r.get("accepted") is True for r in new_reminders)
            unknown_wake = any(r.get("accepted") is None for r in new_reminders)
            send_result = {
                **send_result,
                "reminders": reminders,
                "runtime_wake_performed": True if confirmed_wake else None if unknown_wake else False,
            }
            # Short output semantics per S010（round-3）：
            #   - 普通 default agent send → 全部短回执（含已读取的 Notice 真实
            #     状态；无读端事实时是 not_observed），不把值硬编为 true。
            #   - --json: 完整机器字段（原 full 原件）。
            #   - --full-result: 原 full 原件。
            home_deliveries_list = sorted(
                normal_delivered
            )
            send_result.setdefault("home_deliveries", home_deliveries_list)
            projected = send_result.get("notices") or {}
            # Real Notice states only, from the two places the send actually
            # wrote them: same-Project dispatch items and cross-Project
            # external_routes (each route reports the state that its own
            # create_notice persisted). No guessing from Mail delivery and no
            # scanning other Homes.
            actual_notice_states = [
                str(item.get("state") or "")
                for item in projected.get("items") or []
                if isinstance(item, dict)
            ]
            actual_notice_states.extend(
                str(route.get("notice_state") or "")
                for route in projected.get("external_routes") or []
                if isinstance(route, dict)
            )
            if "pending" in actual_notice_states:
                pending_notice = "pending"
            elif "handled" in actual_notice_states:
                pending_notice = "handled"
            else:
                # replay 可能已 handled；未读到消费事实则 not_observed，不冒充。
                pending_notice = "not_observed"
            short_view = {
                "ok": send_result.get("ok"),
                "message_id": message_id_used,
                "home_deliveries": home_deliveries_list,
                "pending_notice": pending_notice,
                "reminders": reminders,
                "runtime_wake_performed": send_result["runtime_wake_performed"],
                "next_action": (
                    "deferred：原信已入箱，待原会话休眠复核，不重发。"
                    "submitted：等本人签收；uncertain：按 request_id 核对；"
                    "not_submitted：读原因，原 Mail 保留；binding_lost：核实原绑定后再决定新交接。"
                ),
            }
            argjson = bool(getattr(args, "json_output", False))
            fullresult = bool(getattr(args, "full_result", False))
            if lead_task:
                short_view["assignment"] = send_result["assignment"]
            if fullresult or argjson:
                return send_result
            return {"ok": send_result.get("ok"), **short_view}

        if args.agent_command == "chat":
            target = str(args.to)
            cross_lookup = None
            if _recipient_contract(root=root, recipients=[target]) != "v4":
                # Same-project targets (legacy or not) keep the ORIGINAL
                # legacy path: only a genuinely cross-project recipient (not
                # a member of the invoked project) may attempt the lookup.
                invoked_members = {
                    str(i.get("id") or "")
                    for i in (project.get("sessions") or [])
                    if isinstance(i, dict)
                }
                if target not in invoked_members:
                    cross_lookup = _cross_project_target_lookup(
                        registry, root, target
                    )
            if cross_lookup is not None or _recipient_contract(root=root, recipients=[target]) == "v4":
                return {
                    "ok": True,
                    **attention_send_cat_source(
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
                        installation_file=str(installation_path or ""),
                    ),
                }
            return {
                "ok": True,
                **send_cat_agent_message(
                    root=root,
                    project_id=args.project_id,
                    cat_base=str(args.cat_base or ""),
                    room_id=str(args.room),
                    target_agent_id=target,
                    content=text_arg(args.body, "CAT message body", required=True),
                    sender_agent_id=str(args.from_agent or ""),
                    message_id=str(args.message_id or ""),
                    reply_to=str(args.reply_to or ""),
                    installation_path=installation_path,
                ),
            }

        if args.agent_command == "notify":
            if args.mail_message_id:
                source = dispatch_status(root, str(args.mail_message_id), installation_path=installation_path, project_id=args.project_id, registry_lookup=_registry_authoritative_or_none(getattr(args, "installation_file", None)))
                frozen = [
                    str(value)
                    for value in (source.get("recipients") or [])
                    if str(value or "").strip()
                ]
                selected = list(args.agents or []) or frozen
                # request_mail_activation verifies the frozen set and resolves each
                # recipient. Only local members have a TODO beneath the sender.
                local = {row["id"] for row in project.get("sessions", [])}
                if any(a not in local for a in selected) or _recipient_contract(root=root, recipients=selected) == "v4":
                    return {
                        "ok": True,
                        **attention_request_mail_activation(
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
                return {
                    "ok": True,
                    **activate_mail_dispatch(
                        installation_path=installation_path,
                        root=root,
                        project_id=args.project_id,
                        message_id=str(args.mail_message_id),
                        agents=list(args.agents or []),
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
                verified = verify_cat_exchange_source(
                    project_id=args.project_id,
                    cat_base=str(args.cat_base or ""),
                    room_id=room_id,
                    exchange_id=exchange_id,
                    expected_agent_id=expected,
                )
                target = str(verified.get("agent_id") or "")
                if _recipient_contract(root=root, recipients=[target]) == "v4":
                    return {
                        "ok": True,
                        **attention_request_cat_activation(
                            root=root,
                            project=project,
                            cat_base=str(args.cat_base or ""),
                            room_id=room_id,
                            exchange_id=exchange_id,
                            expected_agent_id=expected,
                            activation_request_id=str(
                                getattr(args, "activation_request_id", None) or ""
                            ),
                        ),
                    }
                return {
                    "ok": True,
                    **activate_cat_exchange(
                        root=root,
                        project_id=args.project_id,
                        cat_base=str(args.cat_base or ""),
                        room_id=room_id,
                        exchange_id=exchange_id,
                        expected_agent_id=expected,
                        installation_path=installation_path,
                    ),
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


def _apply_attention_action(args, action, home, installation_path, recipient_aliases):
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
        return attention_register_direct_input(
            home_ref=home, source_ref=str(args.source_ref),
            summary=text_arg(args.summary, "source summary", required=True),
            request_activation=bool(args.activate),
            activation_request_id=str(args.activation_request_id or ""),
        )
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
        _resolve_staff_number_recipients(args)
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
                require_todo_current=(command != "rooter-todo-write"),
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
            return {
                "ok": True,
                **attention_send_mail_source(
                    installation_path=installation_path,
                    root=root,
                    project=project,
                    subject=text_arg(args.subject, "mail subject", required=True),
                    body=text_arg(args.body, "mail body"),
                    recipients=list(args.to or []),
                    broadcast=bool(args.broadcast),
                    sender_kind=str(args.sender_kind or "human"),
                    sender_id=str(args.sender_id or ""),
                    message_id=str(args.message_id or ""),
                    request_activation=bool(args.activate),
                ),
            }

        if args.attention_command == "notify":
            return {
                "ok": True,
                **attention_request_mail_activation(
                    installation_path=installation_path,
                    root=root,
                    project=project,
                    message_id=str(args.message_id),
                    agents=list(args.agents or []),
                    activation_request_id=str(args.activation_request_id or ""),
                ),
            }

        # 项目的整表写入允许修复旧稿。局部更新由写入者检查原表能否解析。
        home = attention_resolve_project_home(
            project=project, agent_id=args.agent_id, root_override=str(root),
            require_todo_current=(command not in {"todo-write", "todo-update"}),
        )
        return {"ok": True, **_apply_attention_action(
            args, command, home, installation_path, recipient_aliases)}
    except AttentionServiceProblem as problem:
        raise CliError(str(problem), error_code=problem.code, details=problem.details) from None

DEFAULT_WAKE_PROMPT = "检查 Workstation mailbox 或 CAT，并从当前工位继续。"


def load_driver_config(path: str | None) -> dict[str, Any]:
    """Load an optional UTF-8 JSON config file used as native target details."""
    p_path = str(path or "").strip()
    if not p_path:
        return {}
    with open(p_path, "r", encoding="utf-8") as file_handle:
        data = json.loads(file_handle.read())
    if not isinstance(data, dict):
        raise CliError("driver-config JSON 必须是 object。", error_code="wake_driver_config_invalid")
    return data


def _verify_wake_source(registry, installation, home_id, kind, source_ref, *, retry_project=None):
    """A typed manual reminder can only point to an existing input for this Home."""
    if not source_ref:
        raise CliError("唤醒来源必须包含原件定位。", error_code="wake_source_missing")
    try:
        home = resolve_home_by_registry(home_id, installation_file=str(installation))
        original = attention_read_source_status(home_ref=home, source_kind=kind, source_ref=source_ref,
                                                installation_file=str(installation))
        notice = original.get("notice", {})
        if not notice or notice.get("archived") or notice.get("state") == "handled":
            raise CliError("原输入已退出待处理范围。", error_code="wake_source_not_pending")
        if retry_project is not None:
            if retry_project != (home["project_id"] or "rooter"):
                raise CliError("请在原收件工位恢复原提醒。", error_code="wake_retry_mismatch")
            if notice.get("claimed") or notice.get("read") or notice.get("state") != "pending":
                raise CliError("原工位已读或接手。", error_code="wake_source_not_pending")
        if kind == "mail" and home["home_kind"] == "project_agent":
            _, aliases = _canonical_identity_and_aliases(home_id, installation)
            attention_read_project_mail_input(root=Path(home["project_root"]), project=registry.read(home["project_id"]),
                                              agent_id=home_id, message_id=source_ref, recipient_aliases=aliases)
        if kind == "mail" and home["home_kind"] == "rooter":
            path = Path(home["home_path"]) / "mailbox" / (source_ref + ".md")
            if not re.fullmatch(r"[A-Za-z0-9._-]+", source_ref) or not inbox.exists(path):
                raise CliError("Rooter 工位的原信不可读。", error_code="wake_source_missing")
            meta = parse_mail_frontmatter(inbox.text(path))
            _, aliases = _canonical_identity_and_aliases(home_id, installation)
            if meta.get("message_id") != source_ref or meta.get("recipient_agent_id") not in aliases:
                raise CliError("原信与收件工位不符。", error_code="wake_source_missing")
    except (AttentionServiceProblem, HomeProblem) as error:
        raise CliError(str(error), error_code=error.code, details=error.details) from error


def execute_wake(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path | None = None,
) -> dict[str, Any]:
    """Workless wake surface: native-target config + one-shot injection only.

    prepare-current prepares only the caller's registered Codex receiver.
    bind/unbind/status operate the Contact native-target store (no attempt
    machine); trigger writes to the shared delivery ledger. STOP blocks
    subsequent reminders using the existing Contact marker.

    Home-type routing: the installation-registered Rooter Home reads/writes
    only its own native-target store (no Project Session lookup or creation);
    Project Agents keep the existing path.
    """
    installation_path = installation_path or resolve_installation_path(
        getattr(args, "installation_file", None)
    )
    if getattr(args, "agent_id", None):
        args.agent_id = _canonical_identity_and_aliases(
            str(args.agent_id), installation_path)[0]
    if args.wake_command == "prepare-current":
        from codex_receiver_session_start import prepare_current
        from wakeup_native.codex_receiver import ReceiverError

        try:
            message = prepare_current()
        except (ReceiverError, InjectionError, KeyError) as problem:
            raise CliError(
                str(problem),
                error_code=getattr(problem, "code", "receiver_prepare_failed"),
            ) from None
        return {
            "ok": not message.startswith("receiver_prepare_skipped:"),
            "schema": "paos-wake-action/v1",
            "action": "prepare-current",
            "runtime": "codex",
            "systemMessage": message,
            "reminder_sent": False,
        }
    route = _rooter_home_root(installation_path)
    is_rooter_home = bool(route and args.agent_id == route[0])
    if is_rooter_home:
        root = route[1]
    else:
        project = registry.read(args.project_id)
        root_raw = str(getattr(args, "root", None) or project.get("root_path") or "").strip()
        if not root_raw:
            raise CliError(
                "未提供 --root，且 Project 没有 root_path；无法定位 Contact native-target。",
                error_code="wake_project_root_missing",
            )
        root = Path(posix_windows_drive_locator(root_raw)).expanduser()
    try:
        if args.wake_command == "bind":
            # Portable binding is explicit; never inherit a native session from
            # an old machine's Project JSON, even if historical fields remain.
            if not is_rooter_home:
                get_session_detail(registry, args.project_id, args.agent_id)
            native_session_id = str(args.native_session_id or "").strip()
            runtime_id = str(args.runtime_id or "").strip() or None
            if not native_session_id:
                raise CliError("bind 需要本机明确的 --native-session-id。",
                               error_code="wake_native_session_missing")
            driver_config = load_driver_config(args.driver_config)
            return {
                "ok": True,
                **bind_wakeup(installation_path=installation_path, root=root, project_id=None if is_rooter_home else args.project_id,
                              agent_id=args.agent_id, runtime_id=runtime_id,
                              native_session_id=native_session_id, driver_name=args.driver,
                              driver_config=driver_config),
            }
        if args.wake_command == "unbind":
            targets = load_native_targets(root, installation_path=installation_path) or {}
            if args.agent_id not in targets:
                return {
                    "ok": True,
                    "schema": "paos-wake-action/v1",
                    "action": "unbind",
                    "status": "not_configured",
                    "agent_id": args.agent_id,
                }
            targets.pop(args.agent_id, None)
            store_path = save_native_targets(root, targets, installation_path=installation_path)
            return {
                "ok": True,
                "schema": "paos-wake-action/v1",
                "action": "unbind",
                "status": "cleared",
                "agent_id": args.agent_id,
                "store": str(store_path),
            }
        if args.wake_command == "status":
            return {
                **runtime_contact(root, args.agent_id, installation_path=installation_path,
                                  request_id=getattr(args, "request_id", "") or ""),
                "ok": True,
                "schema": "paos-wake-status/v1",
                "agent_id": args.agent_id,
                "activation": None,
                "native_turn": {"state": "not_observed"},
            }
        if args.wake_command == "stop":
            targets = load_native_targets(root, installation_path=installation_path) or {}
            target = _native_target_for_home(targets, args.agent_id)
            if not target:
                return {"ok": True, "schema": "paos-wake-action/v1", "action": "stop", "state": "not_configured", "agent_id": args.agent_id}
            stop_file = str(target.get("stop_file") or "").strip()
            if not stop_file:
                result = {"ok": True, "schema": "paos-wake-action/v1", "action": "stop", "state": "no_stop_file", "agent_id": args.agent_id}
                if target.get("runtime") == "dsh":
                    result.update(
                        native_cancel_supported=False,
                        stop_effect="blocks_future_injections_only",
                        note="DSH STOP 只阻止后续注入；接收器不支持取消已运行回合。",
                    )
                return result
            Path(stop_file).parent.mkdir(parents=True, exist_ok=True)
            Path(stop_file).write_text("PAOS explicit stop marker\n", encoding="utf-8")
            result = {"ok": True, "schema": "paos-wake-action/v1", "action": "stop", "state": "stopped", "agent_id": args.agent_id, "stop_file": stop_file}
            if target.get("runtime") == "dsh":
                result.update(
                    native_cancel_supported=False,
                    stop_effect="blocks_future_injections_only",
                    note="DSH STOP 只阻止后续注入；接收器不支持取消已运行回合。",
                )
            return result
        if args.wake_command == "trigger":
            message = text_arg(args.prompt, "wake prompt") or DEFAULT_WAKE_PROMPT
            native_model = None
            if getattr(args, "model", None):
                raw_model = str(args.model).strip()
                try:
                    parsed = json.loads(raw_model)
                except ValueError:
                    parsed = raw_model
                native_model = parsed  # opencode expects dict(providerID/modelID); others expect str
            target = _native_target_for_home(
                load_native_targets(root, installation_path=installation_path) or {}, args.agent_id,
                str(installation_path))
            from uuid import uuid4

            source = str(getattr(args, "source_id", "") or "")
            kind = getattr(args, "source_kind", "manual")
            data = delivery_data(root, installation_path)
            source_kind, _, source_ref = source.partition(":")
            durable = source_kind in {"mail", "cat"} and source.startswith(source_kind + ":")
            key = source if durable else f"{kind}:{source or uuid4().hex}"
            retry = getattr(args, "retry_unsubmitted", False)
            if retry and (kind != "system" or not durable or not source_ref or args.root or args.model):
                raise CliError("恢复提醒须使用原工位、原模型及原持久输入。", error_code="wake_retry_mismatch")
            prior = read_reminder(data, args.agent_id, key) if durable and not retry else None
            if prior is not None:
                receipt = {**prior, "replayed": True}
            else:
                if durable:
                    _verify_wake_source(registry, installation_path, args.agent_id, source_kind, source_ref,
                                        retry_project=args.project_id if retry else None)
                # Keep the previous refusal on STOP. The driver also checks at submission.
                stop = (target or {}).get("stop_file")
                if retry and stop and Path(posix_windows_drive_locator(stop)).exists():
                    raise CliError("原工位已设置 STOP。", error_code="native_stopped")
                if retry and (data / "mint-paused" / args.agent_id).is_file():
                    raise CliError("该工位已暂停自动恢复。", error_code="wake_retry_paused")
                receipt = deliver(data, args.agent_id, key, target, message, model=native_model,
                                  source_refs=(source,) if source else (), sender=native_inject,
                                  retry_unsubmitted=retry)
            return {"ok": True, "schema": "paos-wake-action/v1", "action": "trigger", **receipt}
    except CliError:
        raise
    except (InjectionError, WakeProblem, ValueError, OSError) as problem:
        raise CliError(
            f"Wake 命令失败：{problem}",
            error_code=getattr(problem, "code", "wake_operation_failed"),
            details={"detail": str(problem)},
        ) from None

    raise CliError(
        f"Unsupported wake command: {args.wake_command}",
        error_code="unsupported_command",
    )


def _canonical_identity_and_aliases(
    identity: str, installation_path: Path | None = None,
) -> tuple[str, set[str]]:
    """Return the current Home and the explicit old-source aliases for reads."""
    token = str(identity or "").strip()
    aliases = {token}
    try:
        ref = resolve_home_by_registry(
            token, installation_file=str(installation_path or "") or None)
    except (AttentionServiceProblem, HomeProblem) as problem:
        raise CliError(str(problem), error_code=problem.code,
                       details=problem.details) from problem
    canonical = str(ref["home_id"])
    aliases.add(canonical)
    # An exact old Home or Rooter input already carries its read alias. Only an
    # S input needs the reverse old-Home aliases for historical Mail metadata;
    # this keeps existing installations without an optional number config
    # working, while a present-but-broken config still raises.
    if token.upper().startswith("S") and token[1:].isdigit() and canonical == token:
        try:
            numbers = load_numbers(resolve_numbers_path(
                None, installation_path or Path(__file__).parent))
        except NumbersProblem as problem:
            if problem.code not in {
                "agent_numbers_not_configured", "agent_numbers_registry_missing",
            }:
                raise CliError(f"员工号登记不可用：{problem}",
                               error_code=problem.code,
                               details=problem.details) from problem
        else:
            aliases.update(key for key, value in numbers.items() if value == canonical)
    return canonical, aliases


def _cleanup_mail_result(result, args, installation):
    """办完一封信只评估本信。其他输入仍由本人处理。

    调用者要分别读取 task_state 和 cleanup。比如成果暂时打不开，
    一项工作可以已经完成，输入仍留在原位等待补足可追溯的去向。
    """
    from paos_input_cleanup import cleanup_completed_task
    from paos_guidance import with_guidance_hint
    preserved = args.preserved_ref or (args.artifact_ref if not args.close_task else "")
    result["cleanup"] = (cleanup_completed_task(result["home"], result["task_id"],
                         preserved, installation=installation,
                         message_id=result["message_id"])
                         if result.get("task_state") == "done"
                         else {"complete": False, "state": "task_unfinished", "task_id": result["task_id"]})
    return result if result.get("closeout_hints") else with_guidance_hint(result, "result")


def execute_mail(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path | None = None,
) -> dict[str, Any]:
    """按收件人找原件。项目工位由项目登记定位，Rooter 由安装描述定位。

    二者在查信和登记处理结果时使用不同的身份核对方式。认领是否新建
    TODO、何时结束任务、何时保留输入，都应共用同一套业务判断。
    """
    original_agent_id = str(getattr(args, "agent_id", "") or "").strip()
    agent_aliases = {original_agent_id}
    if original_agent_id:
        args.agent_id, agent_aliases = _canonical_identity_and_aliases(
            original_agent_id, installation_path)
    if args.mail_command in {"claim", "rooter-claim", "result", "rooter-result"}:
        installation_path = installation_path or resolve_installation_path(getattr(args, "installation_file", None))
        guidance_data = effective_data_root(load_installation_descriptor(installation_path))
    if args.mail_command in {"rooter-claim", "rooter-result"}:
        home = _registered_rooter_home(
            installation_path or resolve_installation_path(
                getattr(args, "installation_file", None)))
        if args.mail_command == "rooter-claim":
            return {"ok": True, **claim_rooter_mail(
                home=home, message_id=str(args.message_id), guidance_data=guidance_data,
                task_id=str(getattr(args, "task", "") or ""),
                title=str(getattr(args, "title", "") or ""))}
        result = {"ok": True, **result_rooter_mail(
            home=home, message_id=str(args.message_id),
            result=text_arg(args.result, "mail result", required=True),
            task_id=str(getattr(args, "task", "") or ""),
            artifact_ref=str(getattr(args, "artifact_ref", "") or ""),
            closeout_data=guidance_data, close_task=args.close_task)}
        return _cleanup_mail_result(result, args, installation_path)
    if args.mail_command == "read" and args.agent_id == "rooter-001":
        from paos_mail_lookup import read_rooter_input
        install = installation_path or resolve_installation_path(getattr(args, "installation_file", None))
        home = _registered_rooter_home(install)
        try:
            return {"ok": True, **read_rooter_input(home, args.message_id, agent_aliases)}
        except (AttentionServiceProblem, MailProblem, NoticeProblem) as problem:
            raise CliError(str(problem), error_code=problem.code, details=problem.details) from problem
    project = registry.read(args.project_id)
    root_raw = str(
        getattr(args, "root", None)
        or project.get("root_path")
        or ""
    ).strip()
    if not root_raw:
        raise CliError(
            "未提供 --root，且 Project 没有 root_path；无法定位 Workstation Mail。",
            error_code="mail_project_root_missing",
        )
    root = Path(posix_windows_drive_locator(root_raw)).expanduser()
    try:
        if args.mail_command == "claim":
            return {
                "ok": True,
                **claim_mail(
                    root=root, project=project, agent_id=str(args.agent_id),
                    message_id=str(args.message_id),
                    guidance_data=guidance_data,
                    task_id=str(getattr(args, "task", "") or ""),
                    title=str(getattr(args, "title", "") or ""),
                    recipient_aliases=agent_aliases,
                ),
            }
        if args.mail_command == "result":
            result = {
                "ok": True,
                **result_mail(
                    root=root, project=project, agent_id=str(args.agent_id),
                    message_id=str(args.message_id),
                    result=text_arg(args.result, "mail result", required=True),
                    task_id=str(getattr(args, "task", "") or ""),
                    artifact_ref=str(getattr(args, "artifact_ref", "") or ""),
                    closeout_data=guidance_data, close_task=args.close_task,
                    recipient_aliases=agent_aliases,
                ),
            }
            return _cleanup_mail_result(result, args, installation_path)
        if args.mail_command == "send":
            if str(args.sender_kind or "human") == "agent" and args.sender_id:
                args.sender_id = _canonical_identity_and_aliases(
                    str(args.sender_id), installation_path)[0]
            args.to = [
                value if str(value).lower() == "human"
                else _canonical_identity_and_aliases(str(value), installation_path)[0]
                for value in (args.to or [])
            ]
            frozen = resolve_recipients(
                project,
                recipients=list(args.to or []),
                broadcast=bool(args.broadcast),
            )
            if _recipient_contract(root=root, recipients=frozen) == "v4":
                return {
                    "ok": True,
                    **attention_send_mail_source(
                        installation_path=installation_path,
                        root=root,
                        project=project,
                        subject=text_arg(args.subject, "mail subject", required=True),
                        body=text_arg(args.body, "mail body"),
                        recipients=list(args.to or []),
                        broadcast=bool(args.broadcast),
                        sender_kind=str(args.sender_kind or "human"),
                        sender_id=str(args.sender_id or ""),
                        message_id=str(args.message_id or ""),
                        request_activation=False,
                    ),
                }
            return {
                "ok": True,
                **send_mail(
                    installation_path=installation_path,
                    root=root,
                    project=project,
                    subject=text_arg(args.subject, "mail subject", required=True),
                    body=text_arg(args.body, "mail body"),
                    recipients=list(args.to or []),
                    broadcast=bool(args.broadcast),
                    sender_kind=str(args.sender_kind or "human"),
                    sender_id=str(args.sender_id or ""),
                    message_id=str(args.message_id or ""),
                ),
            }

        if args.mail_command == "reply":
            find_by_id(project.get("sessions", []), args.agent_id, "Agent")
            if not _home_uses_todo(root, args.agent_id):
                original = read_mail(root, args.agent_id, args.in_reply_to)
                metadata = original.get("metadata")
                if (
                    not isinstance(metadata, dict)
                    or metadata.get("recipient_agent_id") not in agent_aliases
                ):
                    raise CliError(
                        "被回复的 Mail 不属于该 Agent 的收件箱。",
                        error_code="mail_reply_source_mismatch",
                    )
                recipient_id = str(metadata.get("sender_id") or "").strip()
                if metadata.get("sender_kind") != "agent" or not recipient_id:
                    raise CliError(
                        "原 Mail 不是由 Project Agent 发送，无法通过 Agent Mail 回复。",
                        error_code="mail_reply_target_unavailable",
                        hint="对 Human 的正式请求请使用 paos session request-create。",
                    )
                recipient_id = _canonical_identity_and_aliases(
                    recipient_id, installation_path)[0]
                original_subject = str(metadata.get("subject") or "").strip()
                subject = text_arg(args.subject, "mail subject") or f"Re: {original_subject}"
                body = (
                    f"In reply to: `{args.in_reply_to}`\n\n"
                    + text_arg(args.body, "mail body", required=True)
                )
                reply = send_mail(
                    installation_path=installation_path,
                    root=root,
                    project=project,
                    subject=subject,
                    body=body,
                    recipients=[recipient_id],
                    sender_kind="agent",
                    sender_id=args.agent_id,
                    message_id=str(args.message_id or ""),
                )
                handling = mark_mail_handled(
                    root,
                    args.agent_id,
                    args.in_reply_to,
                    state="replied",
                    reason=f"Reply persisted as {reply['message_id']}",
                )
                try:
                    activation = activate_mail_dispatch(
                        installation_path=installation_path,
                        root=root,
                        project_id=args.project_id,
                        message_id=str(reply["message_id"]),
                    )
                except AgentActivationProblem as problem:
                    activation = {
                        "state": "activation_error",
                        "error_code": problem.code,
                        "detail": str(problem),
                    }
                return {
                    "ok": True,
                    **reply,
                    "handling": handling,
                    "activation": activation,
                }

            original = attention_read_project_mail_input(
                root=root,
                project=project,
                agent_id=args.agent_id,
                message_id=args.in_reply_to,
                recipient_aliases=agent_aliases,
            )
            original_mail = original.get("mail") or {}
            metadata = original_mail.get("metadata")
            if (
                not isinstance(metadata, dict)
                or metadata.get("recipient_agent_id") not in agent_aliases
            ):
                raise CliError(
                    "被回复的 Mail 不属于该 Agent 的收件箱。",
                    error_code="mail_reply_source_mismatch",
                )
            recipient_id = str(metadata.get("sender_id") or "").strip()
            if metadata.get("sender_kind") != "agent" or not recipient_id:
                raise CliError(
                    "原 Mail 不是由 Project Agent 发送，无法通过 Agent Mail 回复。",
                    error_code="mail_reply_target_unavailable",
                    hint="对 Human 的正式请求请使用 paos session request-create。",
                )
            recipient_id = _canonical_identity_and_aliases(
                recipient_id, installation_path)[0]
            recipient_home = resolve_home_by_registry(
                recipient_id, installation_file=getattr(args, "installation_file", None)
            )
            if recipient_home["home_kind"] == "rooter":
                attention_resolve_rooter_home(
                    home_path=recipient_home["home_path"], home_id=recipient_id
                )
            else:
                _recipient_contract(
                    root=Path(recipient_home["project_root"]), recipients=[recipient_id]
                )
            original_subject = str(metadata.get("subject") or "").strip()
            subject = text_arg(args.subject, "mail subject") or f"Re: {original_subject}"
            body = (
                f"In reply to: `{args.in_reply_to}`\n\n"
                + text_arg(args.body, "mail body", required=True)
            )
            reply = attention_send_mail_source(
                installation_path=installation_path,
                root=root,
                project=project,
                subject=subject,
                body=body,
                recipients=[recipient_id],
                sender_kind="agent",
                sender_id=args.agent_id,
                message_id=str(args.message_id or ""),
                request_activation=False,
            )
            notice = original["notice"]
            if notice["state"] == "handled" or notice.get("claimed"):
                handling = {"schema": ATTENTION_SERVICE_SCHEMA, "home": original["home"], "notice": notice}
            else:
                handling = attention_handle_mail_input(
                    root=root,
                    project=project,
                    agent_id=args.agent_id,
                    message_id=args.in_reply_to,
                    resolution="replied",
                    action_ref=str((reply.get("mail") or {}).get("message_id") or ""),
                    recipient_aliases=agent_aliases,
                )
            return {"ok": True, **reply, "handling": handling}

        if args.mail_command == "list":
            if _home_uses_todo(root, args.agent_id):
                return {
                    "ok": True,
                    **attention_list_project_mail_inputs(
                        root=root,
                        project=project,
                        agent_id=args.agent_id,
                    ),
                }
            return {"ok": True, **list_mail(root, args.agent_id)}

        if args.mail_command == "read":
            if _home_uses_todo(root, args.agent_id):
                result = attention_read_project_mail_input(
                    root=root,
                    project=project,
                    agent_id=args.agent_id,
                    message_id=args.message_id,
                    recipient_aliases=agent_aliases,
                )
                return {
                    "ok": True,
                    **(result.get("mail") or {}),
                    "notice": result.get("notice"),
                    "home": result.get("home"),
                }
            return {"ok": True, **read_mail(root, args.agent_id, args.message_id)}

        if args.mail_command == "handle":
            find_by_id(project.get("sessions", []), args.agent_id, "Agent")
            reason = text_arg(args.reason, "handling reason")
            if _home_uses_todo(root, args.agent_id):
                resolution = str(args.state or "handled")
                if reason:
                    resolution = f"{resolution}: {reason}"
                return {
                    "ok": True,
                    **attention_handle_mail_input(
                        root=root,
                        project=project,
                        agent_id=args.agent_id,
                        message_id=args.message_id,
                        resolution=resolution,
                        action_ref="",
                        recipient_aliases=agent_aliases,
                    ),
                }
            return {
                "ok": True,
                **mark_mail_handled(
                    root,
                    args.agent_id,
                    args.message_id,
                    state=args.state,
                    reason=reason,
                ),
            }

        if args.mail_command in {"status", "track", "task-status"}:
            installation_file = installation_path or resolve_installation_path(
                getattr(args, "installation_file", None))
            lookup = _registry_authoritative_or_none(installation_file)
            if args.mail_command == "status":
                return {"ok": True, **handoff_status(root, args.message_id, lookup, installation_file)}
            if lookup is None:
                raise CliError("Mail Task 需要当前安装的 Home 登记。", error_code="mail_tracking_home_required")
            home = lookup(args.agent_id)
            if args.mail_command == "track":
                return {"ok": True, **track_sent_mail(
                    root, args.project_id, args.message_id, home, args.task, lookup, installation_file, assign=args.assign,
                )}
            if args.links:
                from paos_task_links import view
                return view(installation_file, args.project_id, home["home_id"], args.task)
            return {"ok": True, **sent_task_status(
                root, args.project_id, home, args.task, lookup, installation_file,
            )}
    except (MailProblem, AttentionServiceProblem, TodoProblem, NoticeProblem) as problem:
        raise CliError(
            str(problem),
            error_code=getattr(problem, "code", "mail_error"),
            details=getattr(problem, "details", {}),
        ) from None
    raise CliError(
        f"Unsupported mail command: {args.mail_command}",
        error_code="unsupported_command",
    )

def execute_library(
    args: argparse.Namespace,
    installation_path: Path,
    registry: ProjectRegistry,
) -> dict[str, Any]:
    """Workflow / Skill helpers share the same installed local roots."""
    try:
        if args.library_command == "search":
            roots = _load_roots(installation_path)
            return {"ok": True, **search_library_resources(roots, args.query,
                                                          kind=args.kind, limit=args.limit)}

        if args.library_command == "tools":
            roots = _load_roots(installation_path)
            path = _validate_tool_catalog_file(roots.get("tool_catalog") or "")
            text = Path(posix_windows_drive_locator(path)).read_text(encoding="utf-8")
            return {"ok": True, "path": path, "raw_markdown": text}
        if args.library_command == "roots":
            installation = load_installation_descriptor(installation_path)
            config_path = resolve_library_roots_path(
                installation=installation,
                explicit=args.roots_config,
            )
            if args.roots_command == "show":
                return {
                    "ok": True,
                    **load_library_roots(config_path),
                }
            result = register_library_roots(
                config_path,
                workflow_root=Path(str(args.workflow_root)).expanduser(),
                skill_root=Path(str(args.skill_root)).expanduser(),
                tool_catalog=getattr(args, "tool_catalog", None),
            )
            return {
                "ok": True,
                **result,
            }

        root = Path(posix_windows_drive_locator(str(args.root))).expanduser()
        if args.library_command == "init":
            result = (
                ensure_workflow_library(root)
                if args.kind == "workflow"
                else ensure_skill_library(root)
            )
            catalog = (
                refresh_workflow_catalog(root)
                if args.kind == "workflow"
                else refresh_skill_catalog(root)
            )
            return {
                "ok": True,
                "schema": "paos-library-init/v1",
                **result,
                "catalog": catalog,
            }

        if args.library_command == "catalog":
            catalog = (
                refresh_workflow_catalog(root)
                if args.kind == "workflow"
                else refresh_skill_catalog(root)
            )
            return {"ok": True, **catalog}

        if args.library_command == "skill-use":
            result = record_skill_use(
                root,
                skill_id=args.skill_id,
                score=float(args.score),
                project_id=str(args.project_id or ""),
                agent_id=str(args.agent_id or ""),
                work_id=str(args.work_id or ""),
                note=str(args.note or ""),
            )
            return {
                "ok": True,
                "schema": "paos-skill-use-recorded/v1",
                **result,
            }
    except (LibraryProblem, InstallationProblem) as problem:
        raise CliError(
            str(problem),
            error_code=getattr(problem, "code", "library_error"),
            details=problem.details,
        ) from None

    raise CliError(
        f"Unsupported library command: {args.library_command}",
        error_code="unsupported_command",
    )

def execute(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    *,
    installation_path: Path | None = None,
) -> Any:
    resolved_installation_path = installation_path or resolve_installation_path(
        getattr(args, "installation_file", None)
    )
    creates_registration = args.command == "project" and args.project_command in {"register", "home-add"}
    creates_workstation = args.command == "workstation" and args.workstation_command == "init"
    reads_history = args.command == "attention" and args.attention_command == "history-read"
    if not (creates_registration or creates_workstation or reads_history):
        _resolve_staff_number_recipients(args)
        _validate_resolved_identity_subject(args, registry, resolved_installation_path)
    if args.command == "cat":
        from paos_mint import cat_event
        return execute_cat(args, RestClient(args.url, service="CAT"), text_arg,
                           checkpoint=lambda room, mid, name: cat_event(
                               effective_data_root(load_installation_descriptor(resolved_installation_path)),
                               room, mid, name))

    if args.command == 'mint':
        from paos_mint import execute as execute_mint
        if args.mint_command == "sleep-mail":
            args.body = text_arg(args.body, "mail body", required=True)
        return execute_mint(args, resolved_installation_path)


    if args.command == "install":
        try:
            if args.install_command == "configure":
                return {
                    "ok": True,
                    **write_installation_descriptor(
                        resolved_installation_path,
                        source_root=args.source_root,
                        library_roots_config=args.library_roots_config,
                        rooter_home=args.rooter_home,
                        data_root=args.data_root,
                    ),
                }
            descriptor = load_installation_descriptor(resolved_installation_path)
            if not descriptor["configured"]:
                return {"ok": True, **descriptor}
            source_runtime_path = Path(
                posix_windows_drive_locator(descriptor["source_root"])
            ).expanduser()
            try:
                data_root_path = effective_data_root(descriptor)
                if not data_root_path.is_dir():
                    raise InstallationProblem(
                        "installation_data_root_unavailable",
                        "登记的数据根不存在。",
                        {"data_root": str(data_root_path)},
                    )
            except InstallationProblem as problem:
                raise CliError(
                    str(problem), status=422, error_code=problem.code,
                    details=problem.details,
                ) from problem
            roots_path = resolve_library_roots_path(installation=descriptor)
            roots = load_library_roots(roots_path)
            rooter_home_raw = str(descriptor.get("rooter_home") or "").strip()
            rooter_home_path = (
                Path(posix_windows_drive_locator(rooter_home_raw)).expanduser()
                if rooter_home_raw
                else None
            )
            return {
                "ok": True,
                **descriptor,
                "source_root_exists": source_runtime_path.is_dir(),
                "data_root_exists": data_root_path.is_dir(),
                "rooter_home_exists": (
                    rooter_home_path.is_dir()
                    if rooter_home_path is not None
                    else False
                ),
                "library_roots": roots,
            }
        except (InstallationProblem, LibraryProblem) as problem:
            raise CliError(
                str(problem),
                error_code=getattr(problem, "code", "installation_error"),
                details=problem.details,
            ) from None

    if args.command == "workstation":
        return execute_workstation(args, registry, resolved_installation_path)
    if args.command == "data":
        return execute_data(args, resolved_installation_path)

    if args.command == "orient":
        return execute_orient(args, registry, resolved_installation_path)

    if args.command in {"context", "stage", "content", "search"}:
        return execute_phase(args, resolved_installation_path, _resolve_agent_identity, RestClient)
    if args.command in {"team-plan", "task"}:
        return execute_team_actions(args, resolved_installation_path, _resolve_agent_identity, RestClient,text_arg)
    if args.command == "input-cleanup":
        return execute_cleanup(args, resolved_installation_path)

    if args.command == "status":
        return execute_status(args, registry, resolved_installation_path)

    if args.command == "inbox":
        return execute_inbox(args, registry)

    if args.command == "peers":
        return execute_peers(args, registry)

    if args.command == "team":
        return execute_team(args, registry)


    if args.command == "library":
        return execute_library(args, resolved_installation_path, registry)


    if args.command == "attention":
        return execute_attention(args, registry, resolved_installation_path)

    if args.command == "mail":
        return execute_mail(args, registry, resolved_installation_path)

    if args.command == "agent":
        return execute_agent(args, registry, resolved_installation_path)

    if args.command == "wake":
        return execute_wake(args, registry, resolved_installation_path)


    if args.command == "health":
        descriptor = load_installation_descriptor(resolved_installation_path)
        data = effective_data_root(descriptor)
        if not data.is_dir():
            raise CliError("安装 data_root 不存在。", error_code="installation_data_root_unavailable")
        return {"ok": True, "backend": "local_files", "installation": str(resolved_installation_path),
                "data_root": str(data), "http_service_required": False, "runtime_verified": False}


    if args.command == "project":
        if creates_registration:
            homes = ([args.home_id] if args.project_command == "home-add"
                     else [args.coordinator, *(args.home or ())])
            _validate_new_staff_homes(registry, args.project_id, homes, resolved_installation_path)
        if args.project_command == "register":
            result = registry.register(
                args.project_id, root_path=args.root,
                coordinator_home_id=args.coordinator,
                homes=args.home or (),
            )
            return {"ok": True, **result}
        if args.project_command == "home-add":
            return {"ok": True, **registry.add_home(
                args.project_id, args.home_id, expected_fingerprint=args.expected_fingerprint
            )}
        if args.project_command == "experience":
            project = registry.read_record(args.project_id)
            path = Path(posix_windows_drive_locator(project["root_path"])) / "Materials" / "TIPS.md"
            return {"ok": True, "path": str(path), "raw_markdown": path.read_text(encoding="utf-8")}
        # Project is a locator, not an alternative TODO / Human / progress model.
        return {"ok": True, "project": registry.read_record(args.project_id)}


    raise CliError("unsupported command", error_code="unsupported_command")


def render_plain_error(exc: CliError) -> str:
    lines = [f"ERROR [{exc.error_code or 'cli_error'}]: {exc}"]
    os_error = (exc.details or {}).get("os_error")
    if os_error:
        lines.append(f"CAUSE: {os_error}")
    for issue in (exc.details or {}).get("issues") or []:
        locator = issue.get("locator") or issue.get("path") or ""
        lines.append(
            f"- [{issue.get('kind') or 'item'}] {issue.get('raw') or locator}"
            f" -> {issue.get('reason') or 'unknown'}"
        )
    if exc.hint:
        lines.append(f"HINT: {exc.hint}")
    if exc.operation_id:
        lines.append(f"operation: {exc.operation_id}")
    if exc.revision is not None:
        lines.append(f"revision: {exc.revision}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """One invocation owns one resolved installation and error boundary.

    This resembles a C++ executable's ``main`` plus argument parser. Every
    domain exception is translated into a stable CLI error at this edge;
    library and writer functions stay independently unit-testable.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    installation_path = resolve_installation_path(args.installation_file)
    # All Home/Contact helpers use this one explicit installation, including
    # cross-project delivery. Scope is this invocation, restored for embedding.
    previous = os.environ.get("PAOS_INSTALLATION_FILE")
    previous_roots = os.environ.get("PAOS_LIBRARY_ROOTS_CONFIG")
    os.environ["PAOS_INSTALLATION_FILE"] = str(installation_path)
    # Generated ENTRY commands pin the selected registry for this invocation.
    # Other commands keep the pre-existing environment/installation priority.
    if args.library_roots_config:
        os.environ["PAOS_LIBRARY_ROOTS_CONFIG"] = str(
            Path(posix_windows_drive_locator(args.library_roots_config)).expanduser().resolve()
        )
    try:
        result = execute(args, ProjectRegistry(installation_path), installation_path=installation_path)
        print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if isinstance(result, dict) and result.get("ok") is False else 0
    except (CliError, RegistryProblem, InstallationProblem, LibraryProblem, NumbersProblem, WorkstationProblem,
            HomeProblem, MailProblem, NoticeProblem, AttentionServiceProblem, TodoProblem,
            SqliteError, OSError, ValueError) as exc:
        error = exc if isinstance(exc, CliError) else CliError(str(exc),
            error_code=getattr(exc, "code", "local_operation_failed"),
            details=getattr(exc, "details", {}))
        print(json.dumps(error.as_dict(), ensure_ascii=False) if args.json_output
              else render_plain_error(error), file=sys.stderr)
        return 1
    finally:
        if previous is None:
            os.environ.pop("PAOS_INSTALLATION_FILE", None)
        else:
            os.environ["PAOS_INSTALLATION_FILE"] = previous
        if args.library_roots_config:
            if previous_roots is None:
                os.environ.pop("PAOS_LIBRARY_ROOTS_CONFIG", None)
            else:
                os.environ["PAOS_LIBRARY_ROOTS_CONFIG"] = previous_roots


def _load_roots(installation_path):
    installation = load_installation_descriptor(installation_path)
    return load_library_roots(resolve_library_roots_path(installation=installation))


if __name__ == "__main__":
    raise SystemExit(main())
