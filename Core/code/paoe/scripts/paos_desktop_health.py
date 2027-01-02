"""On-demand receiver checks. No background polling and no probe messages.

A green state confirms a local transport check only. No login UI, automatic
rebind, background client launch, or assumption that an agent read a letter.
Restores require an explicit selection and recheck the binding and STOP.
"""
from functools import partial
from http.client import HTTPException
import json
from pathlib import Path
import re
import shlex
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import quote

from paos_agents_common import inspect_target, source_block, update_target
from paos_codex_enroll import hook_health, _paths, _settings, _installed
from paos_codex_hook_install import replace_checked, selected_groups
from paos_contact import _codex_receiver_view, _dsh_receiver_view, load_native_targets
from paos_data_paths import contact_store_path
from paos_desktop_setup import records
from paos_installation import effective_system_root, load_installation_descriptor
from paos_local_writer import edit_file
from paos_setup import launcher_bytes, write_powershell_launcher
from paos_wake_delivery import target_for_home
from paos_wake_setup import SCRIPTS, local_file, local_origin, station
from runtime_transports import base, opencode, dsh, dot


def _http_error(code):
    if code in (401, 403):
        return 'auth_error', '原接收端拒绝授权，请核对原授权'
    if code == 429:
        return 'rate_limited', '接收端限流，请稍后检查'
    if code in (408, 504):
        return 'timeout', '接收端超时，请稍后检查'
    return 'unknown', f'接收端返回 HTTP {code}'


def _dot(installation, session):
    # The bridge owns cloud credentials. Never issue a reminder as a probe.
    from paos_desktop_services import _run
    path = dot.adapter_path(installation).with_name('configure.py')
    result = _run(installation, path, ['health'], private=True)
    if result.get('code'):
        return _http_error(result['code'])
    if result.get('timeout'):
        return 'timeout', 'Dot 云桥查询超时'
    if result.get('staff') != session:
        return 'unknown', 'Dot 云桥登记与目标工位不符'
    if result.get('subscription') is not True:
        return 'unknown', 'Dot 云桥尚未确认订阅'
    return 'reachable', ''


def _receiver(target, installation):
    """Return transport evidence independently of any local maintenance action."""
    driver, session = target['runtime'], target['session_id']
    auth = token = None
    expected_pid = None
    if driver == 'dot':
        return _dot(installation, session)
    if driver == 'opencode':
        address = local_origin(target['base_url'])
        if target.get('api_version') == 2:
            local_file(target['auth_file'])
            _, path, auth = opencode.v2_connection(target)
        elif target.get('api_version', 1) == 1:
            path = '/session/' + quote(session, safe='')
        else:
            return 'unknown', '请核对已绑定的 OpenCode 版本'
    elif driver == 'dsh':
        local_file(target['receiver_file'])
        state = _dsh_receiver_view(target)
        if not state['prepared']:
            return 'unknown', '请从原 DSH 客户端核对接收插件'
        expected_pid = state['pid']
        address, token = dsh.read_config(target)
        path = '/health'
    elif driver in ('antigravity', 'codex'):
        if driver == 'codex':
            runtime = local_file(target['extension']['receiver_runtime_file'])
            state = _codex_receiver_view(target)
            if not state['prepared']:
                return 'unknown', '请在原 Codex 会话恢复接收，保留原绑定'
            expected_pid = state['pid']
        else:
            runtime = local_file(target['runtime_file'])
        record = json.loads(runtime.read_bytes())
        if driver == 'antigravity' and record.get('targets') != [session]:
            return 'unknown', 'Antigravity 接收器与原会话不符'
        if driver == 'codex' and record.get('session_id') != session:
            return 'unknown', 'Codex 接收器与原会话不符'
        address, path, token = local_origin(record['endpoint']), '/status', record['token']
        if not isinstance(token, str) or not token:
            return 'auth_error', '请从原客户端核对接收授权'
    else:
        return 'unknown', '请从该客户端核对原生接收状态'
    reply, code = base.request({'timeout_seconds': 1.5}, address, 'GET', path,
                               token=token, authorization=auth)
    if code != 200:
        return _http_error(code)
    if not isinstance(reply, dict):
        return 'unknown', '原客户端未返回接收状态'
    if expected_pid is not None and reply.get('pid') != expected_pid:
        return 'unknown', '接收进程已变化，请从原会话确认'
    if driver == 'dsh':
        if reply.get('ok') is not True or reply.get('service') is not True:
            return 'unknown', 'DSH 接收插件尚未就绪'
    elif driver == 'opencode':
        v2 = target.get('api_version') == 2
        row = reply.get('data') if v2 else reply
        if not isinstance(row, dict) or row.get('id') != session:
            return 'unknown', 'OpenCode 原会话不符'
        location = row.get('location') if v2 else row
        directory = location.get('directory') if isinstance(location, dict) else None
        if not isinstance(directory, str) or not directory.strip():
            return 'unknown', 'OpenCode 工作目录未确认'
        if v2:
            active, code = base.request({'timeout_seconds': 1.5}, address, 'GET',
                                        '/api/session/active', authorization=auth)
            if code != 200:
                return _http_error(code)
            states = active.get('data') if isinstance(active, dict) else None
            current = states.get(session, {'type':'idle'}) if isinstance(states, dict) else None
            if not isinstance(current, dict) or current.get('type') not in ('running','idle'):
                return 'unknown', 'OpenCode 执行状态未确认'
            return ('busy' if current['type']=='running' else 'idle'), ''
    elif reply.get('session_id') != session or reply.get('stopped'):
        return 'unknown', '接收器已停止或原会话不符'
    return 'reachable', ''


