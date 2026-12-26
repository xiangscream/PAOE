"""PAOS TODO v4: one Obsidian-readable Home fact, not a generated workbench.

Only identity belongs in frontmatter. Pinned is free Markdown. Current is a
small, single-writer machine-readable section; Tasks are native Markdown
checkboxes (their markers, not a second state field, own task state).

Full writes and Current updates share the same cross-process lock, raw-byte
fingerprint and atomic publish. There is intentionally no v3 compatibility path.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import SplitResult, unquote, urlsplit

TODO_SCHEMA = "paos-todo/v4"
TASK_SCHEMA = "paos-todo-task/v1"
TASK_MARKERS = {"todo": " ", "doing": "/", "waiting": "?", "done": "x", "cancelled": "-"}
MARKER_STATES = {value: key for key, value in TASK_MARKERS.items()}
TASK_STATES = frozenset(TASK_MARKERS)
CURRENT_FIELDS = {
    "objective": "Objective",
    "doing": "Doing",
    "next_action": "Next action",
    "waiting": "Waiting",
    "inflight": "Inflight",
    "context_refs": "Context refs",
    "result_refs": "Result refs",
    "updated_at": "Updated at",
}
LIST_CURRENT_FIELDS = frozenset({"context_refs", "result_refs"})
TASK_FIELDS = {
    "plan": "Plan",
    "present": "Present",
    "waiting": "Waiting",
    "result": "Result",
    "artifact_ref": "Artifact",
    "source_refs": "Source refs",
    "acceptance_refs": "Acceptance refs",
    "notify_after": "Notify after",
    "checkpoints": "Checkpoints",
}
_TASK_LIST_FIELDS = {"source_refs", "acceptance_refs", "notify_after", "checkpoints"}
_TASK_HEADER = re.compile(r"^- \[([ /?x-])\] \*\*([A-Za-z0-9][A-Za-z0-9._-]*)\*\* · (.+)$")
_CURRENT_LINE = re.compile(r"^- \*\*([^*]+):\*\*(?: (.*))?$")
_TASK_LINE = re.compile(r"^  - \*\*([^*]+):\*\*(?: (.*))?$")
_NOTIFY_TO = re.compile(r"^    - \*\*To:\*\* (.+)$")
_NOTIFY_FIELDS = {"When": "when", "Source": "source_ref", "Guide ref": "guide_ref", "Note": "note"}
_NOTIFY_FIELD = re.compile(r"^      - \*\*([^*]+):\*\* (.*)$")
GUIDANCE_FIELDS = ("guide_ref", "note")
_TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


class TodoProblem(RuntimeError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def _bad(message: str, *, line: int | None = None, code: str = "todo_invalid") -> None:
    raise TodoProblem(code, message, {"line_no": line} if line is not None else {})


def _scalar(value: Any, name: str, *, required: bool = False, max_chars: int = 2000) -> str:
    if not isinstance(value, str):
        _bad(f"{name} 必须是文本，不能自动把对象转换为字符串。")
    if "\n" in value or "\r" in value or len(value) > max_chars:
        _bad(f"{name} 只能是一行，最多 {max_chars} 字；长原文放 Pinned 或来源文件。")
    value = value.strip()
    if required and not value:
        _bad(f"{name} 不能为空。")
    return value


def _refs(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (tuple, list)):
        _bad(f"{name} 必须是引用列表。")
    return [_scalar(item, name, required=True, max_chars=1000) for item in value]


def _guidance_fields(item, name):
    return {key: _scalar(item[key], f"{name}.{key}", required=True)
            for key in GUIDANCE_FIELDS if key in item}


def split_present(locator: str) -> tuple[str, SplitResult]:
    """解析作者给出的展示地址，不查库、不打开文件。空项目号表示沿用任务所属库。"""
    address = urlsplit(locator)
    if address.scheme == "https":
        if not address.hostname or address.username is not None:
            _bad("呈现链接须有主机名且不能包含用户信息。")
        return "", address
    project = ""
    path = address.path
    if address.scheme == "project":
        project, sep, path = path.partition("/")
        if not sep or not re.fullmatch(r"[123][0-9]{3}", project):
            _bad("跨库呈现入口请用 project:项目号/相对路径。")
    elif address.scheme:
        _bad("呈现入口须用项目相对路径、project:项目号/相对路径或 HTTPS。")
    local = unquote(path).replace("\\", "/")
    if address.netloc or not local or local.startswith("/") or ".." in local.split("/") or ":" in local:
        _bad("呈现入口不能越出项目。")
    return project, address._replace(path=local)


def _control(row):
    """Only the task fields owned by the CLI are structural."""
    match = _TASK_LINE.fullmatch(row)
    return match if match and match[1] in TASK_FIELDS.values() else None


def normalize_task(task: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(task, dict):
        _bad("任务必须是对象。")
    unknown = set(task) - {"schema", "id", "title", "state", "body", *TASK_FIELDS}
    if unknown:
        _bad(f"任务包含不支持的字段：{sorted(unknown)}。")
    ident = _scalar(task.get("id"), "task.id", required=True, max_chars=120)
    if not _TASK_ID.fullmatch(ident):
        _bad(f"非法任务 ID：{ident}")
    title = _scalar(task.get("title"), "task.title", required=True, max_chars=1000)
    state = task.get("state", "todo")
    if state not in TASK_STATES:
        _bad(f"任务状态必须是 {sorted(TASK_STATES)} 之一。")
    body = task.get("body", "")
    if not isinstance(body, str) or any(_TASK_HEADER.fullmatch(row) or _control(row)
                                        or row.startswith("# ") for row in body.splitlines()):
        _bad("任务正文不能嵌入任务头、顶级标题或工具字段。")
    present = _scalar(task.get("present", ""), "task.present")
    if present:
        split_present(present)
    notify = task.get("notify_after") or []
    if not isinstance(notify, list):
        _bad("notify_after 必须是对象列表。")
    normalized_notify = []
    for item in notify:
        if not isinstance(item, dict) or set(item) - {"to", "when", "source_ref", *GUIDANCE_FIELDS}:
            _bad("notify_after 仅允许 to/when/source_ref/guide_ref/note 对象。")
        normalized_notify.append({
            "to": _scalar(item.get("to"), "notify_after.to", required=True),
            "when": _scalar(item.get("when"), "notify_after.when", required=True),
            "source_ref": _scalar(item.get("source_ref", ""), "notify_after.source_ref"),
            **_guidance_fields(item, "notify_after"),
        })
    checkpoints = task.get('checkpoints') or []
    if not isinstance(checkpoints, list):
        _bad('checkpoints 必须为对象列表。')
    points = []
    from datetime import datetime
    for point in checkpoints:
        required = {'id', 'on', 'at', 'source_ref', 'armed', 'cancelled'}
        if not isinstance(point, dict) or set(point) - set(GUIDANCE_FIELDS) != required:
            _bad('检查点须含id/on/at/source_ref/armed/cancelled。')
        ident_point = _scalar(point['id'], 'checkpoint.id', required=True)
        entry = _scalar(point['on'], 'checkpoint.on', required=True)
        if not _TASK_ID.fullmatch(ident_point) or entry not in {'manual', 'claim', 'doing', 'stage'}:
            _bad('检查点ID或接入点无效。')
        try:
            due = datetime.fromisoformat(point['at'])
            if due.tzinfo is None:
                raise ValueError('timezone required')
        except (TypeError, ValueError):
            _bad('检查点at需要带时区的ISO日期时间。')
        if type(point['armed']) is not bool or type(point['cancelled']) is not bool:
            _bad('检查点armed/cancelled需要布尔值。')
        points.append({**point, 'source_ref': _scalar(point['source_ref'], 'checkpoint.source_ref', required=True),
                       **_guidance_fields(point, 'checkpoint')})
    if len({p['id'] for p in points}) != len(points):
        _bad('同Task的检查点ID不能重复。')
    return {
        "schema": TASK_SCHEMA, "id": ident, "title": title, "state": state,
        "body": body.strip("\n"), "plan": _scalar(task.get("plan", ""), "task.plan"),
        "present": present,
        "waiting": _scalar(task.get("waiting", ""), "task.waiting"),
        "result": _scalar(task.get("result", ""), "task.result"),
        "artifact_ref": _scalar(task.get("artifact_ref", ""), "task.artifact_ref"),
        "source_refs": _refs(task.get("source_refs", []), "task.source_refs"),
        "acceptance_refs": _refs(task.get("acceptance_refs", []), "task.acceptance_refs"),
        "notify_after": normalized_notify,
        "checkpoints": points,
    }


def _validate_identity(home_kind: str, home_id: str, project_id: str) -> None:
    if home_kind not in {"project_agent", "rooter"}:
        _bad("home_kind 只允许 project_agent 或 rooter。")
    _scalar(home_id, "home_id", required=True, max_chars=160)
    _scalar(project_id, "project_id", max_chars=160)
    if home_kind == "project_agent" and not project_id:
        _bad("project_agent 必须有 project_id。")
    if home_kind == "rooter" and project_id:
        _bad("Rooter 是安装级工位，project_id 应为空。")


def _current_lines(current: dict[str, Any]) -> list[str]:
    output: list[str] = []
    for key, label in CURRENT_FIELDS.items():
        value = current.get(key, [] if key in LIST_CURRENT_FIELDS else "")
        if key in LIST_CURRENT_FIELDS:
            values = _refs(value, key)
            if values:
                output.append(f"- **{label}:**")
                output.extend(f"  - {item}" for item in values)
        else:
            value = _scalar(value, key, required=key in {"objective", "next_action"})
            if value:
                output.append(f"- **{label}:** {value}")
    return output


def _task_lines(task):
    """Keep editable Markdown above the structured fields of one task."""
    lines = []
    marker = TASK_MARKERS[task["state"]]
    lines += [f"- [{marker}] **{task['id']}** · {task['title']}"]
    lines.extend(task["body"].splitlines())
    for key, label in TASK_FIELDS.items():
        value = task[key]
        if key in {"source_refs", "acceptance_refs"}:
            if value:
                lines += [f"  - **{label}:**"] + [f"    - {ref}" for ref in value]
        elif key == "notify_after":
            if value:
                lines.append("  - **Notify after:**")
                for notice in value:
                    lines += [f"    - **To:** {notice['to']}", f"      - **When:** {notice['when']}"]
                    for field, key in _NOTIFY_FIELDS.items():
                        if key != "when" and notice.get(key):
                            lines.append(f"      - **{field}:** {notice[key]}")
        elif key == 'checkpoints':
            if value:
                lines.append('  - **Checkpoints:**')
                lines += ['    - ' + json.dumps(p, ensure_ascii=False, separators=(',', ':')) for p in value]
        elif value:
            lines.append(f"  - **{label}:** {value}")
    return lines


def render_todo(*, home_kind: str, home_id: str, project_id: str = "",
                pinned: str = "", objective: str, next_action: str,
                doing: str = "", waiting: str = "", inflight: str = "",
                context_refs: Iterable[str] = (), result_refs: Iterable[str] = (),
                updated_at: str = "", tasks: Iterable[dict[str, Any]] = ()) -> str:
    _validate_identity(home_kind, home_id, project_id)
    if not isinstance(pinned, str):
        _bad("Pinned 必须是 Markdown 文本。")
    if any(line.strip() in {"# Pinned", "# Current", "# Tasks"} for line in pinned.splitlines()):
        _bad("Pinned 内不能嵌套保留的一级标题；使用二级标题。")
    current = dict(objective=objective, doing=doing, next_action=next_action, waiting=waiting,
                   inflight=inflight, context_refs=list(context_refs or []),
                   result_refs=list(result_refs or []), updated_at=updated_at)
    task_rows = [normalize_task(t) for t in tasks]
    ids = [t["id"] for t in task_rows]
    if len(set(ids)) != len(ids):
        _bad("任务 ID 不允许重复。")
    lines = ["---", f"schema: {json.dumps(TODO_SCHEMA)}",
             f"home_kind: {json.dumps(home_kind)}", f"home_id: {json.dumps(home_id, ensure_ascii=False)}",
             f"project_id: {json.dumps(project_id)}", "---", "", "# Pinned", ""]
    if pinned.strip("\n"):
        lines += pinned.strip("\n").splitlines()
    lines += ["", "# Current", ""] + _current_lines(current) + ["", "# Tasks", ""]
    for task in task_rows:
        lines.extend(_task_lines(task))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _frontmatter(lines: list[str]) -> tuple[dict[str, str], int]:
    if not lines or lines[0] != "---":
        _bad("TODO 缺少 Obsidian frontmatter。", line=1)
    meta: dict[str, str] = {}
    for i in range(1, len(lines)):
        if lines[i] == "---":
            if set(meta) != {"schema", "home_kind", "home_id", "project_id"}:
                _bad("frontmatter 只能并且必须包含 schema、home_kind、home_id、project_id。")
            return meta, i + 1
        if not lines[i].strip() or ":" not in lines[i]:
            _bad("frontmatter 只能使用简单文本属性。", line=i+1)
        key, val = lines[i].split(":", 1)
        if key not in {"schema", "home_kind", "home_id", "project_id"} or key in meta:
            _bad(f"重复或未知属性：{key}", line=i+1)
        val = val.strip()
        if val.startswith('"'):
            try: val = json.loads(val)
            except (ValueError, TypeError): _bad(f"frontmatter 属性 {key} 引号不完整。", line=i+1)
        meta[key] = _scalar(val, key)
    _bad("frontmatter 未闭合。")
    raise AssertionError


def _section_range(lines: list[str], begin: int, title: str) -> tuple[int, int]:
    starts = [i for i in range(begin, len(lines)) if lines[i] == title]
    if len(starts) != 1:
        _bad(f"TODO 应有且只有一个 {title}。")
    start = starts[0]
    end = next((i for i in range(start+1, len(lines)) if lines[i].startswith("# ")), len(lines))
    return start, end


def _parse_current(rows: list[str], first_line: int) -> dict[str, Any]:
    inverse = {value: key for key, value in CURRENT_FIELDS.items()}
    current: dict[str, Any] = {}
    active_list = None
    for offset, line in enumerate(rows):
        if not line.strip():
            continue
        if (match := _CURRENT_LINE.fullmatch(line)):
            label, body = match.group(1), (match.group(2) or "")
            if label not in inverse:
                _bad(f"未知 Current 字段：{label}", line=first_line+offset)
            key = inverse[label]
            if key in current:
                _bad(f"重复 Current 字段：{label}", line=first_line+offset)
            if key in LIST_CURRENT_FIELDS:
                if body:
                    _bad(f"{label} 应使用缩进 Markdown 列表。", line=first_line+offset)
                current[key] = []
                active_list = key
            else:
                current[key] = _scalar(body, key, required=key in {"objective", "next_action"})
                active_list = None
            continue
        if active_list and line.startswith("  - "):
            current[active_list].append(_scalar(line[4:], active_list, required=True, max_chars=1000))
            continue
        _bad("Current 中只能写可识别的 Markdown 属性列表；长说明放 Pinned。", line=first_line+offset)
    if not current.get("objective") or not current.get("next_action"):
        _bad("Current 必须包含 Objective 和 Next action。")
    return {**{"doing": "", "waiting": "", "inflight": "", "context_refs": [], "result_refs": [], "updated_at": ""}, **current}


def task_header_id(line):
    """Only a full task header ends the previous task's Markdown body."""
    match = _TASK_HEADER.fullmatch(line.rstrip("\r\n"))
    return match[2] if match else None


