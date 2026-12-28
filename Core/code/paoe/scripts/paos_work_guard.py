"""Single-file optimistic edits for registered Works originals.

The desktop and CLI use the same short OS mutex as appenders. The optional
pre-write hook can reject a blind replacement, but cannot serialize an
unrelated editor after it has returned. Use work save for a guarded write.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import unquote, urlsplit

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from paos_installation import InstallationProblem, effective_data_root, load_installation_descriptor, resolve_installation_path
from paos_local_writer import edit_file
from paos_registry import ProjectRegistry, RegistryProblem
from paos_todo_format import TodoProblem, split_present


def work_file(installation: Path, pid: str, ref: str) -> Path:
    """Accept one existing editable original. Never follow a redirect or an alternate stream."""
    explicit, address = split_present(ref)
    if address.scheme == 'https':
        raise ValueError('只能保存已登记项目内的 Works 原件')
    root = Path(ProjectRegistry(installation).read_record(explicit or pid)['root_path'])
    path = root / address.path
    parts = Path(address.path).parts
    if (len(parts) < 2 or parts[0] != 'Works' or any(':' in p or p.startswith('.') or p.endswith((' ', '.')) for p in parts)
            or path.suffix.lower() not in {'.md', '.txt'} or path.resolve() != path.absolute()):
        raise ValueError('只能保存 Works 里的 Markdown 或纯文本原件')
    if not path.is_file():
        raise FileNotFoundError(f'原件已移走或不存在：{ref}')
    return path


def snapshot(path: Path) -> dict:
    """Hash and decode the very same open file, even if its pathname is replaced."""
    with path.open('rb') as f:
        raw = f.read()
        stat = os.fstat(f.fileno())
    return dict(text=raw.decode('utf-8-sig'), sha256=hashlib.sha256(raw).hexdigest(),
                mtime_ns=stat.st_mtime_ns, version=f'{stat.st_mtime_ns}-{len(raw)}',
                bom=raw.startswith(b'\xef\xbb\xbf'))


def save(installation: Path, pid: str, ref: str, content: str, base_sha256: str) -> dict:
    """Replace only an unchanged original. Never create a missing file or merge drafts."""
    if not isinstance(content, str) or not isinstance(base_sha256, str) or not base_sha256:
        raise ValueError('请提交原稿内容和打开时的 base_sha256')
    path = work_file(installation, pid, ref)
    with edit_file(path):
        current = snapshot(path)
        if current['sha256'] != base_sha256:
            return dict(ok=False, error='conflict', current_sha256=current['sha256'],
                        current_text=current['text'])
        # Textareas send LF. Keep a CRLF author's convention and UTF-8 signature.
        if '\r\n' in current['text'] and '\n' not in current['text'].replace('\r\n', ''):
            content = content.replace('\r\n', '\n').replace('\n', '\r\n')
        raw = content.encode('utf-8-sig' if current['bom'] else 'utf-8')
        digest = hashlib.sha256(raw).hexdigest()
        if digest == base_sha256:
            return dict(ok=True, sha256=digest, mtime_ns=current['mtime_ns'], version=current['version'])
        fd, name = tempfile.mkstemp(dir=path.parent, prefix='.paoe-', suffix='.tmp')
        stage = Path(name)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
            # A plain editor may have changed the file during staging.
            latest = snapshot(path)
            if latest['sha256'] != base_sha256:
                return dict(ok=False, error='conflict', current_sha256=latest['sha256'],
                            current_text=latest['text'])
            os.replace(stage, path)
        finally:
            stage.unlink(missing_ok=True)
        stamp = path.stat().st_mtime_ns
        return dict(ok=True, sha256=digest, mtime_ns=stamp, version=f'{stamp}-{len(raw)}')


def references(path: Path, pid: str, roots: dict, home: Path, present: str, links) -> bool:
    """Compare actual paths, not filenames or prose mentioning a colleague."""
    if present:
        explicit, address = split_present(present)
        project = roots.get(explicit or pid)
        if project and address.scheme != 'https' and project / address.path == path:
            return True
    for link in links:
        name = unquote(link.partition('#')[0])
        if name.startswith('project:'):
            target, _, relative = name[8:].partition('/')
            if target in roots and roots[target] / relative == path:
                return True
            continue
        if name.startswith('file:'):
            name = urlsplit(name).path
            if os.name == 'nt':
                name = name.lstrip('/')
        base = home if name.startswith(('./', '../')) else roots.get(pid, home)
        if Path(os.path.abspath(base / name)) == path:
            return True
    return False


def collaborators(installation: Path, path: Path, owner: str = '') -> list[str]:
    """Read only active registered Home TODOs. An allow decision is never a lock."""
    from paos_agent_numbers import load_numbers, resolve_numbers_path
    from paos_contact import load_native_targets
    from paos_content import read_changes_db
    from paos_note import ENTRY, intent_link
    from paos_presence import session_states
    from paos_todo_format import read_todo

    cfg = load_installation_descriptor(installation)
    data = effective_data_root(cfg)
    numbers = load_numbers(resolve_numbers_path(None, installation, cfg))
    targets = load_native_targets(data, installation_path=installation) or {}
    roots, homes = {}, {}
    registry = ProjectRegistry(installation)
    for file in (data / 'project-registry/projects').glob('*.json'):
        if not file.stem.isdigit():
            continue
        project = registry.read_record(file.stem)
        root = roots[file.stem] = Path(project['root_path'])
        for who in project['homes']:
            homes[who] = (file.stem, root / 'Workstations' / who)
    if cfg.get('rooter_home'):
        homes['rooter-001'] = ('', Path(cfg['rooter_home']))
    sessions = {who: (targets.get(who) or targets.get(numbers.get(who)) or {}).get('session_id')
                for who in homes}
    with read_changes_db(data) as db:
        states = session_states(db, sessions)
    result = set()
    for who, state in states.items():
        staff = numbers.get(who, who)
        if state != 'active' or owner in {who, staff}:
            continue
        pid, home = homes[who]
        for task in read_todo(home / 'TODO.md')['tasks']:
            if task['state'] in ('done', 'cancelled'):
                continue
            match = intent_link(ENTRY.split(task['body'], maxsplit=1)[0])
            links = [match[1] or match[2]] if match else []
            if references(path, pid, roots, home, task['present'], links):
                result.add(staff)
                break
    return sorted(result)


def check(installation: Path, pid: str, ref: str, base_sha256: str = '', owner: str = '') -> dict:
    """Return a usable base for a deliberate save; warn before an unversioned overwrite."""
    path = work_file(installation, pid, ref)
    current = snapshot(path)
    others = collaborators(installation, path, owner)
    reason = ''
    if base_sha256 and base_sha256 != current['sha256']:
        reason = 'conflict'
    elif others and not base_sha256:
        reason = 'active_collaborators'
    return dict(ok=not reason, error=reason, sha256=current['sha256'],
                mtime_ns=current['mtime_ns'], active_collaborators=others)


def add_parser(sub):
    group = sub.add_parser('work', help='核对和保存 Works 原件').add_subparsers(
        dest='work_command', required=True)
    for name in ('check', 'save'):
        cmd = group.add_parser(name)
        cmd.add_argument('project_id')
        cmd.add_argument('ref', help='项目内路径，如 Works/说明.md')
        cmd.add_argument('--base-sha256', required=name == 'save', default='')
        if name == 'save':
            cmd.add_argument('--content', required=True, help='正文、@文件或 -（从标准输入读取）')
        else:
            cmd.add_argument('--home', default='', help='本人，协作者名单排除该工位')


def execute(args, installation):
    if args.work_command == 'check':
        return check(installation, args.project_id, args.ref, args.base_sha256, args.home)
    from paos_cli_io import todo_text_arg
    return save(installation, args.project_id, args.ref, todo_text_arg(args.content, 'content'), args.base_sha256)


def before_write(installation: Path, request: dict) -> dict:
    """Opt-in structured hook. Ignore appends and paths outside registered Works.

    Hosts pass {path, operation, home?, base_sha256?} or {pid, ref, ...}.
    Never interpret commands, run the requested tool or write the original.
    """
    if request.get('operation') == 'append':
        return dict(ok=True)
    pid, ref = request.get('pid'), request.get('ref')
    if not ref:
        location = request.get('path') or request.get('tool_input', {}).get('file_path')
        if not location:
            return dict(ok=True)
        # Hosts can send a project-relative path and an explicit working
        # directory. Resolve '..' before matching the registered Works root.
        file = Path(os.path.abspath(Path(request.get('cwd') or os.getcwd()) / location))
        if file.suffix.lower() not in {'.md', '.txt'}:
            return dict(ok=True)
        data = effective_data_root(load_installation_descriptor(installation))
        registry = ProjectRegistry(installation)
        for row in (data / 'project-registry/projects').glob('*.json'):
            if not row.stem.isdigit():
                continue
            root = Path(registry.read_record(row.stem)['root_path'])
            if file.is_relative_to(root / 'Works'):
                from urllib.parse import quote
                pid, ref = row.stem, quote(file.relative_to(root).as_posix())
                break
        else:
            return dict(ok=True)
    return check(installation, pid, ref, request.get('base_sha256', ''), request.get('home', ''))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installation-file')
    args = parser.parse_args()
    try:
        result = before_write(resolve_installation_path(args.installation_file), json.load(sys.stdin.buffer))
    except (OSError, ValueError, RegistryProblem, InstallationProblem, TodoProblem) as exc:
        result = dict(ok=False, error=str(exc))
    if not result['ok']:
        result.update(decision='block', reason='请先对照最新原稿和活跃协作者，再按原版本保存。')
        print(result['reason'], file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result['ok'] else 2)
