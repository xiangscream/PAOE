"""准备桌面工作区、接入现有资料并供命令行使用。

工位仍经 project / workstation 登记。绑定、投递和停止沿 wake。
这里没有另一份宿主名录、自动群发、定时探测或新的凭据文件。
"""

from __future__ import annotations

import argparse
import os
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
    "dsh": ("dsh", "adapters/dsh-wake/README.md"),
}


def add_setup_commands(commands: argparse._SubParsersAction) -> None:
    """Configure only the hosts requested by the owner, even if several are installed."""
    detect = commands.add_parser("detect", help="读本机宿主、工位和停止标记，不发提醒")
    detect.add_argument("--use", choices=HOSTS, nargs="+", help="只列主人这次所选的宿主")
    create = commands.add_parser("workspace", help="首次准备空工作区，代码和个人资料分开")
    create.add_argument("folder", type=Path)
    connect = commands.add_parser("connect", help="在当前资料库启用主体，保留现有工作")
    connect.add_argument("vault", type=Path)
    connect.add_argument("--workspace", type=Path, help="首次使用时指定库外的工作目录")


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


def opencode_service(installation: Path) -> dict[str, str]:
    """Report the local V2 server and its credential file, never the password.

    A managed setup has an explicit profile. A regular OpenCode desktop writes
    its own service.json, which already carries the URL and authentication.
    """
    import json
    from urllib.parse import urlsplit

    profile = installation.parent / "runtimes/opencode/RUNTIME.json"
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    location = profile if profile.is_file() else state / "opencode/service.json"
    if not location.is_file():
        return {}
    try:
        metadata = json.loads(location.read_text("utf-8-sig"))
        if not isinstance(metadata, dict) or not isinstance(metadata.get("url"), str):
            return {}
        url = urlsplit(metadata["url"])
        if url.scheme not in {"http", "https"} or url.hostname not in {"localhost", "127.0.0.1", "::1"}:
            return {}
        if url.username or url.password or url.query or url.fragment:
            return {}
        credential = metadata.get("auth_file") if location == profile else str(location)
        return {"url": url.geturl(), "auth_file": credential or ""}
    except (OSError, ValueError) as exc:
        # Optional client configuration cannot block another host's enrollment.
        return {"problem": f"无法读取 OpenCode 服务地址，请在客户端确认后填写。{type(exc).__name__}"}


def detect_hosts(installation: Path, selected: list[str] | None = None) -> dict:
    """Read Contact once. Do not return credentials, native conversation IDs or prompts."""
    from paos_contact import load_native_targets
    from paos_workstation import posix_windows_drive_locator

    descriptor = load_installation_descriptor(installation)
    targets = {}
    if descriptor["configured"]:
        targets = load_native_targets(PROGRAM, installation_path=installation) or {}
    server_hint = opencode_service(installation) if not selected or "opencode" in selected else {}
    hosts = {}
    for runtime in selected or HOSTS:
        command, docs = HOSTS[runtime]
        hosts[runtime] = dict(
            command=host_program(command), guide=(PROGRAM / docs).as_posix(), contacts=[]
        )
    other = []
    projects = {}
    if descriptor["configured"]:
        import json

        registry = effective_data_root(descriptor) / "project-registry/projects"
        for path in sorted(registry.glob("*.json")):
            if path.stem.isdigit():
                row = json.loads(path.read_text("utf-8-sig"))
                projects[row["id"]] = dict(
                    root=row["root_path"],
                    homes=row["homes"],
                    coordinator=row["coordinator_home_id"],
                )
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
        projects=projects,
        rooter="rooter-001" if descriptor.get("rooter_home") else None,
        opencode_server=server_hint,
        dsh_receiver=str(
            Path(os.environ.get("DSH_HOME", Path.home() / ".dsh")) / "wake-receiver/receiver.json"
        ),
        hosts=hosts,
        other=other,
        next="选择本人使用的宿主。沿 wake status 查看绑定，用 wake trigger 只提醒指定原会话，收到对方答复后再判断能否工作。",
    )