def _probe(target, installation):
    try:
        return _receiver(target, installation)
    except HTTPError as exc:
        exc.close()
        return _http_error(exc.code)
    except (TimeoutError, subprocess.TimeoutExpired):
        return 'timeout', '检查超时，请稍后重试'
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            return 'timeout', '检查超时，请稍后重试'
        return 'unknown', '无法连接原客户端'
    except (OSError, HTTPException, ValueError, KeyError, base.InjectionError):
        return 'unknown', '本机原接收器未能核实，请检查原客户端和接收配置'


def _retained_router(installation, cfg, session):
    """Recognize the original installed forwarder without executing or trusting it."""
    if installation != Path.home()/'.paos/installation.json':
        return False
    router = effective_system_root(cfg)/'Core/code/personal-agent-os/scripts/paos_codex_selected_hook.py'
    if not router.is_file() or router.resolve()!=router:
        return False
    source = router.read_text('utf-8-sig')
    if 'runpy.run_path(str(scripts / Path(__file__).name)' not in source:
        return False
    current = _settings(_paths(installation)[0])
    for group in current.get('UserPromptSubmit', []):
        for hook in group.get('hooks', []):
            command = hook.get('command', '')
            if router.name not in command:
                continue
            parts = [arg.strip('"') for arg in shlex.split(command, posix=False)]
            sessions = [v for k,v in zip(parts,parts[1:]) if k == '--session']
            if session not in sessions or not Path(parts[0]).is_file():
                continue
            url = parts[-1] if parts[-2]=='--cat-url' else None
            if _installed(current, selected_groups(sessions, installation, url, router, python=parts[0])):
                return True
    return False


def _launcher(installation):
    command = installation.parent/'bin/paos.cmd'
    if command.resolve() != command or installation.parent.name == '.paos':
        return None
    if not command.exists():
        return (command, None)
    original = command.read_bytes()
    if original == launcher_bytes(installation):
        return None
    # Repair a moved portable installation only. Never replace custom launchers.
    if re.fullmatch(rb'@echo off\r\n@(?:chcp|"%SystemRoot%\\System32\\chcp\.com") 65001 >nul\r\n'
                    rb'(?:@setlocal EnableDelayedExpansion\r\n@set "PAOS_BATCH_INPUT=!cmdcmdline!"\r\n'
                    rb'@setlocal DisableDelayedExpansion\r\n)?'
                    rb'"[^"\r\n]+\\python.exe" -B -X utf8 '
                    rb'"[^"\r\n]+\\scripts\\paos.py" --installation-file "%~dp0..\\installation.json" %\*\r\n',
                    original, re.I):
        return (command, original)
    return None


def _restore_command(installation, path, original):
    path.parent.mkdir(exist_ok=True)
    replace_checked(path, original, launcher_bytes(installation))
    write_powershell_launcher(installation)


def _restore_hook(installation, packet):
    # Run the retained packet through its original installer. pythonw.exe
    # may host the UI, but the reviewed hook uses the sibling python.exe.
    from paos_desktop_services import _run
    result = _run(installation, SCRIPTS/'paos_codex_hook_install.py', ['apply', '--packet', str(packet)])
    if not result.get('ok'):
        raise ValueError(result['error'])


