"""Build the Windows desktop and optional Clipper from one verified commit."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
import zipfile

import io
import urllib.request
import release

ROOT = 'PAOE-Desktop/'
CLIPPER = 'PAOE-Clipper-Extension/'
ENTRIES = ('PAOE.vbs', 'PAOE.cmd', 'PAOE-Live.vbs', 'PAOE-Live.cmd', 'PAOE-Intake.cmd',
           'PAOE-Preview-Live-ReadOnly.cmd', 'README.md')
APP_FILES = ('paoe_launcher.py', 'desktop_window.py', 'paoe.ico')
SERVER = 'paoe-core/Core/code/paoe/scripts/paos_desktop_server.py'


def write_desktop(target: Path, files: dict[str, bytes], *, root: str = ROOT) -> None:
    """Compress a portable folder with fixed metadata. Never replace a release."""
    with TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        with zipfile.ZipFile(staged, 'w') as out:
            for name, data in sorted(files.items()):
                release.validate_path(name)
                entry = zipfile.ZipInfo(root + name, (1980, 1, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                out.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        digest = hashlib.sha256(staged.read_bytes()).hexdigest()
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError('same version already has different bytes: ' + target.name)
        else:
            staged.rename(target)
        target.with_suffix('.zip.sha256').write_text(digest + '  ' + target.name + '\n', encoding='ascii')


def source_folders(source: zipfile.ZipFile, prefix: str) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """Use only the committed source. Each desktop add-on owns its whole folder.

    A plugin may have supporting modules in addition to its declared entry.
    The browser add-on is installed separately, never by launching the app.
    """
    files = {name: source.read(prefix + 'Core/desktop/' + name) for name in ENTRIES}
    files.update({'app/' + name: source.read(prefix + 'Core/desktop/' + name) for name in APP_FILES})
    clipper = {}
    extension = 'Core/extension/paoe-clipper/'
    members = set(source.namelist())
    for member in source.namelist():
        path = member.removeprefix(prefix)
        if not path.startswith(('plugins/', extension)):
            continue
        relative = PurePosixPath(path)
        if relative.name in {'data.json', 'installation.json', 'preferences.json'}:
            raise ValueError('Plugin preferences belong in a user profile: ' + path)
        if path.startswith(extension):
            clipper[path.removeprefix(extension)] = source.read(member)
        elif len(relative.parts) >= 3 and prefix + 'plugins/' + relative.parts[1] + '/plugin.json' in members:
            files[path] = source.read(member)
    if 'manifest.json' not in clipper:
        raise ValueError('Missing browser extension manifest')
    return files, clipper


SERVICES = ('paoe-mint', 'paoe-cat', 'system-board', 'paoe-dot')
PYTHON_URL = 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip'
PYTHON_SHA256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
CORE_FILES = {'CAT/README.md', 'rooter/README.md', '.paoe-system-vault', 'VERSION',
              'LICENSE',
              'Learning/ROADMAP.md', 'Learning/GLOSSARY.md'}
CORE_TREES = ('Core/code/paoe/scripts/', 'Core/code/paoe/adapters/', 'Core/code/paoe/docs/',
              'Guide/', 'Project-Template/')


def embedded_python(raw: bytes) -> dict[str, bytes]:
    """Keep the complete licensed runtime. Add only the shared CLI import path."""
    if hashlib.sha256(raw).hexdigest() != PYTHON_SHA256:
        raise ValueError('Expected the unmodified official Windows x64 ZIP from ' + PYTHON_URL)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files['python314._pth'] += b'../Core/code/paoe/scripts\r\n'
    return files


# Build and repository checks rely on the test tree shipped only with the source.
SOURCE_ONLY = {'Core/code/paoe/scripts/' + item for item in
               ('check_architecture.py', 'release_check.py', 'verify.ps1', 'verify.py')}


def runtime_file(name: str) -> bool:
    if name in SOURCE_ONLY:
        return False
    path = PurePosixPath(name)
    return (not {'test', 'tests', '.pytest_cache', '__pycache__', 'node_modules'}.intersection(path.parts)
            and path.stem != 'test' and '.test.' not in path.name and path.name != '.gitignore'
            and not path.name.startswith('test_')
            and path.suffix.lower() not in {'.pyc', '.pyo', '.sqlite', '.sqlite3', '.db', '.log', '.key', '.pem'})


def runtime_files(source: dict[str, bytes], python: dict[str, bytes]) -> dict[str, bytes]:
    """Use each service's runtime list. Do not include its build tree or a second inventory."""
    files = {}

    def add(name, data):
        release.validate_path(name)
        if name in files:
            raise ValueError('duplicate component file: ' + name)
        files[name] = data

    for component in SERVICES:
        root = 'Core/runtime/' + component + '/'
        names = source[root + 'runtime.txt'].decode('utf-8-sig').splitlines()
        for line in names:
            name = line.strip()
            if not name or name.startswith('#'):
                continue
            if (PurePosixPath(name).as_posix() != name or ':' in name or name.startswith('/')
                    or not runtime_file(name)):
                raise ValueError('invalid runtime file: ' + name)
            release.validate_path(root + name)
            add(component + '/' + name, source[root + name])
    for name in CORE_FILES:
        add('paoe-core/' + name, source[name])
    for name, data in source.items():
        if ('/' not in name and name.endswith('.md')) or (name.startswith(CORE_TREES) and runtime_file(name)):
            add('paoe-core/' + name, data)
    for name, data in python.items():
        add('paoe-core/python/' + name, data)
    if len({name.casefold() for name in files}) != len(files):
        raise ValueError('component file names collide on Windows')
    return files


def python_files(python_zip: Path | None) -> dict[str, bytes]:
    """Use the same pinned bytes for local builds and CI."""
    if python_zip is not None:
        return embedded_python(python_zip.read_bytes())
    with urllib.request.urlopen(PYTHON_URL, timeout=90) as response:
        return embedded_python(response.read())


def desktop_files(source, prefix, python):
    files, clipper = source_folders(source, prefix)
    payload = {name.removeprefix(prefix): source.read(name) for name in source.namelist()}
    runtime = runtime_files(payload, python)
    for name in (SERVER, 'system-board/desktop/index.html', 'paoe-core/python/pythonw.exe',
                 'paoe-cat/service.py', 'paoe-mint/service.py', 'paoe-dot/service.py'):
        if name not in runtime:
            raise ValueError('Incomplete standalone runtime: ' + name)
    files.update({'app/' + name: data for name, data in runtime.items()})
    return files, clipper


def build(system: Path, commit: str, python_zip: Path | None) -> tuple[Path, Path]:
    """Build the desktop and Clipper directly from the verified source archive."""
    info = release.verify(system)
    if info['system_commit'] != commit:
        raise ValueError('System ZIP differs from requested commit')
    version = info['version']
    with zipfile.ZipFile(system) as source:
        files, clipper = desktop_files(source, f'PAOE-System-{version}/', python_files(python_zip))
    target = system.with_name(f'PAOE-Desktop-{version}-windows-x64.zip')
    write_desktop(target, files)
    extension = system.with_name(f'PAOE-Clipper-{version}.zip')
    write_desktop(extension, clipper, root=CLIPPER)
    return target, extension


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('system', type=Path)
    parser.add_argument('--commit', required=True)
    runtime = parser.add_mutually_exclusive_group(required=True)
    runtime.add_argument('--python-zip', type=Path, help='Pinned Windows x64 embedded Python archive')
    runtime.add_argument('--download-python', action='store_true', help='Download once from python.org')
    args = parser.parse_args()
    for product in build(args.system, args.commit, args.python_zip):
        print(product)