def _parse_tasks(rows: list[str], first_line: int) -> list[dict[str, Any]]:
    inverse = {v: k for k, v in TASK_FIELDS.items()}
    tasks: list[dict[str, Any]] = []
    task: dict[str, Any] | None = None
    current_list: str | None = None
    current_notice: dict[str, str] | None = None
    prose = False
    for offset, line in enumerate(rows):
        if not line.strip():
            if prose:
                task["body"] += line + "\n"
            continue
        if match := _TASK_HEADER.fullmatch(line):
            if task is not None:
                tasks.append(normalize_task(task))
            marker, ident, title = match.groups()
            task = {"id": ident, "title": title, "state": MARKER_STATES[marker], "body": ""}
            prose = True
            current_list = None
            current_notice = None
            continue
        if task is None:
            _bad("Tasks 仅支持 Markdown checkbox 任务；格式为 - [ ] **T-001** · 标题。", line=first_line+offset)
        field = _TASK_LINE.fullmatch(line)
        if field and field[1] not in inverse:
            # Handwritten Markdown can follow machine fields. Keep it with
            # the task body, including any following continuation lines.
            prose = True
            current_list = current_notice = None
            task["body"] += line + "\n"
            continue
        if prose and not field:
            # A Markdown link, wikilink or bold phrase is ordinary prose.
            # Reserve checkbox rows and the colon-bearing field syntax.
            if (re.match(r"^- \[[^\[\]]?\](?:\s|$)", line)
                    or re.match(r"^  - \*\*[^*]+:", line)):
                _bad(f"任务 {task['id']} 的任务头或工具字段不完整。", line=first_line+offset)
            task["body"] += line + "\n"
            continue
        prose = False
        if match := field:
            label, val = match.group(1), match.group(2) or ""
            key = inverse[label]
            if key in task:
                _bad(f"重复任务字段：{label}", line=first_line+offset)
            if key in _TASK_LIST_FIELDS:
                if val:
                    _bad(f"{label} 应为缩进列表。", line=first_line+offset)
                task[key] = []
                current_list = key
            else:
                task[key] = _scalar(val, key)
                current_list = None
            current_notice = None
            continue
        if current_list == "notify_after" and (m := _NOTIFY_TO.fullmatch(line)):
            current_notice = {"to": m.group(1).strip()}
            task["notify_after"].append(current_notice)
            continue
        if current_list == "notify_after" and current_notice is not None:
            if (m := _NOTIFY_FIELD.fullmatch(line)) and (key := _NOTIFY_FIELDS.get(m.group(1))):
                if key in current_notice:
                    _bad(f"重复通知字段：{m.group(1)}。", line=first_line+offset)
                current_notice[key] = m.group(2).strip()
                continue
        if current_list == 'checkpoints' and line.startswith('    - '):
            try:
                task['checkpoints'].append(json.loads(line[6:]))
            except json.JSONDecodeError:
                _bad('检查点条目需要JSON对象。', line=first_line+offset)
            continue
        if current_list in {"source_refs", "acceptance_refs"} and line.startswith("    - "):
            task[current_list].append(_scalar(line[6:], current_list, required=True, max_chars=1000))
            continue
        _bad("任务内容不符合既有 Markdown 列表合同。", line=first_line+offset)
    if task is not None:
        tasks.append(normalize_task(task))
    ids = [t["id"] for t in tasks]
    if len(ids) != len(set(ids)):
        _bad("任务 ID 重复。")
    return tasks