def seed_notes(vault: Path, workspace: Path) -> list[str]:
    """Resolve cross-vault links once, on first use. Leave personal notes in place."""
    from urllib.parse import quote

    locations = {"System": vault, "EXM": workspace / "EXM", "Libraries": workspace / "Libraries"}
    names = [
        Path(name)
        for name in (
            "HOME.md",
            "SYSTEM.md",
            "PROJECTS.md",
            "记忆.md",
            "RESOURCES.md",
            "MAINTENANCE.md",
            "UPGRADE.md",
            ".paoe-system-vault",
            "rooter/README.md",
            "Learning/ROADMAP.md",
            "Learning/GLOSSARY.md",
        )
    ]
    for directory in ("Guide", "Project-Template", "CAT"):
        names.extend(
            p.relative_to(RELEASE)
            for p in (RELEASE / directory).rglob("*")
            if p.is_file() and p.suffix == ".md" and "__pycache__" not in p.parts
        )
    created = []
    for name in names:
        target = vault / name
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            text = (RELEASE / name).read_text(encoding="utf-8")
            # The note after &file= is URI-encoded already. Resolve only the prefix:
            # on one computer two different folders may both be called EXM.
            for key, root in locations.items():
                text = text.replace(
                    f"obsidian://open?vault={key}&file=",
                    "obsidian://open?path=" + quote(root.as_posix() + "/", safe=""),
                )
            target.write_text(text, encoding="utf-8", newline="\n")
            created.append(name.as_posix())
    return created


def _stable_absolute_path(raw: object) -> Path | None:
    from paos_workstation import posix_windows_drive_locator

    text = str(raw or "").strip()
    if not text:
        return None
    path = Path(posix_windows_drive_locator(text)).expanduser()
    return path.resolve() if path.is_absolute() else None


def _registered_experience_root(installation: Path, descriptor: dict) -> Path | None:
    direct = _stable_absolute_path(descriptor.get("experience_root"))
    if direct is not None:
        return direct
    try:
        from paos_registry import ProjectRegistry

        record = ProjectRegistry(installation).read_record("3005")
    except (OSError, ValueError):
        return None
    return _stable_absolute_path(record.get("root_path"))


def _registered_library_roots(
    descriptor: dict,
) -> tuple[Path | None, Path | None, Path | None]:
    from paos_library import load_library_roots

    config = _stable_absolute_path(descriptor.get("library_roots_config"))
    if config is None:
        return None, None, None
    try:
        roots = load_library_roots(config, validate_roots=False)
    except (OSError, ValueError):
        return None, None, None
    if not roots.get("registered"):
        return None, None, None
    workflow = _stable_absolute_path(roots.get("workflow_root"))
    skill = _stable_absolute_path(roots.get("skill_root"))
    libraries = (
        workflow.parent
        if workflow is not None and skill is not None and workflow.parent == skill.parent
        else None
    )
    return libraries, workflow, skill


def _seed_reconnected_memory(installation: Path, vault: Path, descriptor: dict) -> bool:
    """Add only a missing root memory note, preserving existing handwriting."""
    from urllib.parse import quote

    target = vault / "记忆.md"
    if target.exists() or target.is_symlink():
        return False
    text = (RELEASE / "记忆.md").read_text(encoding="utf-8")

    def prefix(root: Path) -> str:
        return "obsidian://open?path=" + quote(root.as_posix() + "/", safe="")

    experience = _registered_experience_root(installation, descriptor)
    if experience is not None:
        text = text.replace("obsidian://open?vault=EXM&file=", prefix(experience))
    libraries, workflow, skill = _registered_library_roots(descriptor)
    if workflow is not None:
        text = text.replace(
            "obsidian://open?vault=Libraries&file=workflow%2FCATALOG.md",
            "obsidian://open?path=" + quote((workflow / "CATALOG.md").as_posix(), safe=""),
        )
    if skill is not None:
        text = text.replace(
            "obsidian://open?vault=Libraries&file=skill%2FCATALOG.md",
            "obsidian://open?path=" + quote((skill / "CATALOG.md").as_posix(), safe=""),
        )
    if libraries is not None:
        text = text.replace("obsidian://open?vault=Libraries&file=", prefix(libraries))
    try:
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    except FileExistsError:
        return False
    return True


