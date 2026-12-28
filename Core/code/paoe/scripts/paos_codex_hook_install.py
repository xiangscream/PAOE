"""Prepare, apply and restore an exact-session Hook configuration; never set trust."""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib


ROUTER = Path(__file__).with_name('paos_codex_selected_hook.py').resolve()
OLD = re.compile(r'^(?:"([^"]+)"|(\S+)) -X utf8 -B (?:"([^"]+[\\/]codex_receiver_session_start\.py)"|(\S+[\\/]codex_receiver_session_start\.py))$')


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf8')


def selected_groups(sessions, installation, cat_url, router=ROUTER, *, legacy_stop=False, python=sys.executable):
    if not sessions or any(not re.fullmatch(r'[A-Za-z0-9_-]+', s) for s in sessions) or len(set(sessions)) != len(sessions):
        raise ValueError('Provide distinct exact native session IDs')
    args = [python, '-X', 'utf8', '-B', str(router),
            '--installation-file', str(installation)]
    for session in sessions:
        args.extend(['--session', session])
    if cat_url:
        args.extend(['--cat-url', cat_url])
    groups = {}
    events = ('SessionStart', 'UserPromptSubmit', 'Stop') if legacy_stop else ('SessionStart', 'UserPromptSubmit')
    for event in events:
        handler = dict(type='command', command=subprocess.list2cmdline(args), timeout=30)
        if event != 'Stop':
            handler['additionalContextLimit'] = 0
        group = {'hooks': [handler]}
        if event == 'SessionStart':
            group['matcher'] = '^(startup|resume|compact)$'
        groups[event] = group
    return groups


def packet_source(plan, original):
    """A missing hooks.json and an existing empty object have distinct rollbacks."""
    if plan.get('created_file'):
        if original != b'null\n':
            raise ValueError('Unexpected first-install backup')
        return {}
    return json.loads(original)


def previous_slots(packet):
    """Identify only the definitions produced by a retained installation packet."""
    packet = Path(packet)
    plan = json.loads((packet / 'plan.json').read_bytes())
    if plan.get('schema') != 'paoe-codex-selected-install/v1':
        raise ValueError('Unknown previous installation packet')
    original = packet_source(plan, (packet / 'original.json').read_bytes())
    installed = json.loads((packet / 'candidate.json').read_bytes())
    slots = plan.get('managed_slots')
    events = slots.keys() if slots is not None else ('SessionStart', 'UserPromptSubmit', 'Stop')
    # Older packets predate the python field. Their saved command supplies the
    # executable; reconstruction below still checks the whole saved definition.
    python = plan.get('python')
    if not python:
        index = slots['SessionStart'] if slots is not None else len(original['hooks']['SessionStart'])
        command = installed['hooks']['SessionStart'][index]['hooks'][0]['command']
        executable = re.match(r'^(?:"([^"]+)"|(\S+)) -X utf8 -B ', command)
        if not executable:
            raise ValueError('Previous packet has invalid Python command')
        python = executable.group(1) or executable.group(2)
    expected = selected_groups(plan['sessions'], plan['installation_file'], plan['cat_url'], plan['router'],
                               legacy_stop='Stop' in events, python=python)
    if slots is None:  # Existing 2cf6327 packet appended one group to each event.
        slots = {event: len(original['hooks'].get(event, [])) for event in expected}
    if set(slots) != set(expected) or any(type(i) is not int or i < 0 for i in slots.values()):
        raise ValueError('Previous packet has invalid managed definition positions')
    if plan.get('upgrade_from'):
        rebuilt = build(original, plan['sessions'], plan['installation_file'], plan['cat_url'],
                        upgrade_from=plan['upgrade_from'], router=plan['router'],
                        python=python, legacy_stop='Stop' in events)
        if rebuilt != installed:
            raise ValueError('Previous candidate differs from its recorded selection')
        return slots, expected
    rebuilt = copy.deepcopy(original)
    rebuilt.setdefault("hooks", {})
    for event, group in expected.items():
        groups = rebuilt['hooks'].setdefault(event, [])
        index = slots[event]
        if index == len(groups):
            groups.append(group)
        elif index < len(groups):
            groups[index] = group
        else:
            raise ValueError('Previous packet has invalid definition position')
    if rebuilt != installed:
        raise ValueError('Previous candidate differs from its recorded selection')
    return slots, expected


