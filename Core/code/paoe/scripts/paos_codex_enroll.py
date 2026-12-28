"""Opt in an original Codex conversation to the existing selected-hook installer.

Only the owner command can add a session. Desktop repair may restore an exact
previously installed single-session definition. It never changes trust or
enrolls a second conversation. Installer packets retain the native rollback.
"""
import json
import os
from pathlib import Path
from uuid import uuid4

from paos_codex_hook_install import apply, prepare, previous_slots, selected_groups
from paos_contact import load_native_targets
from paos_data_paths import data_root
from paos_local_writer import edit_file
from paos_wake_setup import PYTHON, local_file


def _paths(installation):
    profile = Path(os.environ.get('CODEX_HOME', Path.home()/'.codex'))
    return profile/'hooks.json', data_root(installation)/'runtime/codex-hooks'


def _settings(file):
    if file.is_symlink():
        raise ValueError('Codex 配置经过重定向，请由本人核对')
    return json.loads(file.read_bytes()).get('hooks', {}) if file.exists() else {}


def _last_packet(installation):
    file, folder = _paths(installation)
    # Only successfully applied packets have a published directory name.
    for path in sorted(folder.glob('*/plan.json'), key=lambda p: p.stat().st_mtime_ns, reverse=True):
        if path.parent.name.startswith('.'):
            continue
        plan = json.loads(path.read_bytes())
        if Path(plan['installation_file']) == installation and Path(plan['hooks_file']) == file:
            return path.parent, plan
    return None, {}


def _installed(current, groups):
    return all(current.get(event, []).count(group) == 1 for event, group in groups.items())


def hook_health(installation, session):
    """Return an actionable explanation and a restorable packet, never a trust verdict."""
    file, _ = _paths(installation)
    current = _settings(file)
    packet, plan = _last_packet(installation)
    sessions = plan.get('sessions', [session])
    if session in sessions and _installed(current, selected_groups(
            sessions, installation, plan.get('cat_url'), python=str(PYTHON))):
        return '', None
    if packet and sessions == [session] and plan.get('first_install'):
        # A removed handler may be reapplied only if no other byte changed.
        expected = None if plan['created_file'] else (packet/'original.json').read_bytes()
        if (file.read_bytes() if file.is_file() else None) == expected:
            previous_slots(packet)
            return '本工位原有的 Codex 启动 Hook 已缺失', packet
    return '请由本人原会话核对 Codex 启动 Hook 和信任审阅', None


def _eligible(installation, who, session):
    if os.environ.get('CODEX_THREAD_ID') != session or not os.environ.get('CODEX_APP_TOOLS_PIPE_PATH'):
        raise ValueError('只允许原生会话为本人接入')
    targets = load_native_targets(installation.parent, installation_path=installation) or {}
    target = targets.get(who)
    if (not target or target.get('runtime') != 'codex' or target.get('session_id') != session
            or not target.get('stop_file') or local_file(target['stop_file']).exists()):
        raise ValueError('原工位已停止或会话绑定已变化，保留现有 Hook')
    return targets


def ensure_owner_hook(installation, who, session):
    """Apply a reviewed-definition packet only when explicitly invoked by the owner."""
    file, folder = _paths(installation)
    if not file.parent.is_dir():
        raise ValueError('请从已启动的 Codex 客户端准备接收')
    with edit_file(file):
        targets = _eligible(installation, who, session)
        reason, restorable = hook_health(installation, session)
        if not reason:
            return dict(action='unchanged')
        if restorable:
            return apply(restorable)
        previous, plan = _last_packet(installation)
        sessions = list(plan.get('sessions', ()))
        if previous:
            # Keep the exact prior allowlist, including the other owners' STOP.
            # Retired, modified or ambiguous contacts need their own review.
            for ident in sessions:
                if sum(t.get('runtime') == 'codex' and t.get('session_id') == ident
                       for t in targets.values()) != 1:
                    raise ValueError('旧接入清单与当前绑定不一致，请保留原清单并核对')
        if session not in sessions:
            sessions.append(session)
        packet = folder / ('.pending-' + uuid4().hex)
        prepare(file, packet, sessions, installation, plan.get('cat_url'),
                first_install=previous is None, upgrade_from=previous)
        _eligible(installation, who, session)
        result = apply(packet)
        recorded = folder / packet.name.removeprefix('.pending-')
        packet.rename(recorded)
        return dict(result, packet=str(recorded))