def _migrate_pristine_legacy_catalogs(descriptor: dict) -> None:
    """Reuse normal catalog generation for 0.4.0's unedited starter pages only."""
    from paos_library import STARTER_CATALOGS, refresh_skill_catalog, refresh_workflow_catalog

    _, workflow, skill = _registered_library_roots(descriptor)
    for root, kind, refresh in ((workflow, "workflow", refresh_workflow_catalog),
                                (skill, "skill", refresh_skill_catalog)):
        if root is None:
            continue
        target = root / "CATALOG.md"
        if target.is_file() and not target.is_symlink():
            if target.read_bytes() in STARTER_CATALOGS[kind]:
                refresh(root)


def connect_vault(installation: Path, vault: Path, workspace: Path | None) -> dict:
    """Adopt the current vault without replacing an existing project, binding or draft."""
    vault = vault.expanduser().resolve()
    installation = installation.expanduser().resolve()
    if not vault.is_dir():
        raise ValueError("请先在 Obsidian 打开要接入的本地库。")
    if installation.is_file():
        cfg = load_installation_descriptor(installation)
        original = effective_system_root(cfg)
        if original != vault:
            raise ValueError(f"这台机器已接入 {original}，请回原库继续。")
        # The installation also owns real staff numbers, private credentials and the data root.
        # A reconnect changes just the program location and preserves existing notes.
        descriptor = write_installation_descriptor(
            installation,
            source_root=str(PROGRAM),
            system_root=str(vault),
            library_roots_config=cfg["library_roots_config"],
        )
        _seed_reconnected_memory(installation, vault, descriptor)
        _migrate_pristine_legacy_catalogs(descriptor)
        action = "reconnected"
    else:
        root = (workspace or installation.parent / "Workspace").expanduser().resolve()
        if root.is_relative_to(vault):
            raise ValueError("请选择当前库之外的位置存放运行数据和其他库。")
        create_workspace(installation, root, vault=vault)
        action = "created"
    command = write_launcher(installation)
    return dict(
        ok=True,
        action=action,
        system_root=str(vault),
        cli=str(command),
        installation=str(installation),
        data_root=str(effective_data_root(load_installation_descriptor(installation))),
    )


def _console_python() -> Path:
    import sys
    python = Path(sys.executable).resolve()
    return python.with_name("python.exe") if python.name.lower() == "pythonw.exe" else python


def launcher_bytes(installation: Path) -> bytes:
    """Return the exact managed command. This also lets setup recognize drift without writing."""

    # The launcher is install-local. It also works with the desktop closed.
    # cmd first reads an ASCII line selecting UTF-8, then handles a Chinese profile or vault.
    line = '"{}" -B -X utf8 "{}" --installation-file "%~dp0..\\installation.json" %*'
    exe = str(_console_python()).replace("%", "%%")
    entry = str(PROGRAM / "scripts/paos.py").replace("%", "%%")
    if installation.name != "installation.json":
        line = line.replace("%~dp0..\\installation.json", str(installation).replace("%", "%%"))
    header = '@echo off\r\n@"%SystemRoot%\\System32\\chcp.com" 65001 >nul\r\n'
    # %* has already lost the second line. Delayed expansion preserves the
    # original /c command for validation without executing it a second time.
    header += ('@setlocal EnableDelayedExpansion\r\n@set "PAOS_BATCH_INPUT=!cmdcmdline!"\r\n'
               '@setlocal DisableDelayedExpansion\r\n')
    return (header + line.format(exe, entry) + "\r\n").encode("utf-8")


