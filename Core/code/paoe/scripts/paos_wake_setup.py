"""One-time owner setup, shared by a copied onboarding command and Desktop.

Only the original owner process may prepare a Codex receiver. A normal browser
request can record a supplied address. Neither path replaces a Contact or chooses
a thread by recency, and neither path sends a reminder.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

SCRIPTS = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(SCRIPTS))

from paos_contact import load_native_targets
from paos_data_paths import contact_store_path
from paos_installation import effective_data_root, load_installation_descriptor
from paos_local_writer import edit_file
from paos_registry import ProjectRegistry
from paos_setup import HOSTS, RELEASE, opencode_service
from paos_wake_delivery import target_for_home
from paos_wakeup import bind_wakeup
from runtime_transports.base import origin

PYTHON = Path(sys.executable).resolve()
if PYTHON.name.lower() == 'pythonw.exe':
    PYTHON = PYTHON.with_name('python.exe')
AGY = RELEASE/'Project-Template/Workstations/_workstation/notices/antigravity.py'


def station(installation, project, who):
    """Match the exact registry pair before any provider or installation action."""
    row = ProjectRegistry(installation).read_record(project)
    if who not in row['homes'] or not re.fullmatch(r'[A-Za-z0-9_-]+', who):
        raise ValueError('请先在本项目登记该工位')
    root = Path(row['root_path'])
    folder = root/'Workstations'/who
    if folder.resolve() != folder or not all((folder/name).is_file() for name in ('ENTRY.md', 'TODO.md')):
        raise ValueError('请先核实工位入口和任务表')
    return root


def _quoted(text):
    return "'" + str(text).replace("'", "''") + "'"


def prompt(installation, project, who, driver):
    root = station(installation, project, who)
    home = root / 'Workstations' / who
    if driver not in HOSTS:
        raise ValueError('请选择已支持的客户端')
    steps = {
        'codex': '在本人 Codex Desktop 原会话运行，直接用宿主提供的线程号。首次配置后按客户端提示审阅 Hook。',
        'opencode': '从当前 OpenCode 会话确认本人真实会话 ID，使用已启动的本地服务及其凭据文件。',
        'antigravity': '先在原 Antigravity App 核对当前会话 ID，再由该 App 加载原生接收器。',
        'dsh': '先在当前 DSH 中启用随包接收插件，再核对本人会话 ID。插件目录为 '
               + str(SCRIPTS.parent/'adapters/dsh-wake') + '。',
    }
    command = (f"& {_quoted(PYTHON)} -B -X utf8 {_quoted(Path(__file__).resolve())} "
               f"--installation-file {_quoted(installation)} --project {project} --home {who} --driver {driver}")
    if driver == 'codex':
        command += ' --install-hook'
    else:
        command += ' --session-id $sessionId'
    return (f'请在 {driver} 本人原会话接入 PAOE 工位 {project}/{who}。\n'
            f'本次安装文件为 {installation}。请先实读 {home/"ENTRY.md"} 和 {home/"TODO.md"}。\n'
            + steps[driver] + ('把核实的原编号赋给 $sessionId。' if driver != 'codex' else '') +
            '不能确认本人身份、原绑定冲突或有 STOP 时就保留现场，说明原因。不要换号、换模型或发验收消息。\n'
            f'用 PowerShell 执行一次\n{command}\n'
            f'再检查本人接收状态\n& {_quoted(installation.parent/"bin/paos.cmd")} wake status {project} {who}\n'
            '初次配好后，按项目 AGENTS.md 和已启用的启动 Hook 自行核验与维护，保留原会话。'
            '遇到需要本人接入或客户端信任审阅的情况再说明。用户无需重复手工配置。')


def local_origin(url):
    address = origin(url)
    parsed = urlsplit(address)
    if parsed.hostname not in {'127.0.0.1', 'localhost', '::1'} or not parsed.port:
        raise ValueError('只连接本机接收端口')
    return address


def local_file(raw):
    path = Path(raw)
    if not path.is_absolute() or path.drive.startswith('\\\\') or ':' in str(path)[len(path.drive):]:
        raise ValueError('接收配置需要本机绝对路径')
    return path


def _settings(installation, who, driver, config):
    if driver not in HOSTS or not isinstance(config, dict):
        raise ValueError('请使用受支持的本机客户端')
    fields = {'opencode': {'base_url', 'auth_file', 'api_version'}, 'codex': set(),
              'antigravity': {'runtime_file'}, 'dsh': {'receiver_file', 'mode'}}
    if not config.keys() <= fields[driver]:
        raise ValueError('只登记该客户端的本机定位参数')
    if driver == 'codex':
        data = effective_data_root(load_installation_descriptor(installation))
        return dict(extension=dict(receiver_runtime_file=str(data/'runtime/codex-self'/who/'runtime.json'),
                                   windows_python=str(PYTHON)))
    if driver == 'opencode':
        if not config:
            server = opencode_service(installation)
            config = dict(base_url=server.get('url', ''), api_version=2, auth_file=server.get('auth_file'))
        if not config.get('base_url'):
            raise ValueError('请先在本机启动 OpenCode 服务并核实地址')
        local_origin(config['base_url'])
        if config.get('api_version', 1) not in (1, 2):
            raise ValueError('请确认 OpenCode 服务的版本')
        if config.get('api_version') == 2:
            if not config.get('auth_file') or not local_file(config['auth_file']).is_file():
                raise ValueError('请核对本机 OpenCode 凭据文件')
    elif driver == 'dsh':
        if not config.get('receiver_file'):
            dsh = Path(os.environ.get('DSH_HOME', Path.home()/'.dsh'))
            config = dict(config, receiver_file=str(dsh/'wake-receiver/receiver.json'))
        local_file(config['receiver_file'])
    elif driver == 'antigravity':
        local_file(config['runtime_file'])
    return config


def bind(installation, project, who, driver, session, config):
    """Reuse an identical mapping verbatim. No GUI setup may silently move a session."""
    root = station(installation, project, who)
    if driver not in HOSTS or not isinstance(session, str) or not re.fullmatch(r'[\w.-]+', session):
        raise ValueError('请核对客户端和原会话编号')
    with edit_file(contact_store_path(installation)):
        targets = load_native_targets(root, installation_path=installation) or {}
        current = target_for_home(targets, who, installation)
        if current:
            if (current.get('session_id') != session or current.get('runtime') != driver or
                    current.get('project_id', project) != project):
                raise ValueError('此工位已有不同绑定，请在本人原会话核对')
            return dict(ok=True, status='unchanged', agent_id=who)
        if any(t.get('runtime') == driver and t.get('session_id') == session for t in targets.values()):
            raise ValueError('该会话已归属其他工位')
        config = _settings(installation, who, driver, config)
        result = bind_wakeup(root=root, project_id=project, agent_id=who, runtime_id='',
                             native_session_id=session, driver_name=driver, driver_config=config,
                             installation_path=installation)
        return dict(ok=True, status=result['status'], agent_id=who)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installation-file', type=Path, required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--home', required=True)
    parser.add_argument('--driver', choices=HOSTS, required=True)
    parser.add_argument('--session-id')
    parser.add_argument('--install-hook', action='store_true')
    args = parser.parse_args()
    installation = args.installation_file.resolve()
    project, who = args.project, args.home
    root = station(installation, project, who)
    session = args.session_id
    if args.driver == 'codex':
        session = os.environ.get('CODEX_THREAD_ID')
        if not session or not os.environ.get('CODEX_APP_TOOLS_PIPE_PATH') or args.session_id:
            raise ValueError('请从本人 Codex Desktop 的原工具环境接入，不传替代线程号')
    elif not session or args.install_hook:
        raise ValueError('请提供本人原会话 ID，只有 Codex 使用 --install-hook')
    if args.driver == 'antigravity':
        # The existing sidecar installer checks the conversation and its STOP
        # in the original app, then rechecks both before recording the Contact.
        return subprocess.call([PYTHON, '-B', '-X', 'utf8', AGY, '--installation-file',
                                installation, '--home', who, '--session-id', session])
    result = bind(installation, project, who, args.driver, session, {})
    if args.driver == 'codex':
        from paos_codex_enroll import ensure_owner_hook
        from paos_cli_entry import _prepare_resume_receiver
        from paos_attention_service import resolve_home_by_registry
        home = resolve_home_by_registry(who, installation_file=str(installation))
        if Path(home['project_root']) != root:
            raise ValueError('请核对原项目位置')
        result['receiver'] = _prepare_resume_receiver(installation, home)
        result['ok'] = result['receiver']['ok']
        if args.install_hook and result['ok']:
            result['hook'] = ensure_owner_hook(installation, who, session)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
