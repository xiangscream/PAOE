"""Create and inspect stable file-backed Project Workstations.

An Obsidian Project vault owns its business files and each Home owns its ENTRY
and TODO. This module validates paths, generates missing scaffolding and reads
existing files; it never overwrites an existing handwritten ENTRY/TODO.
No HTTP Project Store or cycle-bound Work/session record is involved.

Learning note: ``ensure_project_vault`` checks every reserved name for
conflicts before creating any missing directory (validate before mutation).
"""

from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from paos_guide_paths import guide_path
from paos_todo import TodoProblem, parse_todo, render_todo


class WorkstationProblem(Exception):
    """A workstation failure with a stable error code for the CLI layer."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def resolve_path(root: Path, raw: str) -> Path:
    path = Path(raw).expanduser()
    if path.is_absolute():
        return path
    return root / path


# 显式 Windows 盘符绝对路径映射：仅在 POSIX/WSL 侧把 `C:\...`/`C://...`
# 转成 `/mnt/<drive>/...`，映射后仍按真实存在性检查。不做模糊搜索、
# 按文件名猜测或静默忽略。
_WINDOWS_DRIVE_RE = re.compile(r"^([A-Za-z]):[/\\](.*)$", re.DOTALL)
# wsl.localhost UNC：\\wsl.localhost\<distro>\... —— 仅当与本机 WSL_DISTRO_NAME
# 相同时明确映射到其后的 WSL 路径；不同 distro/其他 UNC 原样返回（真实失败）。
_WSL_UNC_RE = re.compile(
    r"^(?:\\\\wsl\.localhost\\|//wsl\.localhost/)([^\\/]+)[/\\](.*)$", re.IGNORECASE
)
# locator 判定：Windows 盘符绝对路径 / UNC / http(s) URL / POSIX 绝对路径。
_LOCATOR_LIKE_RE = re.compile(
    r"^(?:[A-Za-z]:[/\\]|\\\\|//|https?://|/[^/])", re.IGNORECASE
)


def locator_like(candidate: str) -> bool:
    """只认明确形态：Windows 盘符绝对路径 / UNC / http(s) URL。"""
    return bool(_LOCATOR_LIKE_RE.match(candidate.strip()))


def posix_windows_drive_locator(locator: str) -> str:
    """POSIX/WSL 下的显式路径映射：Windows 盘符 → /mnt/<drive>；
    wsl.localhost UNC 同 distro → 其后 WSL 路径；Windows 原生 UNC 原样；
    不同 distro/其他 UNC 原样返回（真实失败，不猜）。"""
    if os.name == "nt":
        return locator
    text = locator.strip()
    unc = _WSL_UNC_RE.match(text)
    if unc:
        distro = unc.group(1)
        if os.environ.get("WSL_DISTRO_NAME") == distro:
            rest = unc.group(2).replace("\\", "/")
            return "/" + rest
        return locator
    match = _WINDOWS_DRIVE_RE.match(text)
    if not match:
        return locator
    drive = match.group(1).lower()
    rest = match.group(2).replace("\\", "/")
    rest = re.sub(r"/{2,}", "/", rest).lstrip("/")
    return f"/mnt/{drive}/{rest}"


# V1.1 fixed Agent Workstation foundation.
#
# Home is stable across work and Runtime changes, and lives in the OB project
# vault as the Agent's directly readable Markdown source.
V11_PROJECT_VAULT_DIRS = (
    "Inbox",
    "Materials",
    "Works",
    "Decisions",
    "Workstations",
    "Archive",
)

LIBRARY_NAV_PLACEHOLDER = (
    "<创建者从本机已登记的Library roots填写 Libraries、Workflow Catalog、"
    "Skill Catalog、Tool Catalog 四个直接链接；库根变更时同步本机导航。>"
)


def _direct_path_link(label: str, path: Path) -> str:
    destination = str(path.resolve()).replace("\\", "/")
    return f"[{label}](<{destination}>)"


def sync_project_agents_navigation(
    root: Path,
    *,
    workflow_root: str = "",
    skill_root: str = "",
    tool_catalog: str = "",
) -> dict[str, Any]:
    """Fill project-local library navigation and report the real outcome.

    Only the mother placeholder is replaced. Existing human navigation is
    preserved. A non-sibling Workflow/Skill layout is reported as partial with
    the links that can be proved; no physical Libraries root is guessed.
    """
    agents = Path(root) / "AGENTS.md"
    result: dict[str, Any] = {"path": str(agents)}
    if not agents.is_file():
        return {**result, "status": "not_applicable", "reason": "agents_missing"}
    try:
        original = agents.read_bytes()
        text = original.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        return {**result, "status": "unreadable", "reason": type(exc).__name__}
    if LIBRARY_NAV_PLACEHOLDER not in text:
        return {**result, "status": "preserved", "reason": "human_navigation_present"}

    def registered_path(locator: str) -> Path | None:
        locator = posix_windows_drive_locator(str(locator).strip())
        if not locator:
            return None
        path = Path(locator).expanduser()
        return path if path.is_absolute() else None

    workflow = registered_path(workflow_root)
    skill = registered_path(skill_root)
    tool = registered_path(tool_catalog)
    roots_exist = (workflow is not None and skill is not None
                   and workflow.is_dir() and skill.is_dir())
    libraries = workflow.parent if roots_exist and workflow.parent == skill.parent else None
    links: list[str] = []
    missing: list[str] = []
    if libraries is not None and libraries.is_dir():
        links.append(_direct_path_link("Libraries", libraries))
    elif not roots_exist:
        missing.append("Libraries 总入口（Workflow/Skill 根未完整登记为可读绝对目录）")
    elif libraries is None:
        missing.append("Libraries 总入口（Workflow/Skill 根不共用父目录，需补唯一 Libraries 根）")
    else:
        missing.append("Libraries 总入口（父目录不存在）")

    for label, path in (
        ("Workflow Catalog", workflow / "CATALOG.md" if workflow is not None else None),
        ("Skill Catalog", skill / "CATALOG.md" if skill is not None else None),
        ("Tool Catalog", tool),
    ):
        if path is not None and path.is_file():
            links.append(_direct_path_link(label, path))
        else:
            missing.append(f"{label}（未登记、非绝对路径或不可读）")

    if not links:
        return {**result, "status": "unavailable", "missing": missing,
                "reason": "no_registered_library_entry"}

    navigation = " · ".join(links)
    if missing:
        navigation += "\n\n" + "；".join(missing) + "。"
    updated = text.replace(LIBRARY_NAV_PLACEHOLDER, navigation, 1).encode("utf-8")
    if updated == original:
        return {**result, "status": "preserved", "reason": "content_unchanged",
                "links": links, "missing": missing}
    staging = agents.with_name(f".{agents.name}.staging-{uuid.uuid4().hex}")
    try:
        staging.write_bytes(updated)
        if agents.read_bytes() != original:
            return {**result, "status": "concurrent_change",
                    "reason": "agents_changed_before_publish", "links": links,
                    "missing": missing}
        os.replace(staging, agents)
    except OSError as exc:
        return {**result, "status": "write_failed", "reason": type(exc).__name__,
                "links": links, "missing": missing}
    finally:
        staging.unlink(missing_ok=True)
    return {**result, "status": "updated" if not missing else "partial",
            "links": links, "missing": missing}


def _single_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def ensure_project_vault(root: Path) -> dict[str, Any]:
    """Ensure the minimal visible Project Vault layout without moving content.

    This is deliberately non-destructive. Existing directories are reused,
    existing files are never rewritten, and a conflicting file at one of the
    reserved directory paths fails before any new directory is created.
    """
    if not root.exists():
        raise WorkstationProblem(
            "project_vault_root_missing",
            f"Project Vault 根目录不存在：{root}",
            {"root_path": str(root)},
        )
    if not root.is_dir():
        raise WorkstationProblem(
            "project_vault_root_invalid",
            f"Project Vault 根路径不是目录：{root}",
            {"root_path": str(root)},
        )
    if not os.access(root, os.R_OK) or not os.access(root, os.W_OK):
        raise WorkstationProblem(
            "project_vault_root_unavailable",
            f"Project Vault 根目录不可读写：{root}",
            {"root_path": str(root)},
        )

    conflicts = [
        str(root / name)
        for name in V11_PROJECT_VAULT_DIRS
        if (root / name).exists() and not (root / name).is_dir()
    ]
    if conflicts:
        raise WorkstationProblem(
            "project_vault_layout_conflict",
            "Project Vault 标准目录与现有文件冲突，未执行初始化。",
            {"conflicts": conflicts, "root_path": str(root)},
        )

    created: list[str] = []
    for name in V11_PROJECT_VAULT_DIRS:
        path = root / name
        if not path.exists():
            path.mkdir()
            created.append(str(path))
    return {
        "root_path": str(root),
        "created_paths": created,
        "layout": {name: str(root / name) for name in V11_PROJECT_VAULT_DIRS},
    }


def _readable_locator(path: str) -> tuple[bool, str]:
    """读取一个 canonical locator（Windows 盘符/UNC 或 POSIX 均可）。
    用 existing project helper `posix_windows_drive_locator` 做 host 侧
    实际磁盘路径：Windows locator 在 WSL 也能正确读（必须，否则显示时
    canonical 是 `C:/…` 但实际读的是相对文件路径，误报不可读）。返回
    (ok, problem) —— ok=False 时 problem 是如实的读取标签。"""
    from paos_workstation import posix_windows_drive_locator

    disk_path = Path(posix_windows_drive_locator(path.strip()))
    try:
        disk_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False, "（已登记但当前文件不可读）"
    return True, ""


def _library_locator_label(value: str, fallback: str) -> str:
    """登记了路径但文件当前不可读 / 未登记 分级标注（不猜）。走
    `_readable_locator` 保证 Windows canonical locator 的读取形态。"""
    text = _single_line(value)
    if not text:
        return fallback
    ok, problem = _readable_locator(text)
    if not ok:
        return f"{text}{problem}"
    return text


def render_fixed_entry(
    *,
    project: dict[str, Any],
    session: dict[str, Any],
    workstation_path: Path,
    workflow_library: str = "",
    guide_root: str = "",
    entry_template: str = "",
    skill_library: str = "",
    guide_ref: str = "",
    ops_ref: str = "",
    workflow_index_ref: str = "",
    skill_index_ref: str = "",
    tool_index_ref: str = "",
    staff_number: str = "",
    installation_file: str = "",
    library_roots_config: str = "",
    source_root: str = "",
) -> str:
    """Render identity and real locators; the Project AGENTS owns common behavior."""
    import shlex
    import sys

    project_id = _single_line(project.get("id"))
    agent_id = _single_line(session.get("id"))
    project_root = workstation_path.parent.parent
    workflow_root = str(workflow_library).strip()
    skill_root = str(skill_library).strip()

    def absolute_locator(raw: str) -> str:
        """Freeze a caller-relative locator in the initialization directory."""
        value = str(raw).strip()
        return str(Path(posix_windows_drive_locator(value)).expanduser().resolve()) if value else ""

    installed_path = absolute_locator(installation_file)
    library_config_path = absolute_locator(library_roots_config)
    # The System Guide is not the professional Workflow Library. The install
    # may explicitly provide it, or use the standard System/Core/code layout.
    guide_frozen = absolute_locator(guide_root)
    if not guide_frozen and source_root:
        source_path = Path(posix_windows_drive_locator(source_root)).expanduser()
        system_root = source_path.parent.parent.parent
        if (system_root / "Project-Template" / "AGENTS.md").is_file() and (system_root / "Guide").is_dir():
            guide_frozen = str(system_root / "Guide")

    def under(root: str, *parts: str) -> str:
        return str(Path(root).joinpath(*parts)) if root else ""

    def link(label: str, value: str, fragment: str = "") -> str:
        locator = str(value).strip()
        if not locator:
            return "（未登记）"
        readable, problem = _readable_locator(locator)
        # Angle destinations preserve spaces; keep the actual locator
        # visible rather than replacing it with another path index.
        destination = locator.replace("\\", "/") + fragment
        return f"[{label}](<{destination}>)" + ("" if readable else problem)

    guide = guide_ref or (str(guide_path(Path(guide_frozen), "guide-work-method.md")) if guide_frozen else "")
    ops = ops_ref or (str(guide_path(Path(guide_frozen), "ops-entry.md")) if guide_frozen else "")
    guide_index = under(guide_frozen, "README.md")
    workflow_index = workflow_index_ref or under(workflow_root, "CATALOG.md")
    skill_index = skill_index_ref or under(skill_root, "CATALOG.md")
    cli_block = "（未登记）"
    if installed_path and source_root:
        cli = Path(posix_windows_drive_locator(str(source_root))) / "scripts" / "paos.py"
        argv = [sys.executable, "-X", "utf8", str(cli), "--installation-file", installed_path]
        if library_config_path:
            argv.extend(["--library-roots-config", library_config_path])
        if os.name == "nt":
            command = "& " + " ".join("'" + value.replace("'", "''") + "'" for value in argv)
            language = "powershell"
        else:
            command, language = shlex.join(argv), "sh"
        cli_block = f"```{language}\n{command}\n```"
        if not cli.is_file():
            cli_block = "（已登记但当前 CLI 文件不可读）\n\n" + cli_block

    if entry_template:
        template = Path(posix_windows_drive_locator(entry_template)).expanduser().resolve()
    elif source_root:
        source = Path(posix_windows_drive_locator(source_root)).expanduser().resolve()
        if (source.name.casefold(), source.parent.name.casefold(), source.parent.parent.name.casefold()) != ("personal-agent-os", "code", "core"):
            raise WorkstationProblem("workstation_entry_template_missing", "非标准 System 源码布局；请显式提供 --entry-template。")
        template = source.parent.parent.parent / "Project-Template/Workstations/_workstation/ENTRY.md"
    else:
        raise WorkstationProblem("workstation_entry_template_missing", "未定位 ENTRY 母本；请显式提供 --entry-template。")
    staff_value = _single_line(staff_number)
    staff_anchor = (staff_value if staff_value and staff_value != "（未登记）" else agent_id).lower()
    values = {
        "home_id": agent_id, "project_id": project_id,
        "staff_number": staff_value or "（未登记）",
        "staff_anchor": staff_anchor,
        "project_root": str(project_root), "home_path": str(workstation_path),
        "installation_file": installed_path or "（未登记）",
        "library_roots_config": library_config_path or "（未登记）",
        "cli_block": cli_block,
        "project_index_link": link("INDEX", str(project_root / "INDEX.md")),
        "project_agents_link": link("AGENTS", str(project_root / "AGENTS.md")),
        "project_team_link": link("TEAM", str(project_root / "TEAM.md")),
        "project_history_link": link("HISTORY", str(project_root / "HISTORY.md")),
        "team_member_link": link("TEAM 本人条目", str(project_root / "TEAM.md"),
                                 "#" + staff_anchor),
        "guide_index_link": link("Guide", guide_index),
        "guide_link": link("GUIDE", guide), "ops_link": link("OPS", ops),
        "workflow_index_link": link("Workflow Catalog", workflow_index),
        "skill_index_link": link("Skill Catalog", skill_index),
        "tool_index_link": link("Tool Catalog", tool_index_ref),
    }
    return render_entry_template(template, values)


ENTRY_TOKEN = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")
ENTRY_REQUIRED = {"home_id", "project_id", "home_path", "installation_file",
                  "cli_block"}
ENTRY_NAVIGATION = {"project_agents_link": "../../AGENTS.md",
                    "project_index_link": "../../INDEX.md"}


def render_entry_template(template: Path, values: dict[str, str]) -> str:
    """Expand data slots only. All operating prose belongs to the external mother.

    No expression execution, include directive or fallback copy of its prose.
    Validate the complete template before any Project/Home directory is written.
    """
    try:
        if template.is_symlink() or not template.is_file():
            raise OSError("not a readable ordinary file")
        text = template.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise WorkstationProblem("workstation_entry_template_missing",
            f"ENTRY 母本不可读：{template}；请核 System/Project-Template 或 --entry-template。") from exc
    if text.startswith("---\n"):
        boundary = text.find("\n---\n", 4)
        if boundary < 0:
            raise WorkstationProblem("workstation_entry_template_invalid", f"母本 frontmatter 未闭合：{template}")
        text = text[boundary + 5:].lstrip("\n")
    names = set(ENTRY_TOKEN.findall(text))
    unknown, missing = names - values.keys(), ENTRY_REQUIRED - names
    # Ordinary relative Markdown links need no generated slot.
    for name, target in ENTRY_NAVIGATION.items():
        if name not in names and not re.search(r"\]\(\s*<?" + re.escape(target) + r">?\s*\)", text):
            missing.add(name)
    # Malformed slots must not silently become an instruction in a live ENTRY.
    remainder = ENTRY_TOKEN.sub("", text)
    if unknown or missing or "{{" in remainder or "}}" in remainder:
        raise WorkstationProblem("workstation_entry_template_invalid",
            f"ENTRY 母本字段不匹配：{template}",
            {"unknown": sorted(unknown), "missing": sorted(missing)})
    return ENTRY_TOKEN.sub(lambda m: values[m.group(1)], text).rstrip() + "\n"



def render_initial_todo(
    *,
    project: dict[str, Any],
    session: dict[str, Any],
    work: dict[str, Any] | None,
    objective: str = "",
) -> str:
    """Render the one normal new-Home TODO contract: paos-todo/v4."""
    project_id = _single_line(project.get("id"))
    agent_id = _single_line(session.get("id"))
    if not project_id or not agent_id:
        raise WorkstationProblem(
            "workstation_todo_identity_missing",
            "无法生成 TODO v4：Project/Agent identity 不完整。",
            {"project_id": project_id, "agent_id": agent_id},
        )

    work = work if isinstance(work, dict) else {}
    work_id = _single_line(work.get("id"))
    work_title = _single_line(work.get("title"))
    mission = session.get("mission") if isinstance(session.get("mission"), dict) else {}
    goal = (
        _single_line(objective)
        or _single_line(mission.get("objective"))
        or _single_line(work.get("objective"))
        or work_title
        or "核对当前责任与输入，维护 Current 后继续。"
    )
    next_action = f"读取 ENTRY 的恢复入口，确认原输入后推进：{goal}"
    stage = _single_line(session.get("status")) or "not_started"
    input_version = (
        f"project-revision:{project.get('revision')}"
        if project.get("revision") is not None
        else ""
    )

    try:
        return render_todo(
            home_kind="project_agent",
            home_id=agent_id,
            project_id=project_id,
            objective=goal,
            pinned="- 最新项目口径以项目 INDEX 指向的原件为准；要求与输入引用放这里。",
            next_action=next_action,
            waiting="",
            inflight="",
            context_refs=(),
            result_refs=(),
            updated_at="",
            tasks=[
                {
                    "id": "T-001",
                    "title": goal,
                    "state": "todo",
                    "waiting": "",
                    "result": "",
                    "artifact_ref": "",
                    "notify_after": [],
                }
            ],
        )
    except Exception as exc:
        code = str(getattr(exc, "code", "todo_render_failed"))
        details = dict(getattr(exc, "details", {}) or {})
        raise WorkstationProblem(code, str(exc), details) from exc


def _publish_text_if_absent(path: Path, text: str) -> bool:
    """Atomically create one UTF-8 text file without overwriting an editor."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.parent / f".{path.name}.staging-{uuid.uuid4().hex}"
    try:
        staged.write_text(text, encoding="utf-8")
        try:
            os.link(staged, path)
            return True
        except FileExistsError:
            return False
        except OSError as exc:
            raise WorkstationProblem(
                "workstation_home_atomic_publish_failed",
                f"无法安全创建工位文件：{path}",
                {"path": str(path), "os_error": str(exc)},
            ) from exc
    finally:
        staged.unlink(missing_ok=True)