def write_powershell_launcher(installation: Path) -> None:
    """Use the installed console interpreter. Leave user-owned scripts untouched."""
    path = installation.parent / "bin/paos.ps1"
    marker = "# PAOE managed PowerShell entry"
    if path.is_symlink() or (path.exists() and not path.read_bytes().startswith(marker.encode("utf-8-sig"))):
        return

    def quoted(path):
        return "'" + str(path).replace("'", "''") + "'"

    descriptor = ("(Join-Path $PSScriptRoot '..\\installation.json')"
                  if installation.name == "installation.json" else quoted(installation))
    # Windows PowerShell 5 strips quotes in native arguments. Use the existing
    # UTF-8 body reader instead. A caller piping --body - owns stdin already.
    script = rf"""{marker}
$OutputEncoding = [Text.UTF8Encoding]::new($false)
$python = {quoted(_console_python())}
$entry = @('-B','-X','utf8',{quoted(PROGRAM/'scripts/paos.py')},'--installation-file',{descriptor})
$index = [Array]::IndexOf($args, '--body') + 1
if ($index -gt 0 -and $index -lt $args.Count -and $args[$index] -match '[\r\n"]') {{
    $body = $args[$index]
    $args[$index] = '-'
    $body | & $python @entry @args
}} elseif ($MyInvocation.ExpectingInput) {{
    $input | & $python @entry @args
}} else {{
    & $python @entry @args
}}
exit $LASTEXITCODE
"""
    desired = script.encode("utf-8-sig")  # Windows PowerShell 5 needs BOM for non-ASCII paths.
    if not path.exists() or path.read_bytes() != desired:
        path.write_bytes(desired)


def write_launcher(installation: Path) -> Path:
    """Keep the portable CLI beside this installation, never in a global user profile."""
    command = installation.parent / "bin/paos.cmd"
    command.parent.mkdir(parents=True, exist_ok=True)
    desired = launcher_bytes(installation)
    if not command.exists() or command.read_bytes() != desired:
        command.write_bytes(desired)
    write_powershell_launcher(installation)
    return command


def create_workspace(installation: Path, folder: Path, *, vault: Path | None = None,
                     data_root: Path | None = None) -> dict:
    """Seed a fresh workspace only. The descriptor is written last, when all paths exist."""
    from paos_library import (
        refresh_skill_catalog,
        refresh_workflow_catalog,
        register_library_roots,
    )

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
    system = vault or system
    if data_root is not None:
        data = data_root.resolve()
        if (data.is_relative_to(RELEASE) or data in (root, system, library, memory, root / "Projects")
                or any(data.is_relative_to(p) for p in (system, library, memory, root / "Projects"))
                or (data.exists() and (not data.is_dir() or any(data.iterdir())))):
            raise ValueError("运行数据须使用独立的空目录。")
    for path in (system, library, memory, data, root / "Projects"):
        path.mkdir(parents=True, exist_ok=True)
    seed_notes(system, root)
    (memory / "HOME.md").write_text("# 共同经历\n", encoding="utf-8")
    for name in ("Topics", "Projects", "Daily", "Sessions", "Materials", "Background", "心得"):
        (memory / name).mkdir()
    workflow, skill = library / "workflow", library / "skill"
    refresh_workflow_catalog(workflow)
    refresh_skill_catalog(skill)
    (library / "INDEX.md").write_text(
        "# 方法库\n\n[[workflow/CATALOG|工作流]] · [[skill/CATALOG|技能]]\n", encoding="utf-8"
    )
    roots, numbers = data / "library-roots.json", data / "AGENT-NUMBERS.json"
    register_library_roots(roots, workflow_root=workflow, skill_root=skill)
    numbers.write_text("{}\n", encoding="utf-8")
    write_installation_descriptor(
        installation,
        source_root=str(PROGRAM),
        system_root=str(system),
        experience_root=str(memory),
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
    """检测宿主、接入现有资料或首次建库；旧插件安装与下载入口已退役。"""
    if args.install_command == "detect":
        return detect_hosts(installation, args.use)
    if args.install_command == "connect":
        return connect_vault(installation, args.vault, args.workspace)
    if args.install_command == "workspace":
        return create_workspace(installation, args.folder)
    raise ValueError(f"不支持的安装命令：{args.install_command}")