def parse_todo(text: str) -> dict[str, Any]:
    if not isinstance(text, str):
        _bad("TODO 必须是 UTF-8 文本。")
    lines = text.splitlines()
    meta, start = _frontmatter(lines)
    if meta["schema"] != TODO_SCHEMA:
        _bad(f"TODO schema 必须为 {TODO_SCHEMA}。", code="todo_schema_invalid")
    _validate_identity(meta["home_kind"], meta["home_id"], meta["project_id"])
    pinned_begin, pinned_end = _section_range(lines, start, "# Pinned")
    current_begin, current_end = _section_range(lines, start, "# Current")
    tasks_begin, tasks_end = _section_range(lines, start, "# Tasks")
    if not (start <= pinned_begin < current_begin < tasks_begin and
            pinned_end == current_begin and current_end == tasks_begin and tasks_end == len(lines)):
        _bad("TODO 必须依次包含 # Pinned、# Current、# Tasks，且无额外顶级区段。")
    if any(line.strip() for line in lines[start:pinned_begin]):
        _bad("frontmatter 与 Pinned 之间不能有未登记正文。")
    pinned = "\n".join(lines[pinned_begin+1:pinned_end]).strip("\n")
    current = _parse_current(lines[current_begin+1:current_end], current_begin+2)
    tasks = _parse_tasks(lines[tasks_begin+1:tasks_end], tasks_begin+2)
    counts = {state: sum(t["state"] == state for t in tasks) for state in sorted(TASK_STATES)}
    counts["total"] = len(tasks)
    return {"schema": TODO_SCHEMA, "home_kind": meta["home_kind"],
            "home_id": meta["home_id"], "project_id": meta["project_id"],
            "pinned": pinned, "current": current, "tasks": tasks, "counts": counts}