def _validate_existing_workstation_home(workstation: Path) -> None:
    conflicts: list[str] = []
    for name in ("ENTRY.md", "TODO.md"):
        path = workstation / name
        if path.exists() and not path.is_file():
            conflicts.append(str(path))
    mailbox = workstation / "mailbox"
    if mailbox.exists() and not mailbox.is_dir():
        conflicts.append(str(mailbox))
    notices = workstation / "notices"
    if notices.exists() and not notices.is_dir():
        conflicts.append(str(notices))
    if conflicts:
        raise WorkstationProblem(
            "workstation_home_layout_conflict",
            "固定工位中的保留路径与现有对象冲突。",
            {"workstation_path": str(workstation), "conflicts": conflicts},
        )


def _legacy_agent_entry_path(root: Path, agent_id: str) -> Path:
    return root / ".paos" / "agents" / agent_id / "ENTRY.md"


def _legacy_agent_entry_kind(path: Path, agent_id: str) -> str:
    """Classify the pre-V1.1 generated stable locator conservatively."""
    if not path.exists():
        return "absent"
    if not path.is_file():
        return "conflict"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return "conflict"
    markers = (
        f"# Agent Workstation — {agent_id}",
        "这是生成的稳定入口，只做导航",
        "Latest materialized Work locator:",
        "Latest materialized Cycle locator:",
        "Latest materialized Cycle ENTRY:",
    )
    return "generated" if all(marker in text for marker in markers) else "conflict"


