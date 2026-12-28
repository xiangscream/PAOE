"""安装、项目登记和工位初始化。保留显式写入与健康检查的区别。"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from paos_agent_numbers import NumbersProblem, allocate_number, load_numbers, resolve_numbers_path
from paos_cli_identity import _session_detail
from paos_cli_io import CliError
from paos_guide import GuideProblem, build_guide_diff
from paos_installation import (
    InstallationProblem,
    effective_data_root,
    load_installation_descriptor,
    resolve_library_roots_path,
    write_installation_descriptor,
)
from paos_library import LibraryProblem, load_library_roots
from paos_registry import ProjectRegistry
from paos_workstation import (
    WorkstationProblem,
    ensure_fixed_workstation,
    posix_windows_drive_locator,
    read_fixed_workstation,
    render_fixed_entry,
)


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
        prepare = getattr(args, "prepare_project", False)
        if getattr(args, "project_title", ""):
            project["title"] = args.project_title
        role = getattr(args, "role", None)
        if role is not None and not prepare:
            raise CliError("--role 需与 --prepare-project 一起使用", error_code="role_requires_project")
        if prepare and root.resolve() != Path(posix_windows_drive_locator(project["root_path"])).resolve():
            raise CliError("准备项目时请使用登记的项目目录", error_code="project_root_mismatch")
        detail = _session_detail(project, args.session_id)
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
                system_root=str(installation.get("system_root") or ""),
            )
            # Reject broken/missing templates before even allocating a number.
            render_fixed_entry(project=project, session=session,
                               workstation_path=root / "Workstations" / args.session_id,
                               **entry_args)
            staff = _allocate_staff_number(args, installation_path)
            result = ensure_fixed_workstation(
                root=root, project=project, session=session,
                objective=str(getattr(args, "objective", None) or ""),
                staff_number=staff, prepare_project=prepare, role=" ".join((role or "").split()),
                experience_root=installation.get("experience_root") or "", **entry_args,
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


def execute_install(args: argparse.Namespace, installation_path: Path) -> dict[str, Any]:
    try:
        if args.install_command not in {"show", "configure"}:
            from paos_setup import execute_setup
            return execute_setup(args, installation_path)
        if args.install_command == "configure":
            return {
                "ok": True,
                **write_installation_descriptor(
                    installation_path,
                    source_root=args.source_root,
                    system_root=args.system_root,
                    experience_root=args.experience_root,
                    library_roots_config=args.library_roots_config,
                    rooter_home=args.rooter_home,
                    data_root=args.data_root,
                ),
            }
        descriptor = load_installation_descriptor(installation_path)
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


def execute_health(installation_path: Path) -> dict[str, Any]:
    descriptor = load_installation_descriptor(installation_path)
    data = effective_data_root(descriptor)
    if not data.is_dir():
        raise CliError("安装 data_root 不存在。", error_code="installation_data_root_unavailable")
    return {"ok": True, "backend": "local_files", "installation": str(installation_path),
            "data_root": str(data), "http_service_required": False, "runtime_verified": False}


def execute_project(args: argparse.Namespace, registry: ProjectRegistry, installation_path: Path) -> dict[str, Any]:
    if args.project_command in {"register", "home-add"}:
        homes = ([args.home_id] if args.project_command == "home-add"
                 else [args.coordinator, *(args.home or ())])
        _validate_new_staff_homes(registry, args.project_id, homes, installation_path)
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
