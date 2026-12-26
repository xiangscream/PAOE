"""新机器只做三件事：识别原来的宿主，放好工作目录，安装一张画板。

工位仍经 project / workstation 登记。绑定、投递和停止沿 wake。
这里没有另一份宿主名录、自动群发、定时探测或新的凭据文件。
"""

from __future__ import annotations

import argparse
import os
from datetime import datetime
from pathlib import Path
import shutil

from paos_installation import (
    effective_data_root,
    effective_system_root,
    load_installation_descriptor,
    write_installation_descriptor,
)

PROGRAM = Path(__file__).resolve().parents[1]
RELEASE = PROGRAM.parents[2]
# The CLI is one hint. A GUI-only host can have an existing working Contact.
HOSTS = {
    "codex": ("codex", "docs/CODEX-SELF-REMINDER.md"),
    "antigravity": ("agy", "docs/ANTIGRAVITY-HOOK.md"),
    "opencode": ("opencode", "adapters/opencode/README.md"),
    "dsh": ("dsh", "adapters/dsh/README.md"),
}


def add_setup_commands(commands: argparse._SubParsersAction) -> None:
    """Configure only the hosts requested by the owner, even if several are installed."""
    detect = commands.add_parser("detect", help="读本机宿主、工位和停止标记，不发提醒")
    detect.add_argument("--use", choices=HOSTS, nargs="+", help="只列主人这次所选的宿主")
    create = commands.add_parser("workspace", help="首次准备空工作区，代码和个人资料分开")
    create.add_argument("folder", type=Path)
    app = commands.add_parser(
        "obsidian", help="优先使用已安装版本，缺少时按需下载官方 Windows 安装包"
    )
    app.add_argument("--download-to", type=Path)
    board = commands.add_parser(
        "board", help="只在已登记的 System 安装画板，保留个人布局和插件设置"
    )
    board.add_argument("--restore", type=Path, help="用上次安装返回的备份目录还原")


def host_program(command: str) -> str | None:
    """Resolve a native command or a PowerShell launcher exposed on PATH."""
    binary = shutil.which(command)
    if binary:
        return binary
    # PowerShell recognizes .ps1 commands even when PATHEXT omits .PS1.
    for folder in os.get_exec_path():
        script = Path(folder) / (command + ".ps1")
        if folder and script.is_file():
            return str(script)
    if command == "agy" and "LOCALAPPDATA" in os.environ:
        gui = Path(os.environ["LOCALAPPDATA"]) / "Programs/Antigravity/Antigravity.exe"
        if gui.is_file():
            return str(gui)
    return None


def detect_hosts(installation: Path, selected: list[str] | None = None) -> dict:
    """Read Contact once. Do not return credentials, native conversation IDs or prompts."""
    from paos_contact import load_native_targets
    from paos_workstation import posix_windows_drive_locator

    descriptor = load_installation_descriptor(installation)
    targets = {}
    if descriptor["configured"]:
        targets = load_native_targets(PROGRAM, installation_path=installation) or {}
    hosts = {}
    for runtime in selected or HOSTS:
        command, docs = HOSTS[runtime]
        hosts[runtime] = dict(
            command=host_program(command), guide=(PROGRAM / docs).as_posix(), contacts=[]
        )
    other = []
    for who, target in sorted(targets.items()):
        driver = target["runtime"]
        stop = target.get("stop_file")
        contact = dict(
            home=who, stopped=bool(stop and Path(posix_windows_drive_locator(stop)).is_file())
        )
        if driver in hosts:
            hosts[driver]["contacts"].append(contact)
        elif driver not in HOSTS and not selected:
            other.append(dict(runtime=driver, **contact))
    return dict(
        ok=True,
        configured=descriptor["configured"],
        hosts=hosts,
        other=other,
        next="选择本人使用的宿主。沿 wake status 查看绑定，用 wake trigger 只提醒指定原会话，收到对方答复后再判断能否工作。",
    )