def build(original, sessions, installation, cat_url=None, *, upgrade_from=None,
          first_install=False, router=ROUTER, python=sys.executable, legacy_stop=False):
    new_groups = selected_groups(sessions, installation, cat_url, router, python=python,
                                 legacy_stop=legacy_stop)
    if not isinstance(original, dict):
        raise ValueError('Expected hooks.json object')
    candidate = copy.deepcopy(original)
    if first_install:
        if upgrade_from:
            raise ValueError('First install and upgrade are separate operations')
        candidate.setdefault('hooks', {})
    hooks = candidate.get('hooks')
    if not isinstance(hooks, dict):
        raise ValueError('Expected hooks.json object')
    slots = {}
    if upgrade_from:
        slots, previous = previous_slots(upgrade_from)
        for event, index in slots.items():
            groups = hooks.get(event, [])
            if event == 'Stop' and previous[event] not in groups:
                # The installation owner may already have removed the old Stop.
                # Unknown or modified PAOE handlers are still rejected below.
                continue
            if index >= len(groups) or groups[index] != previous[event]:
                raise ValueError(f'Installed PAOE definition conflict: {event}:{index}')
            if event == 'Stop' and not legacy_stop:
                groups.pop(index)  # Remove only the previously recorded PAOE handler.
            else:
                groups[index] = {'hooks': []}
    found = {}
    for event, groups in hooks.items():
        for group in groups:
            for handler in group['hooks']:
                command = handler.get('command', '')
                commands = '\n'.join(str(handler.get(k, '')) for k in ('command', 'commandWindows', 'command_windows'))
                if 'paos_codex_hook.py' in commands or 'paos_codex_selected_hook.py' in commands:
                    raise ValueError('Existing new adapter conflicts with selected installation')
                if 'codex_receiver_session_start.py' not in commands:
                    continue
                match = OLD.fullmatch(command)
                if (not match or handler.get('type') != 'command' or handler.get('async', False)
                        or 'commandWindows' in handler or 'command_windows' in handler):
                    raise ValueError('Original receiver command/handler differs from supported contract')
                if event not in ('SessionStart', 'UserPromptSubmit') or event in found:
                    raise ValueError('Expected exactly one original receiver in each original event')
                if event == 'SessionStart' and group.get('matcher') != '^(startup|resume)$':
                    raise ValueError('Original SessionStart matcher differs')
                if event == 'UserPromptSubmit' and group.get('matcher'):
                    raise ValueError('Original UserPromptSubmit matcher differs')
                quoted_python, plain_python, quoted_script, plain_script = match.groups()
                python, script = quoted_python or plain_python, quoted_script or plain_script
                if not Path(python).is_file() or not Path(script).is_file():
                    raise ValueError('Original receiver executable/script unavailable')
                found[event] = (python, script)
    # Upgrades have already verified the exact selected slots. A first install
    # must not silently append a second receiver over a legacy configuration.
    if first_install and found:
        raise ValueError('Original PAOE receivers exist; omit --first-install')
    if not first_install and not upgrade_from and not found:
        raise ValueError('No previous receiver. Use --first-install for an explicit new setup')
    if found and set(found) != {'SessionStart', 'UserPromptSubmit'}:
        raise ValueError('Both original receiver handlers must exist exactly once')
    for event, group in new_groups.items():
        if event in slots:
            hooks[event][slots[event]] = group
        else:
            hooks.setdefault(event, []).append(group)
    return candidate


def check_inline_conflict(hooks_file):
    toml = hooks_file.with_name('config.toml')
    if toml.exists():
        inline = tomllib.loads(toml.read_text(encoding='utf8')).get('hooks', {})
        inline.pop('state', None)  # Trust records are not executable hook registrations.
        if any(name in json.dumps(inline) for name in
               ('codex_receiver_session_start.py', 'paos_codex_hook.py', 'paos_codex_selected_hook.py')):
            raise ValueError('Duplicate PAOE hooks in sibling config.toml; resolve source conflict first')


def check_selected_source(installation):
    """Reconnecting the vault may have moved the executable since prepare."""
    source = Path(json.loads(installation.read_bytes())['source_root'])
    if (source / 'scripts' / ROUTER.name).resolve() != ROUTER:
        raise ValueError('Run the installer from the currently connected source_root')
    plugin = source.parent.parent.parent
    if plugin.name == 'paoe-core' and (plugin / 'python/python.exe').resolve() != Path(sys.executable).resolve():
        raise ValueError('Use the connected plugin Python')