def _preflight_legacy_agent_entry(root: Path, agent_id: str) -> Path | None:
    """Allow automatic retirement only for the exact generated legacy locator."""
    path = _legacy_agent_entry_path(root, agent_id)
    kind = _legacy_agent_entry_kind(path, agent_id)
    if kind == "absent":
        return None
    if kind == "generated":
        return path
    raise WorkstationProblem(
        "legacy_agent_entry_conflict",
        "发现无法安全自动退役的旧 Agent ENTRY；未建立 V1.1 固定工位。",
        {
            "legacy_entry_path": str(path),
            "recovery": "先确认该文件是否有人为内容；保留需要的信息后移出 .paos/agents，再重试 workstation init。",
        },
    )


def _retire_generated_legacy_agent_entry(path: Path | None) -> str:
    """Retire one known generated legacy locator after the fixed home exists."""
    if path is None:
        return ""
    try:
        path.unlink()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise WorkstationProblem(
            "legacy_agent_entry_retire_failed_after_publish",
            "V1.1 固定工位已发布，但旧 Agent ENTRY 退役失败。",
            {
                "legacy_entry_path": str(path),
                "recovery": "保留新的 Workstations/<agent> 工位；只处理旧 .paos/agents/<agent>/ENTRY.md，不要重建工位。",
                "os_error": str(exc),
            },
        ) from exc

    # Clean only empty generated locator directories; never remove other content.
    for directory in (path.parent, path.parent.parent):
        try:
            directory.rmdir()
        except OSError:
            break
    return str(path)




