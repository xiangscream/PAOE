#!/usr/bin/env python3
"""Build a deterministic System archive from committed Git objects only."""
from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent


def git(*args: str) -> bytes:
    return subprocess.check_output(['git', '-C', str(ROOT), *args], stderr=subprocess.PIPE)


def encoded(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


def validate_path(name: str) -> None:
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or '\\' in name:
        raise ValueError(f'unsafe archive path: {name}')
    if any(p in {'.git', '.backups', '.obsidian', '__pycache__', 'node_modules', 'private-data'} for p in path.parts):
        raise ValueError(f'private/generated path is tracked: {name}')
    if name.startswith(('Core/config/local/', 'Core/data/', 'rooter/')) and name != 'rooter/README.md':
        raise ValueError(f'machine state is tracked: {name}')
    # A later integration must not silently restore the retired host in the source ZIP.
    if name.startswith('Core/obsidian/') or name in {
            'obsidian_release.py', 'Core/code/paoe/scripts/paos_obsidian_setup.py'}:
        raise ValueError(f'retired host source: {name}')
    if name.startswith('Core/runtime/') and path.name in {
            'data.json', 'workspace.json', 'installation.json', 'library-roots.json'}:
        raise ValueError(f'runtime settings are local: {name}')
    if name.startswith('Core/runtime/system-board/') and (
            path.name in {'layout.json', 'layout.lock', 'highlight.json', 'legacy-links.json'} or 'legacy-windows' in path.parts):
        raise ValueError(f'System board layout and migration records belong to this machine: {name}')
    if path.name in {'.env', 'native-targets.json', 'runtime.json', 'auth.json', 'id_rsa'}:
        raise ValueError(f'private file is tracked: {name}')


# Exact, reviewed examples only; no directory-wide Core exception.
# Split drive literals keep this table from being mistaken for deployed paths.
EXAMPLE_PATHS = {
    # Offline rejection / unmounted media fixtures, never opened by the desktop.
    'tests/test_intake_and_rsi.py': {
        'D:' + '/wrong.txt', 'C:' + r'\..\secrets.mp4', 'C:' + r'\\path',
        'D:' + r'\尚未挂载\镜头.mp4'},
    'Core/code/paoe/docs/CODEX-SELECTED-HOOK.md': {
        'C:' + '/Users/' + 'USER/.codex/hooks.json',
        'D:' + '/review/codex-selected', 'D:' + '/review/installation.selected.json',
        'D:' + '/review/codex-global', 'D:' + '/review/installation.global.json',
        'D:' + '/review/codex-selected/configuration'},
    'Core/code/paoe/docs/CONTENT-WATCH.md': {'C:' + '/path/installation.json'},
    'Core/code/paoe/docs/RUNTIME-INJECTION.md': {
        'C:' + '/path/to/product-authorized-extension/.runtime.json',
        'C:' + '/原目标的STOP路径', 'C:' + '/实际Python/python.exe',
        'C:' + '/本机私有目录/opencode-server-auth.json'},
    'Core/code/paoe/scripts/paos_cat_relay_windows.py': {
        'C:' + '/path', 'C:' + r'\Windows\System32\wsl.exe', 'C:' + r'\\path'},
    'Core/code/paoe/scripts/paos_library.py': {'C:' + '/...'},
    'Core/code/paoe/scripts/paos_workstation.py': {
        'C:' + '//...', 'C:' + '/…', 'C:' + r'\...'},
    'Core/code/paoe/scripts/tests/test_codex_session_start_guard.py': {
        'C:' + '/PAOS/receiver/runtime.json', 'C:' + '/Python/python.exe', 'C:' + r'\\PAOS\\receiver\\STOP'},
    'Core/code/paoe/scripts/tests/test_codex_windows_execution.py': {
        'C:' + '/Python/python.exe', 'C:' + '/private/runtime.json',
        'C:' + '/安装目录/paos', 'C:' + r'\\安装目录\\paos\\scripts\\runtime_injection.py'},
    'Core/code/paoe/scripts/tests/test_opencode_v2_injection.py': {
        'C:' + '/PAOS', 'C:' + '/Python/python.exe', 'C:' + '/private/opencode-auth.json',
        'C:' + '/work', 'C:' + '/工作区'},
    'Core/code/paoe/scripts/wakeup_native/workbuddy_extension/test.cjs': {
        'D:' + '/work/WorkBuddy/resources/app.asar.unpacked/main/preload/fork-preload.cjs'},
    'Core/tests/test_stage1_entry.py': {'C:' + '/Users/' + 'remo', '/home/' + 'remo'},
}


def webp_metadata(data: bytes) -> bytes:
    """WebP pixel streams can contain drive-like bytes. Keep the text-bearing chunks for review."""
    # The RIFF length excludes the first eight bytes. Odd chunks have one pad
    # byte. An unrecognized file gets the normal scan, whatever its extension.
    if data[:4] != b'RIFF' or data[8:12] != b'WEBP' or int.from_bytes(data[4:8], 'little') + 8 != len(data):
        return data
    chunks = []
    offset = 12
    while offset + 8 <= len(data):
        tag = data[offset:offset+4]
        size = int.from_bytes(data[offset+4:offset+8], 'little')
        start = offset + 8
        if tag not in (b'VP8 ', b'VP8L', b'ALPH'):
            chunks.append(data[start:start+size])
        offset = start + size + (size % 2)
    return b'\n'.join(chunks) if offset == len(data) else data


def png_metadata(data: bytes) -> bytes:
    """Keep ancillary data around PNG pixels, including text after the image."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return data
    chunks = []
    offset = 8
    # Each PNG chunk has a length, a type, the payload and four CRC bytes.
    # Only the payload length is counted. Compressed IDAT cannot be read as text.
    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset:offset+4], 'big')
        tag = data[offset+4:offset+8]
        start = offset + 8
        if tag != b'IDAT':
            chunks.append(data[start:start+size])
        offset = start + size + 4
        if tag == b'IEND':
            return b'\n'.join(chunks) if offset == len(data) else data
    return data


def scan_machine_paths(name: str, data: bytes) -> None:
    if name.lower().endswith('.webp'):
        data = webp_metadata(data)
    elif name.lower().endswith('.png'):
        data = png_metadata(data)
    text = data.decode('utf-8', errors='replace')
    pattern = r"(?<![\w])(?:[A-Za-z]:[\\/]+|/(?:home|Users)/)[^\s\"\x27`<>\[\](){},;|]+"
    found = {match.group() for match in re.finditer(pattern, text)}
    if found - EXAMPLE_PATHS.get(name, set()):
        raise ValueError(f'unreviewed absolute machine path: {name}')
    if name == 'PROJECTS.md' and re.search(
            r'\b[123]\d{3}-s\d+\b|\brooter-\d+\b|\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b', text, re.I):
        raise ValueError('PROJECTS must be a neutral public entry')


def category(name: str) -> str:
    if name.startswith('Core/'):
        return 'core-source'
    if name.startswith('Project-Template/'):
        return 'project-template'
    if name == 'rooter/README.md':
        return 'rooter-public'
    if name == 'PROJECTS.md':
        return 'neutral-project-entry'
    return 'system-source'


GEMINI_SOURCE = 'Core/code/paoe/adapters/gemini-desktop/'
GEMINI_HELPER = 'Core/code/paoe/scripts/runtime_transports/paoe-gemini.exe'


def compile_gemini(payload: dict[str, bytes]) -> bytes:
    """Build once from the selected Git tree. Neither ZIP may use a local prebuilt helper."""
    if GEMINI_HELPER in payload:
        raise ValueError('Do not commit paoe-gemini.exe. Build it from source.')
    # Never run a different build script supplied by --ref.
    recipe = GEMINI_SOURCE + 'build.cmd'
    if payload[recipe] != git('show', 'HEAD:' + recipe):
        raise ValueError('Check out the matching Gemini build recipe before packaging')
    locator = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft Visual Studio/Installer/vswhere.exe'
    vs = subprocess.check_output([str(locator), '-latest', '-products', '*', '-requires',
                                  'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
                                  '-property', 'installationPath', '-utf8'], encoding='utf-8-sig').strip()
    if not vs:
        raise ValueError('Install MSVC x64 build tools and Windows SDK to build the Windows package')
    with tempfile.TemporaryDirectory(prefix='paoe-gemini-') as tmp:
        root = Path(tmp)
        for name in ('main.cpp', 'build.cmd'):
            (root / name).write_bytes(payload[GEMINI_SOURCE + name])
        env = dict(os.environ, PAOE_VCVARS=str(Path(vs) / 'VC/Auxiliary/Build/vcvars64.bat'))
        # VsDevCmd starts a background shell in the build directory. It can outlive a
        # failed compilation and mask the compiler error with Windows sharing error 32.
        env['VSCMD_SKIP_SENDTELEMETRY'] = '1'
        (root / 'compile.cmd').write_bytes(
            b'@echo off\r\ncall "%PAOE_VCVARS%"\r\nif errorlevel 1 exit /b 1\r\ncall build.cmd\r\n')
        subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'compile.cmd'], cwd=root, env=env,
                       stdout=sys.stderr, check=True)
        return (root / 'paoe-gemini.exe').read_bytes()


def collect(ref: str):
    if git('status', '--porcelain=v1', '--untracked-files=all').strip():
        raise ValueError('release source checkout is dirty; preserve edits and commit before building')
    commit = git('rev-parse', '--verify', ref + '^{commit}').decode().strip()
    payload = {}
    modes = {}
    objects = []
    for row in git('ls-tree', '-r', '-z', commit).split(b'\0'):
        if not row:
            continue
        info, raw_name = row.split(b'\t', 1)
        mode, kind, oid = info.decode('ascii').split()
        name = raw_name.decode('utf-8')
        validate_path(name)
        if kind != 'blob' or mode not in {'100644', '100755'}:
            raise ValueError(f'ordinary files required; no submodule or symlink: {name}')
        objects.append(oid)
        modes[name] = int(mode, 8)
    # Read exactly the blobs of the requested tree in one Git process. Size
    # framing preserves binary files, empty files, and newlines in a filename.
    stream = BytesIO(subprocess.check_output(
        ['git','-C',str(ROOT),'cat-file','--batch'],
        input=('\n'.join(objects)+'\n').encode('ascii')))
    for name in modes:
        size = int(stream.readline().split()[2])
        payload[name] = stream.read(size)
        stream.read(1)  # Git writes one newline after each binary payload.
    required = {'paos.cmd', '记忆.md',
                'VERSION', 'SOURCE.lock.json', 'README.md', 'UPGRADE.md', 'HOME.md',
                'SYSTEM.md', 'PROJECTS.md', 'RESOURCES.md', 'MAINTENANCE.md',
                'rooter/README.md', 'Core/portable.py', 'Guide/README.md', 'release.py',
                'tests/test_system_release.py', 'tests/test_notice_wake_entries.py',
                'Project-Template/AGENTS.md', 'Project-Template/INDEX.md',
                'Project-Template/TEAM.md', 'Project-Template/Workstations/_workstation/ENTRY.md',
                'Project-Template/Workstations/_workstation/TODO.md'}
    # Build, activation and packaging share the desktop runtime list.
    board_root = 'Core/runtime/system-board/'
    names = payload[board_root + 'runtime.txt'].decode('utf-8').splitlines()
    required.update(board_root + name for name in names)
    required.update(board_root + name for name in ('README.md', 'desktop/index.html', 'desktop/boot.js'))
    if required - payload.keys():
        raise ValueError('missing release source: ' + ', '.join(sorted(required - payload.keys())))
    version = payload['VERSION'].decode('ascii').strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?', version):
        raise ValueError('invalid System VERSION')
    lock = json.loads(payload['SOURCE.lock.json'])
    if lock.get('schema') != 'paoe-system-source/v1':
        raise ValueError('invalid source lock schema')
    actual_core_tree = git('rev-parse', commit + ':Core').decode().strip()
    if version != lock.get('system_version'):
        raise ValueError('System version differs from the source lock')
    if actual_core_tree != lock['core_tree']:
        raise ValueError('Core tree differs from the frozen source lock')
    if GEMINI_HELPER in payload:
        raise ValueError('Do not embed the Gemini plugin in the main package')
    secret_patterns = [rb'sk-(?:proj|svcacct)-[A-Za-z0-9_-]{32,}', rb'gh[pousr]_[A-Za-z0-9]{30,}',
                       rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----']
    for name, data in payload.items():
        if any(re.search(pattern, data) for pattern in secret_patterns):
            raise ValueError(f'credential-shaped content requires review: {name}')
        scan_machine_paths(name, data)
    payload['BUILD.json'] = encoded({'schema': 'paoe-system-build/v1', 'version': version,
        'system_commit': commit, 'core_commit': lock['core_commit'], 'core_tree': actual_core_tree})
    modes['BUILD.json'] = 0o100644
    manifest = {'schema': 'paoe-system-files/v1', 'version': version, 'system_commit': commit,
        'files': [{'path': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
                   'category': category(name), 'mode': modes[name]}
                  for name, data in sorted(payload.items())]}
    payload['FILES.json'] = encoded(manifest)
    modes['FILES.json'] = 0o100644
    return version, payload, modes, manifest


def build(ref: str, output: Path) -> dict:
    version, payload, modes, manifest = collect(ref)
    output = output.resolve()
    if output.is_relative_to(ROOT):
        raise ValueError('release output must be outside the source checkout')
    output.mkdir(parents=True, exist_ok=True)
    target = output / f'PAOE-System-{version}.zip'
    digest = write_archive(target, payload, modes, prefix=f'PAOE-System-{version}/')
    (output / 'FILES.json').write_bytes(payload['FILES.json'])
    return {'archive': str(target), 'sha256': digest, 'files': len(manifest['files']),
            'system_commit': manifest['system_commit'], 'version': version}


def write_archive(target: Path, payload: dict, modes: dict, *, prefix: str = '') -> str:
    """Publish fixed bytes and checksum once. A version cannot silently change."""
    output = target.parent
    with tempfile.NamedTemporaryFile(dir=output, prefix='.system-release-', suffix='.tmp', delete=False) as stream:
        staged = Path(stream.name)
    try:
        # Stored ZIP avoids compressor-version differences; all other metadata is fixed.
        with zipfile.ZipFile(staged, 'w', compression=zipfile.ZIP_STORED) as archive:
            for name, data in sorted(payload.items()):
                info = zipfile.ZipInfo(prefix + name, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = modes.get(name, 0o100644) << 16
                info.compress_type = zipfile.ZIP_STORED
                archive.writestr(info, data)
        digest = hashlib.sha256(staged.read_bytes()).hexdigest()
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError('same version already has different archive bytes; do not overwrite a release')
        if not target.exists():
            staged.replace(target)
        (output / (target.name + '.sha256')).write_text(digest + '  ' + target.name + '\n', encoding='ascii')
        return digest
    finally:
        staged.unlink(missing_ok=True)


def verify(path: Path) -> dict:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or archive.testzip() is not None:
            raise ValueError('duplicate or corrupt archive member')
        roots = {name.split('/', 1)[0] for name in names}
        if len(roots) != 1:
            raise ValueError('archive must contain one System root')
        prefix = next(iter(roots)) + '/'
        manifest = json.loads(archive.read(prefix + 'FILES.json'))
        if manifest.get('schema') != 'paoe-system-files/v1':
            raise ValueError('invalid file manifest')
        listed = [item['path'] for item in manifest['files']]
        if len(listed) != len(set(listed)):
            raise ValueError('duplicate manifest path')
        if prefix != f"PAOE-System-{manifest['version']}/":
            raise ValueError('archive root differs from its version')
        expected = {prefix + name for name in listed} | {prefix + 'FILES.json'}
        if set(names) != expected:
            raise ValueError('archive file set differs from manifest')
        for item in manifest['files']:
            validate_path(item['path'])
            data = archive.read(prefix + item['path'])
            scan_machine_paths(item['path'], data)
            if len(data) != item['size'] or hashlib.sha256(data).hexdigest() != item['sha256']:
                raise ValueError('file checksum mismatch: ' + item['path'])
        build_info = json.loads(archive.read(prefix + 'BUILD.json'))
        lock = json.loads(archive.read(prefix + 'SOURCE.lock.json'))
        version = archive.read(prefix + 'VERSION').decode('ascii').strip()
        if (build_info['system_commit'] != manifest['system_commit']
                or build_info['version'] != manifest['version']
                or version != manifest['version'] or version != lock['system_version']
                or any(build_info[key] != lock[key] for key in ('core_commit', 'core_tree'))):
            raise ValueError('build identity differs from manifest/source lock')
    return {'ok': True, 'files': len(manifest['files']), 'version': manifest['version'],
            'system_commit': manifest['system_commit'], 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def build_gemini(ref, output):
    """Produce an optional native plugin without changing either main package."""
    commit = git('rev-parse', '--verify', ref + '^{commit}').decode().strip()
    source = {GEMINI_SOURCE + name: git('show', commit + ':' + GEMINI_SOURCE + name)
              for name in ('build.cmd', 'main.cpp')}
    binary = compile_gemini(source)
    output.mkdir(parents=True, exist_ok=True)
    archive = output / ('gemini-desktop-' + commit[:12] + '.zip')
    name = 'gemini-desktop/paoe-gemini.exe'
    write_archive(archive, {name: binary}, {name: 0o100755})
    return {'archive': str(archive), 'commit': commit}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('build'); create.add_argument('--ref', required=True)
    create.add_argument('--output', type=Path, required=True)
    plugin = commands.add_parser('build-gemini')
    plugin.add_argument('--ref', required=True)
    plugin.add_argument('--output', type=Path, required=True)
    check = commands.add_parser('verify'); check.add_argument('archive', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'build-gemini':
            result = build_gemini(args.ref, args.output)
        else:
            result = build(args.ref, args.output) if args.command == 'build' else verify(args.archive)
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f'release_error: {exc}', file=sys.stderr); return 2


if __name__ == '__main__':
    raise SystemExit(main())