def prepare(hooks_file, packet, sessions, installation, cat_url=None, *, upgrade_from=None, first_install=False):
    hooks_file, packet = Path(hooks_file).absolute(), Path(packet).resolve()
    if hooks_file.is_symlink() or not hooks_file.parent.is_dir():
        raise ValueError('Choose hooks.json in an existing Codex configuration directory')
    installation = Path(installation).resolve()
    if not installation.is_file():
        raise ValueError('Explicit selected installation is missing')
    check_selected_source(installation)
    check_inline_conflict(hooks_file)
    created_file = first_install and not hooks_file.exists()
    original = b'null\n' if created_file else hooks_file.read_bytes()
    source = {} if created_file else json.loads(original)
    upgrade_from = str(Path(upgrade_from).resolve()) if upgrade_from else None
    candidate = build(source, sessions, installation, cat_url, upgrade_from=upgrade_from, first_install=first_install)
    slots = ({event: index for event, index in previous_slots(upgrade_from)[0].items() if event != 'Stop'} if upgrade_from else
             {event: len(source.get('hooks', {}).get(event, []))
              for event in ('SessionStart', 'UserPromptSubmit')})
    packet.mkdir(parents=True, exist_ok=False)
    (packet / 'original.json').write_bytes(original)
    (packet / 'candidate.json').write_bytes(encode(candidate))
    (packet / 'plan.json').write_bytes(encode(dict(schema='paoe-codex-selected-install/v1',
        hooks_file=str(hooks_file), sessions=sessions, installation_file=str(installation),
        first_install=first_install, created_file=created_file, python=sys.executable,
        cat_url=cat_url, router=str(ROUTER), upgrade_from=upgrade_from, managed_slots=slots)))
    return {'ok': True, 'packet': str(packet), 'action': 'prepared', 'trust_review_required': True}


def replace_checked(path, expected, replacement):
    if path.is_symlink():
        raise ValueError('Hook configuration conflict: symbolic link')
    if expected is not None and (not path.is_file() or path.read_bytes() != expected):
        raise ValueError('Hook configuration conflict; current bytes differ, no write')
    if replacement is None:
        path.unlink()  # Only the unchanged file created by this packet.
        return
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(replacement)
        if expected is None:
            # Atomic create-only publication. Never replace a concurrently created file.
            try:
                os.link(temporary, path)
            except FileExistsError as exc:
                raise ValueError('Hook configuration conflict: file appeared') from exc
            return
        if path.read_bytes() != expected:
            raise ValueError('Hook configuration changed before replacement, no write')
        os.replace(temporary, path)
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()


def apply(packet, *, restore=False):
    packet = Path(packet)
    plan = json.loads((packet / 'plan.json').read_bytes())
    if plan.get('schema') != 'paoe-codex-selected-install/v1':
        raise ValueError('Unknown installation packet')
    original, candidate = (packet / 'original.json').read_bytes(), (packet / 'candidate.json').read_bytes()
    source = packet_source(plan, original)
    # Ensure the reviewable candidate still matches the recorded selection and originals.
    if not restore:
        check_inline_conflict(Path(plan['hooks_file']))
        if not Path(plan['installation_file']).is_file():
            raise ValueError('Selected installation disappeared')
        check_selected_source(Path(plan["installation_file"]))
        rebuilt = build(source, plan['sessions'], plan['installation_file'], plan['cat_url'],
                        upgrade_from=plan.get('upgrade_from'), first_install=plan.get('first_install', False))
        if json.loads(candidate) != rebuilt or plan['router'] != str(ROUTER):
            raise ValueError('Candidate or executable location changed; prepare a new packet')
    if plan.get('created_file'):
        original = None
    expected, replacement = (candidate, original) if restore else (original, candidate)
    replace_checked(Path(plan['hooks_file']), expected, replacement)
    return {'ok': True, 'action': 'restored' if restore else 'applied',
            'hooks_file': plan['hooks_file'], 'trust_review_required': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    make = sub.add_parser('prepare')
    make.add_argument('--hooks-file', required=True)
    make.add_argument('--packet', required=True)
    make.add_argument('--session', action='append', required=True)
    make.add_argument('--installation-file', required=True)
    make.add_argument('--cat-url')
    mode = make.add_mutually_exclusive_group()
    mode.add_argument('--first-install', action='store_true', help='Opt in without legacy PAOE receivers')
    mode.add_argument('--upgrade-from', help='Retained packet identifying installed PAOE definitions')
    for action in ('apply', 'restore'):
        sub.add_parser(action).add_argument('--packet', required=True)
    args = parser.parse_args()
    try:
        result = (prepare(args.hooks_file, args.packet, args.session, args.installation_file, args.cat_url,
                          upgrade_from=args.upgrade_from, first_install=args.first_install)
                  if args.action == 'prepare' else apply(args.packet, restore=args.action == 'restore'))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = {'ok': False, 'error': str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
