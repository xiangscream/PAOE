"""工位任务的文件写入。语法集中在 paos_todo_format，主动查看原文不会上锁。

一次只写一张任务表。普通任务动作按任务号改动，保留其余手写段落。
只有拿着旧副本整批替换，才要求调用者提供旧副本的版本。
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

from paos_todo_format import (
    CURRENT_FIELDS, GUIDANCE_FIELDS, LIST_CURRENT_FIELDS, TASK_MARKERS, TASK_SCHEMA,
    TASK_STATES, TODO_SCHEMA, TodoProblem, normalize_task, parse_todo, render_todo,
    split_present, task_beginnings, task_header_id, _bad, _control, _current_lines,
    _refs, _scalar, _task_lines, _TASK_LINE,
)

def read_todo(path: Path) -> dict[str, Any]:
    """读取一份本人笔记，附上交接时可直接打开的原件位置。"""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise TodoProblem("todo_unreadable", f"TODO 无法读取：{path}", {"path": str(path)}) from exc
    return {**parse_todo(text), "path": str(path)}


def fingerprint_todo(path: Path) -> str:
    """取整份稿件的版本，供显式替换或老接口调用。"""
    try: return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError as exc: raise TodoProblem("todo_unreadable", f"TODO 无法读取：{path}") from exc


@contextlib.contextmanager
def todo_lock(path: Path, *, timeout: float = 10.0) -> Iterator[None]:
    """只在本工位读改写期间排队。进程退出由系统释放，不留 .lock，不反复探盘。"""
    parent = Path(path).parent
    parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        import fcntl
        fd = os.open(parent, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)
        return

    from ctypes import WinDLL, WinError, get_last_error, wintypes as w
    kernel = WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes, create.restype = (w.LPVOID, w.BOOL, w.LPCWSTR), w.HANDLE
    wait = kernel.WaitForSingleObject
    wait.argtypes, wait.restype = (w.HANDLE, w.DWORD), w.DWORD
    kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = (w.HANDLE,)
    # 替换笔记会换文件编号，父目录在同一工位保持不变。
    folder = parent.stat()
    handle = create(None, False, f"Local\\PAOE.todo.{folder.st_dev}.{folder.st_ino}")
    if not handle:
        raise WinError(get_last_error())
    try:
        ready = wait(handle, max(0, int(timeout * 1000)))
        if ready == 258:  # WAIT_TIMEOUT
            raise TodoProblem("todo_lock_timeout", f"工位仍在写入待办：{path}")
        # WAIT_ABANDONED 也表示已接管。重新读原件可以看见上一次真正完成的写入。
        if ready not in (0, 128):
            raise WinError(get_last_error())
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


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


def task_snapshot(home: dict[str, Any], task_id: str) -> tuple[Path, str, dict, dict]:
    """只读一次 TODO，返回路径、整表指纹、文档和其中的任务对象。改任务也会改内存中的文档。"""
    path = Path(home["home_path"]) / "TODO.md"
    raw = path.read_bytes()
    doc, task = parse_home_task(home, task_id, raw)
    return path, hashlib.sha256(raw).hexdigest(), doc, task


def render(doc: dict[str, Any]) -> str:
    """把候选文档渲染成合法 TODO 文本。调用者可先验证格式再提交外部动作。"""
    return render_todo(
        home_kind=doc["home_kind"],
        home_id=doc["home_id"],
        project_id=doc["project_id"],
        pinned=doc["pinned"],
        tasks=doc["tasks"],
        **doc["current"],
    )


def with_refs(existing: Sequence[str], extra: Sequence[str]) -> list[str]:
    """按首次出现顺序合并原件引用，重入时不追加同一来源。"""
    return list(dict.fromkeys([*existing, *extra]))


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


def _patch_tasks(raw: bytes, previous: dict, doc: dict, *,
                 added: dict[str, str] | None = None, numbered: bool = False) -> str:
    """按稳定任务号定位，局部替换机器维护的字段。

    人可以在任务标题下补充原话、判断和试过的办法。行号会随手写内容
    改变，所以只在本次读取的文本里用行号切片。未改的任务整段沿用，
    改动项把手写说明与原有正文一起放在工具字段之前。删除责任另走退表入口。
    """
    lines = raw.decode("utf-8-sig").splitlines(keepends=True)
    eol = "\r\n" if b"\r\n" in raw else "\n"
    current = next(i for i, line in enumerate(lines) if line.rstrip("\r\n") == "# Current")
    tasks = next(i for i, line in enumerate(lines) if line.rstrip("\r\n") == "# Tasks")
    starts = list(task_beginnings(lines, tasks + 1).values())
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
        addition = (added or {}).get(item["id"])
        if item == old and not addition:
            output.extend(lines[start:end])
            continue
        item = normalize_task(item)
        if item["body"] != old["body"]:
            _bad("工具只更新任务字段，请直接编辑任务正文。")
        # Preserve the original prose bytes on ordinary edits. Only a
        # handwritten section inside the field list needs regrouping.
        short = lines[start].startswith("## ")
        check = start + int(short)
        tail = next((i for i in range(check+1, end) if _control(lines[i].rstrip("\r\n"))), end)
        rendered = _task_lines({**item, "body": ""}, heading=short)
        header, *fields = rendered[int(short):]
        if short:
            output.append(lines[start])
        if item["title"] == old["title"]:
            header = lines[check].rstrip("\r\n")
            header = header[:3] + TASK_MARKERS[item["state"]] + header[4:]
        output.append(header + eol)
        if any(_TASK_LINE.fullmatch(row.rstrip("\r\n")) and not _control(row.rstrip("\r\n"))
               for row in lines[tail:end]):
            # The parser has joined all handwritten sections in source order.
            output.append(old["body"].replace("\n", eol) + eol)
        else:
            while tail > check + 1 and not lines[tail-1].strip():
                tail -= 1
            output.extend(lines[check+1:tail])
        if addition:
            if not output[-1].endswith("\n"):
                output.append(eol)
            output.append(eol + addition.strip().replace("\n", eol) + eol)
        if fields:
            if not output[-1].endswith("\n"):
                output.append(eol)
            output.append(eol.join(fields) + eol)
        if end < len(lines):
            output.append(eol)
    for item in updated.values():
        if not output[-1].endswith("\n"):
            output.append(eol)
        output.append(eol.join(_task_lines(normalize_task(item), heading=numbered)) + eol * 2)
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


def arm_checkpoints(task: dict, entry: str) -> bool:
    """Arm only the explicit arrangement for this natural business entry."""
    changed = False
    for point in task.get('checkpoints', []):
        if point['on'] == entry and not point['armed'] and not point['cancelled']:
            point['armed'] = True
            changed = True
    return changed


def checkpoint_schedule(task: dict, entry: str) -> dict:
    """返回本轮真实预约，不根据等待文字臆测时间。"""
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


_COUNTER = re.compile(r"^<!-- next: T([1-9]\d*) -->(?=\r?$)", re.M)


def next_number(doc: dict) -> int:
    """旧号不重排，手写跳号就接着往后，已收起的短号不再复用。"""
    marker = _COUNTER.search(doc["pinned"])
    taken = [int(t["id"][1:]) for t in doc["tasks"] if re.fullmatch("T[1-9][0-9]*",t["id"])]
    return max(int(marker[1]) if marker else 1, max(taken, default=0)+1)


def _save_edit(path: Path, raw: bytes, edited: str) -> None:
    """把这次手动动作发布为一次完整修改，保留原编码。"""
    encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    _write_locked(path, edited.encode(encoding))


def new_task(home: dict, title: str, plan: str, *, body: str = "", present: str = "") -> dict:
    """在本人的原表构建一项并聚焦。无需版本参数，不读取同事的文件。"""
    path = Path(home["home_path"]) / "TODO.md"
    with todo_lock(path):
        raw = path.read_bytes()
        old = parse_todo(raw.decode("utf-8-sig"))
        number = next_number(old)
        item = normalize_task(dict(id=f"T{number}", title=title, state="doing",
                                   plan=plan, body=body, present=present))
        doc = {**old, "tasks":[dict(t) for t in old["tasks"]]+[item], "current":dict(old["current"])}
        focus_task(doc, item)
        doc["current"]["updated_at"] = datetime.now(timezone.utc).isoformat()
        text = _patch_tasks(raw, old, doc, numbered=True)
        counter = f"<!-- next: T{number + 1} -->"
        if _COUNTER.search(old["pinned"]):
            text = _COUNTER.sub(counter, text, count=1)
        else:
            eol = "\r\n" if b"\r\n" in raw else "\n"
            text = text.replace("# Pinned"+eol, "# Pinned"+eol+counter+eol, 1)
        _save_edit(path, raw, text)
    return dict(ok=True, home=home["home_id"], task_id=item["id"],
                present=present, plan=item["plan"], path=str(path))


def add_turn(home: dict, task_id: str, *, note: Path, key: str, block: str, plan: str | None) -> bool:
    """写原话后再交还收信动作。重试时跳过已有锚点，保留后来调整过的下一步。"""
    from paos_note import append, note_of

    path = Path(home["home_path"]) / "TODO.md"
    with todo_lock(path):
        raw = path.read_bytes()
        doc, task = parse_home_task(home, task_id, raw)
        if note != note_of(home, task):
            raise ValueError("这项工作已经更换原稿，请沿新入口接续")
        personal = note == path
        existing = task["body"] if personal else note.read_text(encoding="utf-8-sig")
        if "^"+key in existing.splitlines():
            return False
        previous = {**doc, "tasks":[dict(t) for t in doc["tasks"]], "current":dict(doc["current"])}
        if plan is not None:
            task["plan"] = _scalar(plan, "plan")
            if "task:"+task_id in doc["current"]["context_refs"]:
                doc["current"].update(next_action=task["plan"] or task["title"],
                                      updated_at=datetime.now(timezone.utc).isoformat())
        if personal or task["plan"] != next(t["plan"] for t in previous["tasks"] if t["id"]==task_id):
            text = _patch_tasks(raw, previous, doc, added={task_id:block} if personal else None)
            _save_edit(path,raw,text)
        if not personal:
            append(note, block)
        return True
