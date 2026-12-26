"""A stage result belongs to the member's existing Task. The Data receipt resumes partial writes."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence, TypedDict

from paos_content import (changes_db, db_path, original_version, pack, record_version,
                          save_snapshot, scoped_file, snapshot_original)
from paos_todo import parse_home_task, render_todo, write_todo


class StageRequest(TypedDict):
    """同一工位、同一交付号重入时，按这些原始参数核对是否为同一笔。"""

    task: str
    artifacts: list[str]
    intents: list[str]
    result: str
    next: str
    waiting: str
    current: bool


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


def _apply(doc: dict, task: dict, req: StageRequest, marker: str) -> bool:
    """只改内存中的任务。已有关联返回 False，让调用者只补登记，不再改写 TODO。

    阶段交付可以更新本任务的等待和焦点下的下一步。主成果、长期计划和
    后台导出各有自己的结束条件，因此不随一章交稿而改动。
    """
    if marker in task["source_refs"]:
        return False
    if task["state"] in {"done", "cancelled"}:
        raise ValueError(f"任务 {task['id']} 已结束，不能写新阶段")
    from paos_todo import arm_checkpoints
    arm_checkpoints(task, 'stage')
    previous_wait = task["waiting"]
    task.update(waiting=req["waiting"], state="waiting" if req["waiting"] else "doing")
    task["source_refs"] = with_refs(
        task["source_refs"], [marker, *req["intents"], *req["artifacts"]]
    )
    current = doc["current"]
    anchor = "task:" + task["id"]
    focused = [r for r in current["context_refs"] if r.startswith("task:")] == [anchor]
    if req["current"] or focused:
        if req["current"] and not focused:
            from paos_todo import focus_task
            focus_task(doc, task)
        # The explicit stage continuation can replace only its own wait.
        # A background export may still be running, so leave Inflight alone.
        current["next_action"] = req["next"] or req["waiting"]
        if current["waiting"] in ("", previous_wait, task["id"], anchor):
            current["waiting"] = req["waiting"]
        current["result_refs"] = with_refs(current["result_refs"], req["artifacts"])
        current["updated_at"] = datetime.now(timezone.utc).isoformat()
    return True


def deliver(
    data: Path, home: dict[str, Any], *, task_id: str, operation: str,
    artifacts: Sequence[str], intents: Sequence[str], result: str, next_action: str,
    waiting: str, current: bool, source_roots: Sequence[str | Path] = (),
) -> dict[str, Any]:
    """登记一次阶段交付，返回原件版本、检查点和是否重放。不会验收整项。

    先在变更库提交请求和原件快照，再写 TODO 的 stage: 标记，最后登记版本并置 finished。
    中断后用原号和原参数重入。缺标记时核对原件再写，已有标记时只补版本登记。
    已完成时复用回执，并从最新 TODO 读取检查点。同号换内容会被拒绝。
    """
    if not operation or len(operation) > 120 or any(c.isspace() for c in operation):
        raise ValueError("交付 ID 需要稳定且不含空白字符")
    if not artifacts or not intents or not result.strip() or not (bool(next_action) ^ bool(waiting)):
        raise ValueError("请给出成果、意图来源、阶段结果，以及下一步或等待")
    req: StageRequest = dict(
        task=task_id,
        artifacts=list(artifacts),
        intents=list(intents),
        result=result,
        next=next_action,
        waiting=waiting,
        current=current,
    )
    encoded, ident = pack(req), (home["home_id"], operation)
    marker = "stage:" + operation
    root = Path(home["project_root"] or home["home_path"])
    if not db_path(data).exists():
        _, _, doc, task = task_snapshot(home, task_id)
        _apply(doc, task, req, marker)
        render(doc)
        for locator in (*artifacts, *intents):
            scoped_file(root, locator, source_roots=source_roots)

    def receipt(sources: dict[str, dict[str, str]], replay: bool) -> dict[str, Any]:
        from paos_todo import checkpoint_schedule
        return {
            "ok": True,
            "schema": "paoe-stage-delivery/v1",
            "home_id": ident[0],
            "task_id": task_id,
            "operation_id": operation,
            "replayed": replay,
            "result": result,
            "sources": sources,
            "checkpoint_schedule": checkpoint_schedule(task_snapshot(home, task_id)[3], 'stage'),
        }

    with changes_db(data) as db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT * FROM stages WHERE home=? AND operation=?", ident).fetchone()
        if prior and prior["request"] != encoded:
            raise ValueError("同一阶段交付 ID 已用于其他内容")
        if prior:
            sources = json.loads(prior["sources"])
            if prior["finished"]:
                return receipt(sources, True)
        else:
            _, _, doc, task = task_snapshot(home, task_id)
            if not _apply(doc, task, req, marker):
                raise ValueError("已有阶段关联但缺少原交付记录")
            render(doc)  # Validate the whole candidate before reserving this delivery.
            sources = {}
            for kind, locators in (("artifact", artifacts), ("intent", intents)):
                for locator in locators:
                    path = scoped_file(root, locator, source_roots=source_roots)
                    version, body = snapshot_original(path)
                    save_snapshot(db, version, body)
                    sources[str(path)] = {"kind": kind, "version": version}
            db.execute(
                "INSERT INTO stages(home,operation,request,sources) VALUES(?,?,?,?)",
                (*ident, encoded, pack(sources)),
            )
            db.commit()  # Durable recovery point before the independent TODO writer.
            db.execute("BEGIN IMMEDIATE")
        path, before, doc, task = task_snapshot(home, task_id)
        fresh = _apply(doc, task, req, marker)
        if fresh:
            for source, info in sources.items():
                if original_version(Path(source)) != info["version"]:
                    raise ValueError(f"阶段登记后原件已变：{source}")
            write_todo(path, doc, expected_fingerprint=before)
        for source, info in sources.items():
            record_version(db, source, info["version"], info["kind"], "stage")
            if not fresh:
                # Someone may have kept editing while the handoff was interrupted.
                # Keep the submitted bytes above. This later edit is an ordinary save.
                current_version = original_version(Path(source)) if Path(source).is_file() else "removed"
                if current_version != info["version"]:
                    record_version(db, source, current_version, "original", "reconcile")
        db.execute("UPDATE stages SET finished=1 WHERE home=? AND operation=?", ident)
    return receipt(sources, False)
