"""Desktop onboarding through the existing installation, project and Home writers.

No desktop registry. The project name is its INDEX heading; registration stays
the same five fields. An empty project still needs one named coordinator.
"""
from __future__ import annotations

from argparse import Namespace
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re

from paos_agent_numbers import load_numbers, resolve_numbers_path
from paos_cli_setup import execute_project, execute_workstation
from paos_installation import effective_data_root, effective_system_root, load_installation_descriptor
from paos_registry import ProjectRegistry
from paos_setup import RELEASE, create_workspace, detect_hosts, write_launcher


def local_folder(raw) -> Path:
    if not isinstance(raw, str) or not raw.strip() or raw.startswith(('//', '\\\\')):
        raise ValueError('请选择本机文件夹')
    path = Path(raw).expanduser()
    if not path.is_absolute() or path.parent == path or '..' in path.parts:
        raise ValueError('请选择本机绝对路径，不能使用整块磁盘')
    if path.exists() and not path.is_dir():
        raise ValueError(f'路径不是目录：{path}')
    path = path.resolve()
    if path.is_relative_to(RELEASE):
        raise ValueError('工作目录应放在程序目录之外')
    return path


def choose_folder(title: str) -> str | None:
    """Use the Windows shell picker. A cancel never starts setup."""
    if os.name != 'nt':
        raise ValueError('图形目录选择仅适用于 Windows')
    class BrowseInfo(ctypes.Structure):
        _fields_ = [('owner', wintypes.HWND), ('root', ctypes.c_void_p),
                    ('display', wintypes.LPWSTR), ('title', wintypes.LPCWSTR),
                    ('flags', wintypes.UINT), ('callback', ctypes.c_void_p),
                    ('param', wintypes.LPARAM), ('image', ctypes.c_int)]

    shell = ctypes.WinDLL('shell32')
    ole = ctypes.OleDLL('ole32')
    browse = shell.SHBrowseForFolderW
    browse.argtypes, browse.restype = [ctypes.POINTER(BrowseInfo)], ctypes.c_void_p
    decode = shell.SHGetPathFromIDListEx
    decode.argtypes = [ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    free = ctypes.WinDLL('ole32').CoTaskMemFree
    free.argtypes, free.restype = [ctypes.c_void_p], None
    ole.OleInitialize(None)
    try:
        display = ctypes.create_unicode_buffer(260)
        info = BrowseInfo(None, None, ctypes.cast(display, wintypes.LPWSTR), title, 0x51)
        item = browse(ctypes.byref(info))
        if not item:
            return None
        try:
            path = ctypes.create_unicode_buffer(32768)
            if not decode(item, path, len(path), 0):
                raise ValueError('请选择本机文件系统中的目录')
            return str(local_folder(path.value))
        finally:
            free(item)
    finally:
        ctypes.WinDLL('ole32').OleUninitialize()


def project_view(record):
    root = Path(record['root_path'])
    name = root.name
    index = root / 'INDEX.md'
    if index.is_file() and index.resolve() == index.absolute():
        with index.open(encoding='utf-8-sig') as f:
            heading = f.readline().strip()
        if heading.startswith('# ') and heading != '# 项目 ' + record['id']:
            name = heading[2:].strip() or name
    return dict(id=record['id'], name=name, path=str(root), homes=record['homes'],
                coordinator=record['coordinator_home_id'])


def records(installation):
    cfg = load_installation_descriptor(installation)
    if not cfg['configured']:
        return []
    directory = effective_data_root(cfg) / 'project-registry/projects'
    registry = ProjectRegistry(installation)
    return [registry.read_record(p.stem) for p in sorted(directory.glob('*.json')) if p.stem.isdigit()]


def state(installation: Path, services, readonly: bool) -> dict:
    cfg = load_installation_descriptor(installation)
    ready = cfg['configured']
    detected = detect_hosts(installation)
    return dict(ok=True, initialized=ready, readonly=readonly,
                installation_file=str(installation), default_root=str(Path.home()/'Documents/PAOE'),
                system_root=str(effective_system_root(cfg)) if ready else '',
                data_root=str(effective_data_root(cfg)) if ready else '',
                projects=[project_view(row) for row in records(installation)],
                hosts=detected['hosts'], services=services)


def _free_staff(occupied: set[str], requested: str = '') -> str:
    if requested:
        if not re.fullmatch(r'S\d{3,}', requested):
            raise ValueError('工号格式应为 S001')
        if requested in occupied:
            raise ValueError(f'工号已使用：{requested}')
        return requested
    n = 1
    while f'S{n:03d}' in occupied:
        n += 1
    return f'S{n:03d}'


def _occupied(installation, existing):
    labels = {who for row in existing for who in row['homes']}
    if installation.is_file():
        labels.update(load_numbers(resolve_numbers_path(None, installation)).values())
    return labels


def _validate_project(root: Path, staff: str):
    """Preflight collisions before registration, including redirected Home parents."""
    for part in ('Workstations', 'Works', 'Workstations/' + staff):
        path = root / part
        if path.resolve() != path or (path.exists() and not path.is_dir()):
            raise ValueError(f'项目保留目录冲突：{path}')
    for part in ('INDEX.md', 'HISTORY.md', 'TEAM.md', 'AGENTS.md'):
        path = root / part
        if path.resolve() != path or (path.exists() and not path.is_file()):
            raise ValueError(f'项目入口文件冲突：{path}')


def _init_home(installation: Path, registry, pid, staff, role, title=''):
    args = Namespace(workstation_command='init', project_id=pid, session_id=staff, root=None,
                     role=role, prepare_project=True, project_title=title)
    execute_workstation(args, registry, installation)
    return dict(id=staff, staff=staff, project_id=pid, role=role)


def workstation(installation: Path, request: dict) -> dict:
    registry = ProjectRegistry(installation)
    pid = str(request['project_id'])
    row = registry.read_record(pid)
    staff = request['staff'].strip().upper()
    if not staff:
        raise ValueError('请填写工号')
    if staff not in row['homes']:
        _free_staff(_occupied(installation, records(installation)), staff)
    _validate_project(Path(row['root_path']), staff)
    if staff not in row['homes']:
        args = Namespace(project_command='home-add', project_id=pid, home_id=staff,
                         expected_fingerprint=None)
        execute_project(args, registry, installation)
    return _init_home(installation, registry, pid, staff, request.get('role', ''))


def _plan(installation, projects, protected):
    """Resolve every folder and staff number first so a bad third row rejects the batch."""
    if not isinstance(projects, list) or not all(isinstance(item, dict) for item in projects):
        raise ValueError('请按项目提供文件夹')
    existing = records(installation)
    occupied = _occupied(installation, existing)
    ids = {row['id'] for row in existing}
    paths = {Path(row['root_path']).resolve(): row for row in existing}
    plan = []
    for item in projects:
        root = local_folder(item['path'])
        pid = str(item.get('id') or '')
        title = ' '.join((item.get('name') or root.name).split())
        seat = item.get('create_home') or {}
        if not isinstance(seat, dict):
            raise ValueError('请提供首位成员的工号和职责')
        staff = (seat.get('staff') or '').strip().upper()
        role = ' '.join((seat.get('role') or 'Coordinator').split())
        if root in paths:
            row = paths[root]
            if not row or (pid and row['id'] != pid) or (staff and row['coordinator_home_id'] != staff):
                raise ValueError('同一路径不能重复登记或改派负责人')
            plan.append((root, row['id'], row['coordinator_home_id'], role, title, True))
            continue
        if any(root.is_relative_to(p) or p.is_relative_to(root) for p in [*protected, *paths]):
            raise ValueError('项目与程序、运行数据或其他项目目录不能互相包含')
        if pid:
            ProjectRegistry._project_id(pid)
            if pid in ids:
                raise ValueError(f'项目号已登记：{pid}')
        else:
            pid = next((str(n) for n in range(1001, 4000) if str(n) not in ids), '')
            if not pid:
                raise ValueError('没有空闲项目号')
        staff = _free_staff(occupied, staff)
        _validate_project(root, staff)
        occupied.add(staff)
        ids.add(pid)
        paths[root] = None
        plan.append((root, pid, staff, role, title, False))
    return plan


def onboard(installation: Path, request: dict, *, initial: bool) -> list[dict]:
    """Initialize the selected workspace or add one folder. Never switch a live profile."""
    cfg = load_installation_descriptor(installation)
    if initial:
        root = local_folder(request['system_root'])
        system = root / 'System'
        data = local_folder(request['data_root']) if request.get('data_root') else root / 'Data'
        if cfg['configured'] and (system != effective_system_root(cfg) or
                                  (request.get('data_root') and data != effective_data_root(cfg))):
            raise ValueError('此安装已接入其他工作区，请沿原入口打开')
        if cfg['configured']:
            data = effective_data_root(cfg)
        projects = request.get('projects', [])
    else:
        if not cfg['configured']:
            raise ValueError('请先选择工作区')
        system, data = effective_system_root(cfg), effective_data_root(cfg)
        root = system.parent
        projects = [request]
    plan = _plan(installation, projects, [system, data, root / 'EXM', root / 'Libraries', RELEASE])
    if initial:
        created = create_workspace(installation, root, data_root=data)
        if created['action'] == 'created':
            write_launcher(installation)
    registry = ProjectRegistry(installation)
    result = []
    for path, pid, staff, role, title, existed in plan:
        path.mkdir(parents=True, exist_ok=True)
        if not existed:
            args = Namespace(project_command='register', project_id=pid, root=str(path),
                             coordinator=staff, home=[])
            execute_project(args, registry, installation)
        if not existed or not (path / 'Workstations' / staff / 'TODO.md').is_file():
            _init_home(installation, registry, pid, staff, role, title)
        (path / 'Works').mkdir(exist_ok=True)
        result.append(project_view(registry.read_record(pid)))
    return result
