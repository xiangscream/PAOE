"""方法库的命令入口。先分清查资料、登记位置和维护文件。

search 和 tools 读本机已登记的库。roots set 改这台机器的登记。
init、catalog 和 skill-use 在 --root 指定的位置写文件，不替用户改登记。
具体文件格式和写入规则见 paos_library。
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Literal

from paos_installation import load_installation_descriptor, resolve_library_roots_path
from paos_library import (
    LibraryProblem, _validate_tool_catalog_file, ensure_skill_library, ensure_workflow_library,
    load_library_roots, record_skill_use, refresh_skill_catalog, refresh_workflow_catalog,
    register_library_roots, search_library_resources,
)
from paos_workstation import posix_windows_drive_locator


def _roots_config(installation_path: Path, explicit: str | None = None) -> Path:
    """定位本机登记文件。roots 可指定 --config，其余命令沿用安装配置。"""
    installation = load_installation_descriptor(installation_path)
    return resolve_library_roots_path(installation=installation, explicit=explicit)


def _load_roots(installation_path: Path) -> dict[str, Any]:
    """读取工作流、技能和工具目录的位置，不创建库。登记损坏时向上报告。"""
    return load_library_roots(_roots_config(installation_path))


def _catalog(root: Path, kind: Literal["workflow", "skill"], *, initialize: bool) -> dict[str, Any]:
    """为指定的库更新 CATALOG.md 和机器可读的索引，返回本次扫描结果。

    init 需要告诉用户哪些路径是这次新建的，所以要在刷新前取得创建清单。
    catalog 也会补齐缺失目录，但只返回索引。两者都保留已有的手写首页。
    """
    if kind == "workflow":
        ensure, refresh = ensure_workflow_library, refresh_workflow_catalog
    else:
        ensure, refresh = ensure_skill_library, refresh_skill_catalog

    if initialize:
        created = ensure(root)
        return {"ok": True, "schema": "paos-library-init/v1", **created, "catalog": refresh(root)}
    return {"ok": True, **refresh(root)}


def execute_library(args: argparse.Namespace, installation_path: Path) -> dict[str, Any]:
    """把 library 子命令转成交给方法库的操作，返回原命令的结构化回执。

    search 给出原件位置，tools 只读工具目录，均不会运行查到的工具。
    skill-use 会记录一次使用并重建统计。登记、文件或参数错误由 CLI
    统一输出，不能把读取失败当成没有搜索结果。
    """
    command = args.library_command
    if command == "search":
        roots = _load_roots(installation_path)
        return {"ok": True, **search_library_resources(roots, args.query, kind=args.kind, limit=args.limit)}

    if command == "tools":
        roots = _load_roots(installation_path)
        path = _validate_tool_catalog_file(roots.get("tool_catalog") or "")
        text = Path(posix_windows_drive_locator(path)).read_text(encoding="utf-8")
        return {"ok": True, "path": path, "raw_markdown": text}

    if command == "roots":
        config = _roots_config(installation_path, args.roots_config)
        if args.roots_command == "show":
            return {"ok": True, **load_library_roots(config)}
        registered = register_library_roots(
            config,
            workflow_root=Path(args.workflow_root).expanduser(),
            skill_root=Path(args.skill_root).expanduser(),
            tool_catalog=args.tool_catalog,
        )
        return {"ok": True, **registered}

    root = Path(posix_windows_drive_locator(str(args.root))).expanduser()
    if command in {"init", "catalog"}:
        return _catalog(root, args.kind, initialize=command == "init")

    if command == "skill-use":
        result = record_skill_use(
            root, skill_id=args.skill_id, score=float(args.score),
            project_id=args.project_id or "", agent_id=args.agent_id or "",
            work_id=args.work_id or "", note=args.note or "",
        )
        return {"ok": True, "schema": "paos-skill-use-recorded/v1", **result}

    raise LibraryProblem("unsupported_command", f"Unsupported library command: {command}")
