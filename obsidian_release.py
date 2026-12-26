"""Build the five desktop plugins from the verified System archive.

The local Python ZIP and the CI download must match the same official bytes.
Only build machines need a system Python. No plugin reads from the checkout.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import urllib.request
import zipfile

import release

PLUGINS = ('paoe-core', 'paoe-mint', 'paoe-cat', 'system-board', 'paoe-dot')
PYTHON_URL = 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip'
PYTHON_SHA256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
CORE_FILES = {'CAT/README.md', 'rooter/README.md', '.paoe-system-vault', 'VERSION',
              'Core/obsidian/memory/总览.base', 'LICENSE',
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


def plugin_files(source: dict[str, bytes], python: dict[str, bytes]) -> dict[str, bytes]:
    """Use each plugin's runtime list. Do not include its build tree or a second inventory."""
    files = {}

    def add(name, data):
        release.validate_path(name)
        if name in files:
            raise ValueError('duplicate plugin file: ' + name)
        files[name] = data

    for plugin in PLUGINS:
        root = 'Core/obsidian/' + plugin + '/'
        names = source[root + 'runtime.txt'].decode('utf-8-sig').splitlines()
        for line in names:
            name = line.strip()
            if not name or name.startswith('#'):
                continue
            if (PurePosixPath(name).as_posix() != name or ':' in name or name.startswith('/')
                    or not runtime_file(name)):
                raise ValueError('invalid runtime file: ' + name)
            release.validate_path(root + name)
            add(plugin + '/' + name, source[root + name])
        manifest = json.loads(files[plugin + '/manifest.json'])
        if manifest.get('id') != plugin or not manifest.get('version') or not files[plugin + '/main.js'].strip():
            raise ValueError('invalid plugin entry: ' + plugin)

    for name in CORE_FILES:
        add('paoe-core/' + name, source[name])
    for name, data in source.items():
        if ('/' not in name and name.endswith('.md')) or (name.startswith(CORE_TREES) and runtime_file(name)):
            add('paoe-core/' + name, data)
    for name, data in python.items():
        add('paoe-core/python/' + name, data)
    if len({name.casefold() for name in files}) != len(files):
        raise ValueError('plugin file names collide on Windows')
    return files


def build(system: Path, commit: str, python_zip: Path | None) -> Path:
    info = release.verify(system)
    if info['system_commit'] != commit:
        raise ValueError('System ZIP differs from requested commit')
    version = info['version']
    prefix = f'PAOE-System-{version}/'
    with zipfile.ZipFile(system) as archive:
        source = {name.removeprefix(prefix): archive.read(name) for name in archive.namelist()}
    if python_zip:
        raw = python_zip.read_bytes()
    else:
        with urllib.request.urlopen(PYTHON_URL, timeout=90) as response:
            raw = response.read()
    payload = plugin_files(source, embedded_python(raw))
    target = system.with_name(f'PAOE-Obsidian-{version}-windows-x64.zip')
    release.write_archive(target, payload, {})
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('system', type=Path)
    parser.add_argument('--commit', required=True)
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument('--python-zip', type=Path, help='Original python.org Windows embedded ZIP')
    origin.add_argument('--download-python', action='store_true', help='Fetch the pinned official archive')
    args = parser.parse_args()
    print(build(args.system, args.commit, args.python_zip))