def read_todo(path: Path) -> dict[str, Any]:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise TodoProblem("todo_unreadable", f"TODO 无法读取：{path}", {"path": str(path)}) from exc
    return {**parse_todo(text), "path": str(path)}


def fingerprint_todo(path: Path) -> str:
    try: return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError as exc: raise TodoProblem("todo_unreadable", f"TODO 无法读取：{path}") from exc


LOCK_TIMEOUT_SECONDS = 10.0
LOCK_POLL_SECONDS = 0.05


@contextlib.contextmanager
def todo_lock(path: Path, *, timeout: float = LOCK_TIMEOUT_SECONDS):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f".{path.name}.lock.v2")
    deadline = time.monotonic() + max(0., float(timeout))
    acquired = False
    body_error = None
    try:
        while True:
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise TodoProblem("todo_lock_timeout", f"TODO 写锁等待超时：{path}")
                time.sleep(min(LOCK_POLL_SECONDS, max(deadline-time.monotonic(), 0)))
            except OSError as exc:
                raise TodoProblem("todo_lock_error", f"TODO 写锁不可访问：{path}") from exc
            else:
                acquired = True
                os.close(fd)
                break
        try:
            yield
        except BaseException as exc:
            body_error = exc
            raise
    finally:
        if acquired:
            try: lock_path.unlink()
            except FileNotFoundError: pass
            except OSError as exc:
                if body_error is None:
                    raise TodoProblem("todo_lock_error", f"TODO 写锁无法释放：{path}") from exc


