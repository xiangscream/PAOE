"""Build both Windows editions and the optional browser companion.

Obsidian's runtime inventories already select the engine, board and Python.
Use those exact bytes for the standalone app. Desktop extensions sit beside
the engine, never inside it. No local installation enters the release.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
import zipfile

import obsidian_release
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


def build(system: Path, commit: str, python_zip: Path | None) -> tuple[Path, Path, Path]:
    """The companion builder verifies the System manifest, commit and python.org digest."""
    plugins = obsidian_release.build(system, commit, python_zip)
    version = system.stem.removeprefix('PAOE-System-')
    with zipfile.ZipFile(system) as source:
        files, clipper = source_folders(source, system.stem + '/')
    with zipfile.ZipFile(plugins) as archive:
        for required in (SERVER, 'system-board/desktop/index.html', 'paoe-core/python/pythonw.exe'):
            if required not in archive.namelist():
                raise ValueError('Incomplete standalone runtime: ' + required)
        files.update({'app/' + member: archive.read(member) for member in archive.namelist()})
    target = system.with_name(f'PAOE-Desktop-{version}-windows-x64.zip')
    write_desktop(target, files)
    extension = system.with_name(f'PAOE-Clipper-{version}.zip')
    write_desktop(extension, clipper, root=CLIPPER)
    return target, plugins, extension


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
