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
from urllib.parse import quote

from paos_agents_common import inspect_target, source_block, update_target
from paos_codex_enroll import hook_health
from paos_codex_hook_install import replace_checked
from paos_contact import _codex_receiver_view, _dsh_receiver_view, load_native_targets
from paos_data_paths import contact_store_path
from paos_desktop_setup import records
from paos_installation import effective_system_root, load_installation_descriptor
from paos_local_writer import edit_file
from paos_setup import launcher_bytes
from paos_wake_delivery import target_for_home
from paos_wake_setup import SCRIPTS, local_file, local_origin, station
from runtime_transports import base, opencode


def _receiver(target):
    """Use only the local, read-only identity endpoint of the selected transport."""
    driver, session = target['runtime'], target['session_id']
    auth = token = None
    expected_pid = None
    if driver == 'opencode':
        address = local_origin(target['base_url'])
        if target.get('api_version') == 2:
            local_file(target['auth_file'])
            _, path, auth = opencode.v2_connection(target)
        elif target.get('api_version', 1) == 1:
            path = '/session/' + quote(session, safe='')
        else:
            return '请核对已绑定的 OpenCode 版本'
    elif driver == 'dsh':
        local_file(target['receiver_file'])
        state = _dsh_receiver_view(target)
        if not state['prepared']:
            return '请从原 DSH 客户端核对接收插件'
        expected_pid = state['pid']
        address, path = local_origin(state['url']), '/health'
    elif driver in ('antigravity', 'codex'):
        if driver == 'codex':
            runtime = local_file(target['extension']['receiver_runtime_file'])
            state = _codex_receiver_view(target)
            if not state['prepared']:
                return '请在原 Codex 会话恢复接收，保留原绑定'
            expected_pid = state['pid']
        else:
            runtime = local_file(target['runtime_file'])
        record = json.loads(runtime.read_bytes())
        if driver == 'antigravity' and record.get('targets') != [session]:
            return 'Antigravity 接收器与原会话不符'
        if driver == 'codex' and record.get('session_id') != session:
            return 'Codex 接收器与原会话不符'
        address, path, token = local_origin(record['endpoint']), '/status', record['token']
        if not isinstance(token, str) or not token:
            return '请从原客户端重建接收入口'
    else:
        return '请从该客户端核对原生接收状态'
    reply, code = base.request({'timeout_seconds': 1.5}, address, 'GET', path,
                               token=token, authorization=auth)
    if code != 200 or not isinstance(reply, dict):
        return '原客户端未返回接收状态'
    if expected_pid is not None and reply.get('pid') != expected_pid:
        return '接收进程已变化，请从原会话确认'
    if driver == 'dsh':
        if reply.get('ok') is not True or reply.get('service') is not True:
            return 'DSH 接收插件尚未就绪'
    elif driver == 'opencode':
        if reply.get('id') != session or not str(reply.get('directory') or '').strip():
            return 'OpenCode 原会话或工作目录不符'
    elif reply.get('session_id') != session or reply.get('stopped'):
        return '接收器已停止或原会话不符'
    return ''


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
                    rb'"[^"\r\n]+\\python.exe" -B -X utf8 '
                    rb'"[^"\r\n]+\\scripts\\paos.py" --installation-file "%~dp0..\\installation.json" %\*\r\n',
                    original, re.I):
        return (command, original)
    return None


def _restore_command(installation, path, original):
    path.parent.mkdir(exist_ok=True)
    replace_checked(path, original, launcher_bytes(installation))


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
    if target['runtime'] == 'codex':
        reason, packet = hook_health(installation, target['session_id'])
        if packet:
            actions['恢复原接收 Hook，按客户端提示审阅'] = partial(_restore_hook, installation, packet)
    return actions, reason


def _stopped(target):
    return bool(target.get('stop_file') and local_file(target['stop_file']).exists())


def _inspect(installation, row, who, target, *, repair):
    project = row['id']
    item = dict(project_id=project, home=who, driver='', state='unbound', reason='尚未绑定', stopped=False,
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
    try:
        issue = _receiver(target)
    except (OSError, HTTPException, ValueError, KeyError, base.InjectionError):
        issue = '本机原接收器未能核实，请检查原客户端和接收配置'
    item['auto_repairable'] = bool(actions)
    item['reason'] = next(iter(actions), '') or issue or reason
    if not item['reason']:
        item.update(state='ready', reason='接收端已就绪，未发消息')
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
                            state='needs_repair', reason='请核对本机入口和绑定资料', stopped=False, auto_repairable=False)
                changes = []
            items.append(item)
            repaired.extend(changes)
    if home and not items:
        raise ValueError('未在所选项目中找到工位')
    return dict(ok=True, items=items, repaired=repaired)