def _write_locked(path: Path, data: bytes, *, create_only: bool = False,
                  expected_fingerprint: str | None = None) -> None:
    """在调用方持锁时暂存并替换。替换前失败保留旧文件，退出时移除临时文件。"""
    current = hashlib.sha256(path.read_bytes()).hexdigest() if expected_fingerprint is not None and path.exists() else None
    if expected_fingerprint is not None and current != expected_fingerprint:
        raise TodoProblem("todo_fingerprint_conflict", "TODO 已被其他写者修改，请重新读取。",
                          {"expected": expected_fingerprint, "actual": current})
    if create_only and path.exists():
        raise TodoProblem("todo_exists", f"TODO 已存在：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    stage = path.parent / f".{path.name}.staging-{uuid.uuid4().hex}"
    try:
        stage.write_bytes(data)
        if create_only:
            try: os.link(stage, path)
            except FileExistsError as exc: raise TodoProblem("todo_exists", f"TODO 已存在：{path}") from exc
        else:
            os.replace(stage, path)
    finally:
        stage.unlink(missing_ok=True)


def focus_task(doc: dict[str, Any], target: dict[str, Any]) -> None:
    """Move an unambiguous legacy wait before changing the task pointer."""
    current = doc["current"]
    refs = current["context_refs"]
    ids = [r[5:] for r in refs if r.startswith("task:")]
    if ids == [target["id"]]:
        return
    previous = next((t for t in doc["tasks"] if ids == [t["id"]]), None)
    waiting = current["waiting"]
    if waiting:
        if (not previous or previous["state"] in {"done", "cancelled"}
                or previous["waiting"] not in ("", waiting)):
            _bad("Current 等待归属不清，请先核对原任务。")
        previous["waiting"] = waiting
    if previous and not previous.get("plan") and previous["state"] not in {"done", "cancelled"}:
        previous["plan"] = current["next_action"]
    current.update(context_refs=["task:" + target["id"], *(r for r in refs if not r.startswith("task:"))],
                   objective=target["title"], doing="", waiting="",
                   next_action=target.get("plan") or target.get("waiting") or target["title"])


def parse_home_task(home: dict, task_id: str, raw: bytes) -> tuple[dict, dict]:
    """Resolve one stable task ID and verify the registered Home in the same read."""
    doc = parse_todo(raw.decode("utf-8-sig"))
    if (doc["home_kind"], doc["home_id"], doc["project_id"]) != (
        home["home_kind"],
        home["home_id"],
        home["project_id"],
    ):
        raise ValueError("TODO 身份与登记工位不一致")
    task = next((item for item in doc["tasks"] if item["id"] == task_id), None)
    if task is None:
        raise ValueError(f"本人 TODO 没有任务 {task_id}")
    return doc, task


def update_task(home: dict[str, Any], task_id: str, *, plan: str | None = None,
                present: str | None = None, focus: bool = False) -> dict[str, Any]:
    """按任务号更新指定字段，返回是否写入以及最后的计划和展示入口。

    锁前读取用来发现同字段冲突，锁内读取才是修改底稿。无关编辑随底稿保留。
    冲突在替换前返回现值和拟改值。外部编辑器不受此锁约束，最后读取到替换
    之间发生的手改仍可能被覆盖。
    """
    path = Path(home["home_path"]) / "TODO.md"
    updates = {key: _scalar(value, key) for key, value in (("plan", plan), ("present", present))
               if value is not None}
    if not updates and not focus:
        _bad("请指定 --plan、--present 或 --focus。")
    before, observed = parse_home_task(home, task_id, path.read_bytes())
    with todo_lock(path):
        raw = path.read_bytes()
        doc, task = parse_home_task(home, task_id, raw)
        if task["state"] in {"done", "cancelled"}:
            _bad("已结束任务不能更新打算或切换焦点。")
        current = doc["current"]
        anchor = "task:" + task_id
        changes = [(field, observed[field], task[field], value) for field, value in updates.items()]
        # A focus is a task pointer. Added evidence is independent of that pointer.
        prior_focus = [r for r in before["current"]["context_refs"] if r.startswith("task:")]
        live_focus = [r for r in current["context_refs"] if r.startswith("task:")]
        if focus:
            changes.append(("focus", prior_focus, live_focus, [anchor]))
        snapshot = {**doc, "tasks": [dict(item) for item in doc["tasks"]], "current": dict(current)}
        task.update(updates)
        if focus:
            focus_task(doc, task)
        if plan is not None and (focus or live_focus == [anchor]):
            current["next_action"] = task["plan"] or task["title"]
        # Compare the actual proposed Current values, including writes caused
        # by --focus together with --plan. No disk change precedes this check.
        for key in ("objective", "doing", "waiting", "next_action"):
            live = snapshot["current"][key]
            if current[key] != live:
                changes.append((key, before["current"][key], live, current[key]))
        for field, prior, live, proposed in changes:
            if live != prior and live != proposed:
                raise TodoProblem("todo_field_conflict", "同一字段已变化，请核对现值和拟改值。",
                                  {"task": task_id, "field": field, "current": live, "proposed": proposed})
        if current != snapshot["current"]:
            current["updated_at"] = datetime.now(timezone.utc).isoformat()
        changed = doc != snapshot
        if changed:
            text = _patch_tasks(raw, snapshot, doc)
            parse_todo(text)
            encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
            _write_locked(path, text.encode(encoding))
        return dict(ok=True, changed=changed, home=doc["home_id"], task_id=task_id,
                    plan=task["plan"], present=task["present"])


def _patch_tasks(raw: bytes, previous: dict, doc: dict) -> str:
    """按稳定任务号定位，局部替换机器维护的字段。

    人可以在任务标题下补充原话、判断和试过的办法。行号会随手写内容
    改变，所以只在本次读取的文本里用行号切片。未改的任务整段沿用，
    改动项把手写说明与原有正文一起放在工具字段之前。删除责任另走退表入口。
    """
    lines = raw.decode("utf-8-sig").splitlines(keepends=True)
    eol = "\r\n" if b"\r\n" in raw else "\n"
    current = next(i for i, line in enumerate(lines) if line.rstrip("\r\n") == "# Current")
    tasks = next(i for i, line in enumerate(lines) if line.rstrip("\r\n") == "# Tasks")
    starts = [i for i in range(tasks + 1, len(lines)) if task_header_id(lines[i])]
    starts.append(len(lines))
    output = lines[:current + 1]
    if doc["current"] == previous["current"]:
        output.extend(lines[current + 1:tasks])
    else:
        output.append(eol + eol.join(_current_lines(doc["current"])) + eol * 2)
    output.extend(lines[tasks:starts[0]])
    updated = {item["id"]: item for item in doc["tasks"]}
    if len(updated) != len(doc["tasks"]) or any(row["id"] not in updated for row in previous["tasks"]):
        _bad("局部更新不能移除任务或重复任务号。")
    for old, start, end in zip(previous["tasks"], starts, starts[1:]):
        item = updated.pop(old["id"])
        if item == old:
            output.extend(lines[start:end])
            continue
        item = normalize_task(item)
        if item["body"] != old["body"]:
            _bad("工具只更新任务字段，请直接编辑任务正文。")
        # Preserve the original prose bytes on ordinary edits. Only a
        # handwritten section inside the field list needs regrouping.
        tail = next((i for i in range(start+1, end) if _control(lines[i].rstrip("\r\n"))), end)
        header, *fields = _task_lines({**item, "body": ""})
        if item["title"] == old["title"]:
            # Keep the author's header spacing even on a checkbox transition.
            header = lines[start].rstrip("\r\n")
            header = header[:3] + TASK_MARKERS[item["state"]] + header[4:]
        output.append(header + eol)
        if any(_TASK_LINE.fullmatch(row.rstrip("\r\n")) and not _control(row.rstrip("\r\n"))
               for row in lines[tail:end]):
            # The parser has joined all handwritten sections in source order.
            output.append(old["body"].replace("\n", eol) + eol)
        else:
            while tail > start + 1 and not lines[tail-1].strip():
                tail -= 1
            output.extend(lines[start+1:tail])
        if fields:
            if not output[-1].endswith("\n"):
                output.append(eol)
            output.append(eol.join(fields) + eol)
        if end < len(lines):
            output.append(eol)
    for item in updated.values():
        if not output[-1].endswith("\n"):
            output.append(eol)
        output.append(eol.join(_task_lines(normalize_task(item))) + eol * 2)
    return "".join(output)


def write_todo(path: Path, text: str | dict, *, create_only: bool = False,
               expected_fingerprint: str | None = None, closeout_data=None,
               accepted_task="", start_home=None, installation_file=None) -> dict:
    """先写工位原件，再登记本次应返回的开工或收尾提示。

    传入字典表示局部编辑，依据读取时的文件指纹检查中途是否有人手改。
    冲突时重新读现稿再做决定，不能用旧内容整份覆盖。传入文本则是
    整份 TODO，适用于创建或显式替换。下面只处理本次状态变化，普通
    改字不应让同事再收到一次开工提示。
    """
    patch = isinstance(text, dict)
    with todo_lock(path):
        raw = Path(path).read_bytes() if Path(path).is_file() else None
        if patch:
            if raw is None or not expected_fingerprint or hashlib.sha256(raw).hexdigest() != expected_fingerprint:
                raise TodoProblem("todo_fingerprint_conflict", "TODO 已被其他写者修改，请重新读取。")
        previous = parse_todo(raw.decode("utf-8-sig")) if raw is not None else None
        if patch:
            text = _patch_tasks(raw, previous, text)
        candidate = parse_todo(text)
        starts = []
        if previous is not None:
            if installation_file and start_home:
                from paos_task_links import check_replacement
                check_replacement(installation_file, start_home, previous, candidate)
            old = {t['id']: t for t in previous['tasks']}
            changed = False
            for task in candidate['tasks']:
                if task['state'] == 'doing' and old.get(task['id'], {}).get('state') != 'doing':
                    changed |= arm_checkpoints(task, 'doing')
                    if start_home is not None and old.get(task['id'], {}).get('state') in (None, 'todo', 'waiting'):
                        from paos_mail_claim import has_prior_claim
                        if not has_prior_claim(start_home, task):
                            starts.append(task['id'])
            if changed and patch:
                text = _patch_tasks(raw, previous, candidate)
            elif changed:
                text = render_todo(home_kind=candidate['home_kind'], home_id=candidate['home_id'],
                    project_id=candidate['project_id'], pinned=candidate['pinned'],
                    tasks=candidate['tasks'], **candidate['current'])
        data = text.encode("utf-8-sig" if patch and raw.startswith(b"\xef\xbb\xbf") else "utf-8")
        if closeout_data is None:
            _write_locked(Path(path), data, create_only=create_only,
                          expected_fingerprint=expected_fingerprint)
            return {}

        from paos_guidance import start_guidance
        from paos_mint import ledger
        from paos_mint_closeout import observe

        # Serialize observation with the official write so the watcher cannot
        # reserve the same completion before the positive CLI receipt.
        with ledger(closeout_data) as db:
            db.execute("BEGIN IMMEDIATE")
            _write_locked(Path(path), data, create_only=create_only,
                          expected_fingerprint=expected_fingerprint)
            closeouts = observe(db, candidate, todo_path=path, previous=previous,
                                presented=True, accepted_task=accepted_task)
            hints = start_guidance(db, candidate['home_id'], starts)
            if closeouts:
                hints['closeout_hints'] = closeouts
            return hints


def arm_checkpoints(task, entry):
    """Arm only the explicit arrangement for this natural business entry."""
    changed = False
    for point in task.get('checkpoints', []):
        if point['on'] == entry and not point['armed'] and not point['cancelled']:
            point['armed'] = True
            changed = True
    return changed


def checkpoint_schedule(task, entry):
    points = [p['id'] for p in task.get('checkpoints', []) if p['on'] == entry and not p['cancelled']]
    return {'task_id': task['id'], 'entry': entry, 'state': 'arranged' if points else 'schedule_missing',
            'summary': '已预约定时复核' if points else '未预约定时复核。开工提示另见首次开工回执的 guidance_hint。',
            'checkpoint_ids': points}



def validate_current_updates(updates: dict[str, Any]) -> dict[str, Any]:
    """Pure validation reused before Notice read/handle and before disk updates."""
    if not updates or set(updates) - set(CURRENT_FIELDS):
        raise TodoProblem("todo_field_unsupported", "只能更新当前合同明确允许的字段。")
    return {key: (_refs(val, key) if key in LIST_CURRENT_FIELDS
                  else _scalar(val, key, required=key in {"objective", "next_action"}))
            for key, val in updates.items()}


def update_todo_current(path: Path, updates: dict[str, Any], *,
                        expected_fingerprint: str | None = None,
                        now: str | None = None, touch_updated_at: bool = True) -> dict[str, Any]:
    """Update Current only. Pinned + task bytes (and their EOL) are untouched.

    Treat the document like a parsed data structure but *write* it as a
    surgical byte slice. A full Markdown renderer would erase hand formatting.
    """
    path = Path(path)
    with todo_lock(path):
        raw = path.read_bytes()
        fp = hashlib.sha256(raw).hexdigest()
        if expected_fingerprint and expected_fingerprint != fp:
            raise TodoProblem("todo_fingerprint_conflict", "TODO 已被其他写者修改，请重新读取。",
                              {"expected": expected_fingerprint, "actual": fp})
        original = raw.decode("utf-8-sig")
        parsed = parse_todo(original)
        normalized = dict(parsed["current"])
        normalized.update(validate_current_updates(updates))
        if "context_refs" in updates and parsed["current"]["waiting"]:
            old = [r for r in parsed["current"]["context_refs"] if r.startswith("task:")]
            new = [r for r in normalized["context_refs"] if r.startswith("task:")]
            if old != new and normalized["waiting"]:
                _bad("切换前请核对等待归属，或用 task update --focus。")
        if all(normalized[key] == parsed["current"].get(key) for key in updates):
            return {"changed": False, "fingerprint": fp, "path": str(path),
                    "updated_at": parsed["current"].get("updated_at", "")}
        written_at = None
        if touch_updated_at and "updated_at" not in updates:
            written_at = now or datetime.now(timezone.utc).isoformat()
            normalized["updated_at"] = written_at
        eol = "\r\n" if b"\r\n" in raw else "\n"
        lines = original.splitlines(keepends=True)
        cur_idx = next(i for i, row in enumerate(lines) if row.strip() == "# Current")
        task_idx = next(i for i, row in enumerate(lines) if row.strip() == "# Tasks")
        prefix = "".join(lines[:cur_idx+1])
        suffix = "".join(lines[task_idx:])
        edited = prefix + eol + eol.join(_current_lines(normalized)) + eol*2 + suffix
        parse_todo(edited)
        encoded = edited.encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")
        _write_locked(path, encoded, expected_fingerprint=fp)
        return {"changed": True, "fingerprint": hashlib.sha256(encoded).hexdigest(),
                "path": str(path), "updated_at": written_at or normalized.get("updated_at", "")}