def _maintenance(installation, project, root, target):
    """Plan from the files on disk. Only an explicit repair can run the bound actions."""
    actions = {}
    cfg = load_installation_descriptor(installation)
    launcher = _launcher(installation)
    if launcher:
        actions['恢复本安装命令入口'] = partial(_restore_command, installation, *launcher)
    source = effective_system_root(cfg)/'Project-Template/AGENTS.md'
    if source.is_file():
        common = source_block(source)
        result = inspect_target(project, root/'AGENTS.md', common)
        if result.status == 'stale':
            actions['更新未被手改的 AGENTS 公共区'] = partial(update_target, result, common)
    reason = ''
    if target['runtime'] == 'codex' and not _retained_router(installation, cfg, target['session_id']):
        reason, packet = hook_health(installation, target['session_id'])
        if packet:
            actions['恢复原接收 Hook，按客户端提示审阅'] = partial(_restore_hook, installation, packet)
    return actions, reason


def _stopped(target):
    return bool(target.get('stop_file') and local_file(target['stop_file']).exists())


def _inspect(installation, row, who, target, *, repair):
    project = row['id']
    item = dict(project_id=project, home=who, driver='', status='unknown', state='unbound', reason='尚未绑定', stopped=False,
                auto_repairable=False)
    if not target:
        return item, []
    item.update(state='needs_repair', driver=target.get('runtime', ''))
    if not target.get('session_id') or target.get('project_id', project) != project:
        return dict(item, reason='原绑定缺少会话或与当前项目不符'), []
    if _stopped(target):
        return dict(item, stopped=True, reason='已主动停止，保留 STOP'), []
    root = station(installation, project, who)
    actions, reason = _maintenance(installation, project, root, target)
    if repair and actions:
        with edit_file(contact_store_path(installation)):
            fresh = load_native_targets(root, installation_path=installation)
            if target_for_home(fresh, who, installation) != target or _stopped(target):
                raise ValueError('原绑定或停止设置已变动，已取消修复')
            for restore in actions.values():
                restore()
        result, _ = _inspect(installation, row, who, target, repair=False)
        return result, list(actions)
    item['status'], issue = _probe(target, installation)
    item['auto_repairable'] = bool(actions)
    item['reason'] = issue or reason or next(iter(actions), '')
    if not item['reason']:
        label = '云桥已订阅' if item['driver']=='dot' else '接收端已就绪'
        item.update(state='ready', reason=label+'，未发消息')
    return item, []


def inspect_homes(installation, request, *, repair=False):
    """List registered project Homes or operate on exactly one selected pair."""
    project, home = str(request.get('project_id') or ''), request.get('home') or ''
    if repair and not (project and home):
        raise ValueError('修复须指定一个项目和工位')
    rows = records(installation)
    targets = load_native_targets(installation.parent, installation_path=installation) if rows else {}
    items, repaired = [], []
    for row in rows:
        if project and row['id'] != project:
            continue
        for who in row['homes']:
            if home and who != home:
                continue
            target = target_for_home(targets, who, installation)
            try:
                item, changes = _inspect(installation, row, who, target, repair=repair)
            except (OSError, ValueError, KeyError, RuntimeError):
                if repair:
                    raise
                item = dict(project_id=row['id'], home=who, driver=(target or {}).get('runtime', ''),
                            state='needs_repair', status='unknown', reason='请核对本机入口和绑定资料', stopped=False, auto_repairable=False)
                changes = []
            items.append(item)
            repaired.extend(changes)
    if home and not items:
        raise ValueError('未在所选项目中找到工位')
    if any(item['driver'] == 'antigravity' for item in items):
        from antigravity_login_check import snapshot
        sample = snapshot(installation)
        labels = {'stopped': '已暂停', 'disabled': '未启用', 'runtime_missing': '缺少登记',
                  'sidecar_offline': '未连通', 'config_unknown': '无法核对配置'}
        for item in items:
            state = sample.get(item['home'])
            if item['driver'] == 'antigravity' and state:
                item['login_check'] = state
                if state in labels:
                    item['reason'] += '。本次登录首次检查时' + labels[state]
    return dict(ok=True, items=items, repaired=repaired)