def create_workspace(installation: Path, folder: Path) -> dict:
    """Seed a fresh workspace only. The descriptor is written last, when all paths exist."""
    from paos_library import ensure_skill_library, ensure_workflow_library, register_library_roots

    root = folder.expanduser().resolve()
    if installation.exists():
        current = load_installation_descriptor(installation)
        if effective_system_root(current) != (root / "System"):
            raise ValueError("已有工作区。请用 install show 查看，迁移沿 install configure。")
        return dict(
            ok=True, action="reused", system_root=current.get("system_root") or str(root / "System")
        )
    if root.is_relative_to(RELEASE):
        raise ValueError("请把新工作区放在发行目录之外，以便将来直接更换程序。")
    if root.exists() and any(root.iterdir()):
        raise ValueError("新工作区请用空目录。已有工位用 install configure 原位登记。")
    system, library, memory, data = (root / part for part in ("System", "Libraries", "EXM", "Data"))
    for path in (system, library, memory, data, root / "Projects"):
        path.mkdir(parents=True, exist_ok=True)
    # Editable guides are seeded once. An upgrade must never replace an owner's notes.
    for name in ("Guide", "Project-Template", "CAT"):
        shutil.copytree(
            RELEASE / name, system / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
    for name in (
        "HOME.md",
        "SYSTEM.md",
        "PROJECTS.md",
        "记忆.md",
        "RESOURCES.md",
        "MAINTENANCE.md",
        "UPGRADE.md",
        ".paoe-system-vault",
    ):
        shutil.copyfile(RELEASE / name, system / name)
    (system / "rooter").mkdir()
    shutil.copyfile(RELEASE / "rooter/README.md", system / "rooter/README.md")
    shutil.copyfile(RELEASE / "Core/obsidian/memory/总览.base", memory / "总览.base")
    (memory / "HOME.md").write_text(
        "# 共同经历\n\n[[总览.base|主题、日期与出处]]\n", encoding="utf-8"
    )
    for name in ("Topics", "Projects", "Daily", "Sessions", "Materials", "Background", "心得"):
        (memory / name).mkdir()
    workflow, skill = library / "workflow", library / "skill"
    ensure_workflow_library(workflow)
    ensure_skill_library(skill)
    (library / "INDEX.md").write_text(
        "# 方法库\n\n[[workflow/CATALOG|工作流]] · [[skill/CATALOG|技能]]\n", encoding="utf-8"
    )
    for path, label in ((workflow, "工作流"), (skill, "技能")):
        (path / "CATALOG.md").write_text(f"# {label}\n\n[[README|使用说明]]\n", encoding="utf-8")
    roots, numbers = data / "library-roots.json", data / "AGENT-NUMBERS.json"
    register_library_roots(roots, workflow_root=workflow, skill_root=skill)
    numbers.write_text("{}\n", encoding="utf-8")
    write_installation_descriptor(
        installation,
        source_root=str(PROGRAM),
        system_root=str(system),
        data_root=str(data),
        library_roots_config=str(roots),
        agent_numbers_config=str(numbers),
    )
    return dict(
        ok=True,
        action="created",
        system_root=str(system),
        installation=str(installation),
        next="登记真实工位和原生会话，先用指定同事的真实答复验通唤醒。",
    )


def execute_setup(args: argparse.Namespace, installation: Path) -> dict:
    """Fetching the installer and enabling a community plugin are separate user actions."""
    if args.install_command == "detect":
        return detect_hosts(installation, args.use)
    if args.install_command == "workspace":
        return create_workspace(installation, args.folder)
    import paos_obsidian_setup as obsidian

    if args.install_command == "obsidian":
        current = obsidian.detect()
        if not current["found"] and args.download_to:
            return obsidian.download(args.download_to)
        return dict(ok=True, **current)
    descriptor = load_installation_descriptor(installation)
    data = effective_data_root(descriptor)
    vault = effective_system_root(descriptor)
    if args.restore:
        return obsidian.rollback(vault, args.restore)
    backup = data / "backups/system-board" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return obsidian.install(vault, RELEASE / "Core/obsidian/system-board", backup)