CONTACT_PACKAGE_SCHEMA = "paos-contact-package/v1"

CONTACT_PY_TEMPLATE_V1 = r'''#!/usr/bin/env python3
"""Thin per-Home PAOS contact entry; all business logic stays in installed Source."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOME_KIND = __HOME_KIND__
HOME_ID = __HOME_ID__
PROJECT_ID = __PROJECT_ID__


def _installation_file() -> Path:
    raw = os.environ.get("PAOS_INSTALLATION_FILE") or __INSTALL_FILE__ or str(
        Path.home() / ".paos" / "installation.json"
    )
    text = str(raw).strip()
    if os.name != "nt":
        match = re.match(r"^([A-Za-z]):[/\\](.*)$", text, re.DOTALL)
        if match:
            rest = re.sub(r"/{2,}", "/", match.group(2).replace("\\", "/")).lstrip("/")
            text = f"/mnt/{match.group(1).lower()}/{rest}"
    return Path(text).expanduser()


INSTALLATION_FILE = _installation_file()
DEFAULT_WAKE_MESSAGE = "检查 Workstation mailbox 或 CAT，并从当前工位继续。"


class ContactEntryError(Exception):
    pass


def _locator_for_platform(locator: str) -> str:
    if os.name == "nt":
        return locator
    text = str(locator or "").strip()
    match = re.match(r"^([A-Za-z]):[/\\](.*)$", text, re.DOTALL)
    if not match:
        return text
    rest = re.sub(r"/{2,}", "/", match.group(2).replace("\\", "/")).lstrip("/")
    return f"/mnt/{match.group(1).lower()}/{rest}"


def _source_scripts() -> Path:
    try:
        descriptor = json.loads(INSTALLATION_FILE.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ContactEntryError(f"installation_descriptor_unavailable: {type(exc).__name__}") from exc
    source_root = str(descriptor.get("source_root") or "").strip()
    if not source_root:
        raise ContactEntryError("installation_source_root_missing")
    scripts = Path(_locator_for_platform(source_root)).expanduser() / "scripts"
    if not scripts.is_dir():
        raise ContactEntryError(f"installed_source_unreachable: {scripts}")
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    return scripts


def _resolve_home():
    _source_scripts()
    from paos_attention_service import resolve_home_by_registry
    try:
        ref = resolve_home_by_registry(HOME_ID, installation_file=str(INSTALLATION_FILE))
    except Exception as exc:
        raise ContactEntryError(f"home_unresolved: {type(exc).__name__}: {exc}") from exc
    local = Path(__file__).resolve().parent
    resolved = Path(str(ref["home_path"])).resolve()
    if os.path.normcase(str(local)) != os.path.normcase(str(resolved)):
        raise ContactEntryError("contact_home_locator_mismatch")
    if str(ref.get("home_kind") or "") != HOME_KIND:
        raise ContactEntryError("contact_home_kind_mismatch")
    return ref


def _load_read_services():
    _source_scripts()
    from paos_attention_service import read_home_state
    from paos_contact import runtime_contact
    return read_home_state, runtime_contact


def _contact_store_root(ref: dict) -> Path:
    """Existing install/Contact locator: Project native-target store lives at the
    Project root's private-data, not inside the Home directory; the Rooter Home's
    own Contact store root is the registered Rooter Home."""
    if HOME_KIND == "project_agent":
        root_text = str(ref.get("project_root") or "").strip()
        if not root_text:
            raise ContactEntryError("contact_project_root_missing")
        return Path(_locator_for_platform(root_text)).expanduser()
    return Path(str(ref["home_path"]))


def cmd_status():
    ref = _resolve_home()
    read_home_state, runtime_contact = _load_read_services()
    read_state = read_home_state(ref)
    runtime = runtime_contact(_contact_store_root(ref), HOME_ID, installation_path=INSTALLATION_FILE)
    print(json.dumps({
        "schema": "paos-contact/v1",
        "action": "status",
        "home": ref,
        "read_model": read_state.get("read_model") or {},
        "runtime_contact": runtime,
        "capabilities": {
            "status": "supported_read_only",
            "wake": "supported_if_native_target_and_STOP_allow",
            "notify": "internal_project_agent_or_authorized_external_caller",
            "prepare": "manual_native_owner_only",
            "send": "authorized_external_caller_only",
        },
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_wake(message: str):
    ref = _resolve_home()
    _source_scripts()
    from paos_wakeup import trigger_wake
    try:
        result = trigger_wake(
            root=_contact_store_root(ref),
            agent_id=HOME_ID,
            wake_prompt=message or DEFAULT_WAKE_MESSAGE,
            source_kind="manual",
        )
    except Exception as exc:
        print(json.dumps({
            "schema": "paos-contact/v1",
            "action": "wake",
            "home": ref,
            "state": "error_or_uncertain",
            "error": type(exc).__name__,
            "detail": str(exc),
        }, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps({
        "schema": "paos-contact/v1",
        "action": "wake",
        "home": ref,
        "result": result,
        "durable_input_created": False,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_notify(message_id: str, caller: str = "", token_stdin: bool = False, remind: bool = False):
    ref = _resolve_home()
    if not caller:
        return _cmd_notify_internal(ref, message_id)
    scripts = _source_scripts()
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from paos_external_contact import ExternalContactProblem, notify_external

    try:
        result = notify_external(
            installation_file=INSTALLATION_FILE, caller_id=caller,
            token=_external_token(token_stdin), home_ref=ref,
            external_id=message_id, remind=bool(remind),
        )
    except ExternalContactProblem as error:
        print(json.dumps({
            "schema": "paos-contact/v1", "action": "notify", "home": ref,
            "state": "rejected", "error_code": error.code, "error": str(error),
        }, ensure_ascii=False, indent=2))
        return 2
    if remind:
        result["remind"] = _external_remind(
            ref, str(result.get("message_id") or ""),
            f"外部通知 {message_id}: 请处理该既有输入",
        )
    print(json.dumps({"schema": "paos-contact/v1", "action": "notify", "home": ref, "result": result}, ensure_ascii=False, indent=2))
    return 0


def _cmd_notify_internal(ref, message_id: str):
    if HOME_KIND != "project_agent" or not PROJECT_ID:
        print(json.dumps({
            "schema": "paos-contact/v1", "action": "notify", "home": ref,
            "state": "unsupported", "reason": "rooter_notify_not_in_project_mail_contract",
        }, ensure_ascii=False, indent=2))
        return 2
    scripts = _source_scripts()
    command = [
        sys.executable, "-X", "utf8", "-B", str(scripts / "paos.py"),
        "--json", "attention", "notify", PROJECT_ID, message_id,
        "--agent", HOME_ID,
    ]
    completed = subprocess.run(command, check=False)
    return int(completed.returncode)


def cmd_prepare():
    ref = _resolve_home()
    _, runtime_contact = _load_read_services()
    runtime = runtime_contact(_contact_store_root(ref), HOME_ID, installation_path=INSTALLATION_FILE)
    receiver = runtime.get("receiver") if isinstance(runtime, dict) else None
    state = "already_prepared" if isinstance(receiver, dict) and receiver.get("prepared") is True else "manual_native_owner_required"
    print(json.dumps({
        "schema": "paos-contact/v1",
        "action": "prepare",
        "home": ref,
        "state": state,
        "performed": False,
        "reason": "contact entry never synthesizes SessionStart or copies native credentials",
        "runtime_contact": runtime,
    }, ensure_ascii=False, indent=2))
    return 0


def _external_token(token_stdin: bool) -> str:
    if token_stdin:
        return sys.stdin.read().strip()
    return os.environ.get("PAOS_EXTERNAL_TOKEN", "")


def _external_remind(ref, message_id: str, prompt: str):
    scripts = _source_scripts()
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from paos_external_contact import ensure_activation
    from paos_wakeup import trigger_wake

    created, _notice_id = ensure_activation(ref, message_id, "remind")
    if not created:
        return {"state": "already_attempted"}
    try:
        return trigger_wake(
            root=_contact_store_root(ref), agent_id=HOME_ID,
            wake_prompt=prompt, source_kind="mail",
        )
    except Exception as exc:
        return {"state": "error_or_uncertain", "error": type(exc).__name__}


def cmd_send(message_id: str, body_file: str, remind: bool, caller: str = "", token_stdin: bool = False):
    ref = _resolve_home()
    if not caller:
        print(json.dumps({
            "schema": "paos-contact/v1", "action": "send", "home": ref,
            "state": "unsupported",
            "reason": "external caller identity is required; internal callers continue to use agent send",
        }, ensure_ascii=False, indent=2))
        return 2
    scripts = _source_scripts()
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from paos_external_contact import ExternalContactProblem, send_external

    try:
        result = send_external(
            installation_file=INSTALLATION_FILE, caller_id=caller,
            token=_external_token(token_stdin), home_ref=ref,
            external_id=message_id, subject="External message", body_file=body_file,
            remind=bool(remind),
        )
    except ExternalContactProblem as error:
        print(json.dumps({
            "schema": "paos-contact/v1", "action": "send", "home": ref,
            "state": "rejected", "error_code": error.code, "error": str(error),
        }, ensure_ascii=False, indent=2))
        return 2
    if remind:
        result["remind"] = _external_remind(
            ref, str(result.get("message_id") or ""),
            f"外部消息 {message_id}: 请读取准确 Home 的该 Mail/Notice",
        )
    print(json.dumps({"schema": "paos-contact/v1", "action": "send", "home": ref, "result": result}, ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="PAOS per-Home thin contact entry")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Read the exact Home and Runtime without writing")
    wake = sub.add_parser("wake", help="Explicit one-shot native wake; does not create durable Mail/Notice")
    wake.add_argument("--message", default=DEFAULT_WAKE_MESSAGE)
    notify = sub.add_parser("notify", help="Request activation for an existing durable Mail source")
    notify.add_argument("--caller", default="")
    notify.add_argument("--message-id", required=True)
    notify.add_argument("--token-stdin", action="store_true")
    notify.add_argument("--remind", action="store_true")
    sub.add_parser("prepare", help="Report whether native preparation is already present; never synthesizes a SessionStart event")
    send = sub.add_parser("send", help="Authorized external durable send through this exact Home")
    send.add_argument("--caller", default="")
    send.add_argument("--message-id", required=True)
    send.add_argument("--body-file", required=True)
    send.add_argument("--remind", action="store_true")
    send.add_argument("--token-stdin", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            return cmd_status()
        if args.command == "wake":
            return cmd_wake(args.message)
        if args.command == "notify":
            return cmd_notify(args.message_id, getattr(args, "caller", ""), bool(getattr(args, "token_stdin", False)), bool(getattr(args, "remind", False)))
        if args.command == "prepare":
            return cmd_prepare()
        return cmd_send(args.message_id, args.body_file, args.remind, getattr(args, "caller", ""), bool(getattr(args, "token_stdin", False)))
    except ContactEntryError as exc:
        print(json.dumps({
            "schema": "paos-contact/v1",
            "state": "unavailable",
            "error": str(exc),
        }, ensure_ascii=False, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _contact_template_v2(text: str) -> str:
    start = text.index("def cmd_status():")
    end = text.index("\n\ndef cmd_wake", start)
    status = """def cmd_status(full=False):
    ref = _resolve_home()
    read_home_state, runtime_contact = _load_read_services()
    runtime = runtime_contact(_contact_store_root(ref), HOME_ID, installation_path=INSTALLATION_FILE)
    payload = {
        "schema": "paos-contact/v1",
        "action": "status",
        "mode": "full" if full else "compact",
        "home": ref,
        "runtime_contact": runtime,
        "capabilities": {
            "status": "supported_read_only",
            "full_status": "supported_read_only",
            "wake": "supported_if_native_target_and_STOP_allow",
            "notify": "internal_project_agent_or_authorized_external_caller",
            "prepare": "manual_native_owner_only",
            "send": "authorized_external_caller_only",
        },
    }
    if full:
        payload["read_model"] = read_home_state(ref).get("read_model") or {}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0
"""
    text = text[:start] + status + text[end:]
    text = text.replace(
        '    sub.add_parser("status", help="Read the exact Home and Runtime without writing")',
        '    status = sub.add_parser("status", help="Read compact contact status; --full also reads Home/TODO/Notice history")\n'
        '    status.add_argument("--full", action="store_true", help="Read the complete Home read model (TODO/Tasks/Notice history)")',
        1,
    )
    text = text.replace(
        '        if args.command == "status":\n            return cmd_status()',
        '        if args.command == "status":\n            return cmd_status(bool(getattr(args, "full", False)))',
        1,
    )
    return text




def _with_utf8_stdout(template: str) -> str:
    bootstrap = (
        "def _configure_utf8_stdout():\n"
        "    for stream in (sys.stdout, sys.stderr):\n"
        "        reconfigure = getattr(stream, \"reconfigure\", None)\n"
        "        if reconfigure is not None:\n"
        "            reconfigure(encoding=\"utf-8\")\n"
        "\n\n"
    )
    return template.replace(
        "def main(argv=None):\n    import argparse",
        bootstrap + "def main(argv=None):\n    _configure_utf8_stdout()\n    import argparse",
        1,
    )





def _legacy_contact_markdown(text: str) -> str:
    return text.replace(
        "- python contact.py status — compact identity/config/STOP/receiver/contact status without reading TODO or Notice history. Read-only; bad TODO does not block it.\n"
        "- python contact.py status --full — also read the complete Home read model (Current, Tasks, Notice/recovery history, source fingerprints). Read-only; it does not mark Notice read.\n",
        "- python contact.py status — read the exact Home, current fields, source fingerprints, observed time, recovery counts, and Runtime contact. Read-only; it does not mark Notice read.\n",
    )


def _legacy_status_markdown(text: str) -> str:
    return text.replace(
        "4. Run python contact.py status for compact contact status; add --full for the live Home read model.\n",
        "4. Run python contact.py status for the live read model.\n",
    )


def render_contact_markdown_v1(*, home_kind: str, home_id: str, project_id: str) -> str:
    return _legacy_contact_markdown(
        render_contact_markdown(home_kind=home_kind, home_id=home_id, project_id=project_id)
    )


def render_status_markdown_v1(*, home_kind: str, home_id: str, project_id: str) -> str:
    return _legacy_status_markdown(
        render_status_markdown(home_kind=home_kind, home_id=home_id, project_id=project_id)
    )


def refresh_generated_contact_py(
    *, home_path: Path, home_kind: str, home_id: str, project_id: str,
    installation_file: str = "",
) -> dict[str, Any]:
    """Replace only exact legacy generated contact.py; keep manual edits."""
    home_path = Path(home_path)
    target = home_path / "contact.py"
    legacy = render_contact_py_v1(
        home_kind=home_kind, home_id=home_id, project_id=project_id,
        installation_file=installation_file,
    )
    current = render_contact_py(
        home_kind=home_kind, home_id=home_id, project_id=project_id,
        installation_file=installation_file,
    )
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"status": "missing", "path": str(target)}
    except (OSError, UnicodeError):
        return {"status": "unreadable", "path": str(target)}
    if text not in {legacy, current}:
        return {"status": "modified", "path": str(target)}
    py_status = "current" if text == current else "updated"
    if py_status == "updated":
        temporary = target.with_name(f".{target.name}.staging-{__import__('uuid').uuid4().hex}")
        temporary.write_text(current, encoding="utf-8", newline="\n")
        temporary.replace(target)
    docs = {
        "contact_md": (
            home_path / "CONTACT.md",
            render_contact_markdown_v1(home_kind=home_kind, home_id=home_id, project_id=project_id),
            render_contact_markdown(home_kind=home_kind, home_id=home_id, project_id=project_id),
        ),
        "status_md": (
            home_path / "STATUS.md",
            render_status_markdown_v1(home_kind=home_kind, home_id=home_id, project_id=project_id),
            render_status_markdown(home_kind=home_kind, home_id=home_id, project_id=project_id),
        ),
    }
    files: dict[str, Any] = {"contact_py": {"status": py_status, "path": str(target)}}
    for label, (path, legacy_text, current_text) in docs.items():
        try:
            observed = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            files[label] = {"status": "missing", "path": str(path)}
            continue
        except (OSError, UnicodeError):
            files[label] = {"status": "unreadable", "path": str(path)}
            continue
        if observed == current_text:
            files[label] = {"status": "current", "path": str(path)}
        elif observed == legacy_text:
            temporary = path.with_name(f".{path.name}.staging-{__import__('uuid').uuid4().hex}")
            temporary.write_text(current_text, encoding="utf-8", newline="\n")
            temporary.replace(path)
            files[label] = {"status": "updated", "path": str(path)}
        else:
            files[label] = {"status": "modified", "path": str(path)}
    return {"status": py_status, "path": str(target), "files": files}


CONTACT_PY_TEMPLATE_V1 = _with_utf8_stdout(CONTACT_PY_TEMPLATE_V1)
CONTACT_PY_TEMPLATE = _contact_template_v2(CONTACT_PY_TEMPLATE_V1)


def render_contact_py_v1(
    *, home_kind: str, home_id: str, project_id: str, installation_file: str = ""
) -> str:
    return (
        CONTACT_PY_TEMPLATE_V1
        .replace("__HOME_KIND__", repr(home_kind))
        .replace("__HOME_ID__", repr(home_id))
        .replace("__PROJECT_ID__", repr(project_id))
        .replace("__INSTALL_FILE__", repr(str(installation_file or "")))
    )


def render_contact_py(
    *, home_kind: str, home_id: str, project_id: str, installation_file: str = ""
) -> str:
    return (
        CONTACT_PY_TEMPLATE
        .replace("__HOME_KIND__", repr(home_kind))
        .replace("__HOME_ID__", repr(home_id))
        .replace("__PROJECT_ID__", repr(project_id))
        .replace("__INSTALL_FILE__", repr(str(installation_file or "")))
    )


def render_contact_markdown(*, home_kind: str, home_id: str, project_id: str) -> str:
    project_line = f"- Project: {project_id}\n" if project_id else "- Project: none (installation-level Home)\n"
    return (
        "# PAOS Contact\n\n"
        f"- Home kind: {home_kind}\n"
        f"- Home id: {home_id}\n"
        f"{project_line}"
        "- Home resolution: the installed PAOS installation descriptor and its existing Project/Rooter resolver.\n"
        "- Shared implementation: installed Source; this file contains no driver, token, PID, or native credential.\n\n"
        "## Commands\n\n"
        "- python contact.py status — compact identity/config/STOP/receiver/contact status without reading TODO or Notice history. Read-only; bad TODO does not block it.\n"
        "- python contact.py status --full — also read the complete Home read model (Current, Tasks, Notice/recovery history, source fingerprints). Read-only; it does not mark Notice read.\n"
        "- python contact.py wake --message ... — one explicit native wake through the existing wake implementation. It does not create durable Mail/Notice and does not bypass STOP or an unconfigured target.\n"
        "- python contact.py notify --message-id <id> — internal Project Agent path; keeps the existing durable activation-intent behavior. Does not mark Notice read or directly wake the Runtime.\n"
        "- python contact.py notify --caller <id> --message-id <external-id> [--remind] [--token-stdin] — authorized external caller for this exact Home (Project or Rooter); persists/uses the existing Notice and wakes once only with remind permission.\n"
        "- python contact.py prepare — status/preflight only. It never fabricates a SessionStart event, copies native credentials, or claims a new receiver is prepared.\n"
        "- python contact.py send --caller <id> --message-id <external-id> --body-file <file> [--remind] [--token-stdin] — authorized external durable send to this exact Home; defaults to Mail/Notice without native remind.\n"
        "- Credentials come from the private `PAOS_EXTERNAL_TOKEN` environment or stdin (`--token-stdin`), never argv, Markdown or logs. Missing/revoked scope is rejected before delivery; no production grant is created here. Replaying the same caller/target/message with the same body is idempotent; different bytes are rejected. An uncertain native result is not resent automatically.\n\n"
        "## Read / recovery boundary\n\n"
        "- status uses the shared Home read service and exact Home resolver.\n"
        "- read_pending remains visible when a Notice is already read but still pending/unfinished.\n"
        "- Source fingerprints are raw-byte observations; the multi-file view is best-effort rather than an atomic global snapshot.\n"
        "- Missing, unreadable, filtered-out, or semantically unknown sources remain explicit; this page does not infer history or acceptance.\n"
    )


def render_status_markdown(*, home_kind: str, home_id: str, project_id: str) -> str:
    project_line = f"- Project: {project_id}\n" if project_id else "- Project: none (installation-level Home)\n"
    return (
        f"# PAOS Workstation Status — {home_id}\n\n"
        f"- Home kind: {home_kind}\n"
        f"- Home id: {home_id}\n"
        f"{project_line}"
        "- This is a stable navigation page, not a second source of truth.\n\n"
        "## Start here\n\n"
        "1. Read ENTRY.md.\n"
        "2. Read TODO.md and continue from its current section.\n"
        "3. Read CONTACT.md for the exact local contact entry.\n"
        "4. Run python contact.py status for compact contact status; add --full for the live Home read model.\n"
        "5. Inspect mailbox/ and notices/ only within this exact Home; do not scan guessed sibling directories.\n\n"
        "## Durable surfaces\n\n"
        "- ENTRY.md — navigation.\n"
        "- TODO.md — current work facts and task-level refs.\n"
        "- mailbox/ — durable inputs.\n"
        "- notices/ — Notice and read/handled sidecars.\n"
        "- CONTACT.md + contact.py — thin local contact/wake entry.\n\n"
        "The live read model reports observed_at, source fingerprints, current fields, read-pending recovery items, and explicit missing/filter scope. This page itself is not an acceptance receipt.\n"
    )


def ensure_contact_package(
    *,
    home_path: Path,
    home_kind: str,
    home_id: str,
    project_id: str = "",
    installation_file: str = "",
) -> dict[str, Any]:
    """Create the three thin Home files once; never overwrite an existing file."""
    home_path = Path(home_path)
    if not home_path.is_dir():
        raise WorkstationProblem(
            "contact_home_missing",
            f"Contact package Home 不存在：{home_path}",
            {"home_path": str(home_path), "home_id": home_id},
        )
    if home_kind not in {"project_agent", "rooter"}:
        raise WorkstationProblem(
            "contact_home_kind_invalid",
            f"不支持的 Home kind：{home_kind}",
            {"home_kind": home_kind},
        )
    home_id = _single_line(home_id)
    if not home_id:
        raise WorkstationProblem("contact_home_id_missing", "Contact package Home id 为空。")
    project_id = _single_line(project_id)
    if home_kind == "rooter" and project_id:
        raise WorkstationProblem(
            "contact_rooter_project_forbidden",
            "Rooter Contact package 不绑定 Project。",
            {"project_id": project_id},
        )
    if home_kind == "project_agent" and not project_id:
        raise WorkstationProblem(
            "contact_project_id_missing",
            "Project Agent Contact package 必须带 project_id。",
            {"home_id": home_id},
        )

    files = {
        "contact_py": home_path / "contact.py",
        "contact_md": home_path / "CONTACT.md",
        "status_md": home_path / "STATUS.md",
    }
    for label, path in files.items():
        if path.exists() and not path.is_file():
            raise WorkstationProblem(
                "contact_package_path_conflict",
                f"Contact package 路径不是普通文件：{path}",
                {"label": label, "path": str(path)},
            )

    contents = {
        files["contact_py"]: render_contact_py(
            home_kind=home_kind,
            home_id=home_id,
            project_id=project_id,
            installation_file=installation_file,
        ),
        files["contact_md"]: render_contact_markdown(
            home_kind=home_kind,
            home_id=home_id,
            project_id=project_id,
        ),
        files["status_md"]: render_status_markdown(
            home_kind=home_kind,
            home_id=home_id,
            project_id=project_id,
        ),
    }
    created: list[str] = []
    existing: list[str] = []
    for path, content in contents.items():
        if _publish_text_if_absent(path, content):
            created.append(str(path))
        else:
            existing.append(str(path))
    return {
        "schema": CONTACT_PACKAGE_SCHEMA,
        "home_kind": home_kind,
        "home_id": home_id,
        "project_id": project_id or None,
        "home_path": str(home_path),
        "paths": {key: str(value) for key, value in files.items()},
        "created_paths": created,
        "existing_paths": existing,
        "overwritten": False,
    }

def ensure_fixed_workstation(
    *,
    root: Path,
    project: dict[str, Any],
    session: dict[str, Any],
    work: dict[str, Any] | None = None,
    objective: str = "",
    workflow_library: str = "",
    guide_root: str = "",
    entry_template: str = "",
    skill_library: str = "",
    guide_ref: str = "",
    ops_ref: str = "",
    workflow_index_ref: str = "",
    skill_index_ref: str = "",
    tool_index_ref: str = "",
    staff_number: str = "",
    installation_file: str = "",
    library_roots_config: str = "",
    source_root: str = "",
) -> dict[str, Any]:
    """Create or repair one stable Project-local Agent Workstation.

    Existing ENTRY/TODO bytes are never replaced. Re-running this function is
    therefore safe after humans or Agents have edited the Markdown.
    """
    agent_id = _single_line(session.get("id"))
    if not agent_id:
        raise WorkstationProblem(
            "workstation_agent_id_missing",
            "无法建立固定工位：Session/Agent ID 为空。",
        )

    # P1 migration guard: do not create the V1.1 entry beside an unknown legacy
    # ENTRY. Only the exact generated pre-V1.1 locator may be retired.
    legacy_entry = _preflight_legacy_agent_entry(root, agent_id)
    workstation = root / "Workstations" / agent_id
    entry_text = render_fixed_entry(
        project=project,
        session=session,
        workstation_path=workstation,
        workflow_library=workflow_library,
        guide_root=guide_root,
        entry_template=entry_template,
        skill_library=skill_library,
        guide_ref=guide_ref,
        ops_ref=ops_ref,
        workflow_index_ref=workflow_index_ref,
        skill_index_ref=skill_index_ref,
        tool_index_ref=tool_index_ref,
        staff_number=staff_number,
        installation_file=installation_file,
        library_roots_config=library_roots_config,
        source_root=source_root,
    )
    todo_text = render_initial_todo(
        project=project,
        session=session,
        work=work,
        objective=objective,
    )

    vault = ensure_project_vault(root)
    agents_navigation = sync_project_agents_navigation(
        root,
        workflow_root=workflow_library,
        skill_root=skill_library,
        tool_catalog=tool_index_ref,
    )
    created: list[str] = []
    if not workstation.exists():
        stage = workstation.parent / f".{agent_id}.staging-{uuid.uuid4().hex}"
        try:
            stage.mkdir()
            (stage / "ENTRY.md").write_text(entry_text, encoding="utf-8")
            (stage / "TODO.md").write_text(todo_text, encoding="utf-8")
            (stage / "mailbox").mkdir()
            (stage / "notices").mkdir()
            try:
                os.rename(stage, workstation)
                created.extend(
                    [
                        str(workstation),
                        str(workstation / "ENTRY.md"),
                        str(workstation / "TODO.md"),
                        str(workstation / "mailbox"),
                        str(workstation / "notices"),
                    ]
                )
            except FileExistsError:
                shutil.rmtree(stage, ignore_errors=True)
        except Exception as exc:
            shutil.rmtree(stage, ignore_errors=True)
            if isinstance(exc, WorkstationProblem):
                raise
            raise WorkstationProblem(
                "workstation_home_publish_failed",
                f"固定工位初始化失败：{workstation}",
                {"workstation_path": str(workstation), "cause": str(exc)},
            ) from exc

    if not workstation.exists() or not workstation.is_dir():
        raise WorkstationProblem(
            "workstation_home_invalid",
            f"固定工位路径不可用：{workstation}",
            {"workstation_path": str(workstation)},
        )

    _validate_existing_workstation_home(workstation)
    if _publish_text_if_absent(workstation / "ENTRY.md", entry_text):
        created.append(str(workstation / "ENTRY.md"))
    if _publish_text_if_absent(workstation / "TODO.md", todo_text):
        created.append(str(workstation / "TODO.md"))
    mailbox = workstation / "mailbox"
    if not mailbox.exists():
        mailbox.mkdir()
        created.append(str(mailbox))

    notices = workstation / "notices"
    active_todo = parse_workstation_todo(
        (workstation / "TODO.md").read_text(encoding="utf-8")
    )
    if active_todo.get("schema") == "paos-todo/v4" and not notices.exists():
        notices.mkdir()
        created.append(str(notices))

    retired_legacy_entry = _retire_generated_legacy_agent_entry(legacy_entry)
    return {
        "workstation_path": str(workstation),
        "entry_path": str(workstation / "ENTRY.md"),
        "todo_path": str(workstation / "TODO.md"),
        "mailbox_path": str(mailbox),
        "notice_path": str(notices),
        "created_paths": created,
        "retired_legacy_entry": retired_legacy_entry,
        "project_vault": vault,
        "agents_navigation": agents_navigation,
    }


def parse_workstation_todo(text: str) -> dict[str, Any]:
    """Exact current TODO contract. No runtime fallback to pre-Portable schemas."""
    try:
        return parse_todo(text)
    except TodoProblem as exc:
        raise WorkstationProblem(exc.code, str(exc), exc.details) from exc


def read_fixed_workstation(
    root: Path,
    agent_id: str,
    *,
    tolerate_todo_errors: bool = False,
) -> dict[str, Any]:
    """Read the stable workstation without mutating Project or PAOS state."""
    legacy_entry = _legacy_agent_entry_path(root, agent_id)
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
    workstation = root / "Workstations" / agent_id
    if not workstation.is_dir():
        raise WorkstationProblem(
            "workstation_home_missing",
            f"固定工位不存在：{workstation}",
            {"workstation_path": str(workstation)},
        )
    _validate_existing_workstation_home(workstation)
    todo_path = workstation / "TODO.md"
    todo_text: str | None = None
    todo_error: dict[str, Any] | None = None
    if not todo_path.is_file():
        problem = WorkstationProblem(
            "workstation_todo_missing",
            f"固定工位缺少 TODO.md：{todo_path}",
            {"todo_path": str(todo_path)},
        )
        if not tolerate_todo_errors:
            raise problem
        todo_error = {"code": problem.code, "detail": str(problem), **problem.details}
    else:
        try:
            todo_text = todo_path.read_text(encoding="utf-8")
        except UnicodeError as exc:
            problem = WorkstationProblem(
                "workstation_todo_invalid_encoding",
                f"TODO.md 不是有效 UTF-8 文本：{todo_path}",
                {"todo_path": str(todo_path), "reason": str(exc)},
            )
            if not tolerate_todo_errors:
                raise problem from exc
            todo_error = {"code": problem.code, "detail": str(problem), **problem.details}
        except OSError as exc:
            problem = WorkstationProblem(
                "workstation_todo_unreadable",
                f"无法读取固定工位 TODO.md：{todo_path}",
                {"todo_path": str(todo_path), "reason": str(exc)},
            )
            if not tolerate_todo_errors:
                raise problem from exc
            todo_error = {"code": problem.code, "detail": str(problem), **problem.details}
    parsed_todo: dict[str, Any] = {}
    if todo_text is not None and todo_error is None:
        try:
            parsed_todo = parse_workstation_todo(todo_text)
        except WorkstationProblem as problem:
            if not tolerate_todo_errors:
                raise
            todo_error = {
                "code": problem.code,
                "detail": str(problem),
                **problem.details,
            }

    mailbox = workstation / "mailbox"
    messages = sorted(
        path.name for path in mailbox.glob("*.md")
    ) if mailbox.is_dir() else []
    notices = workstation / "notices"
    notice_files = sorted(
        path.name for path in notices.glob("notice-*.md")
    ) if notices.is_dir() else []
    return {
        "workstation_path": str(workstation),
        "entry_path": str(workstation / "ENTRY.md"),
        "entry_exists": (workstation / "ENTRY.md").is_file(),
        "todo_path": str(todo_path),
        "todo": parsed_todo,
        "todo_error": todo_error,
        "mailbox": {
            "path": str(mailbox),
            "ready": mailbox.is_dir(),
            "message_count": len(messages),
            "messages": messages,
        },
        "notices": {
            "path": str(notices),
            "ready": notices.is_dir(),
            "notice_count": len(notice_files),
            "notices": notice_files,
        },
    }
