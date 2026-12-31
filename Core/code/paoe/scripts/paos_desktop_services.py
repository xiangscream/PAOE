"""Desktop controls for the existing per-installation workers and CLI actions.

Mint already owns the content watcher. Its two controls address one process
and one preference. No second queue, polling timer, or arbitrary CLI endpoint.
"""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
from uuid import uuid4

from paos_activity import child_environment
from paos_installation import effective_data_root, load_installation_descriptor
from paos_local_writer import edit_file
from paos_plugin_worker import Worker

SCRIPTS = Path(__file__).resolve().parent
TITLES = {'mint': 'Mint 提醒', 'cat': 'CAT 圆桌', 'dot': 'Dot 云桥', 'watch': '内容观察'}
PYTHON = Path(sys.executable)
if PYTHON.name.lower() == 'pythonw.exe':
    PYTHON = PYTHON.with_name('python.exe')


def preferences(path):
    if not path.is_file():
        return {}
    return json.loads(path.read_text('utf-8-sig'))


def update_preferences(path, values):
    """Patch the existing settings, keeping other plugins' preferences."""
    with edit_file(path):
        current = preferences(path)
        for key, value in values.items():
            if isinstance(value, dict):
                value = {**current.get(key, {}), **value}
            current[key] = value
        fd, name = tempfile.mkstemp(dir=path.parent, suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(current, f, ensure_ascii=False, indent=2)
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)


def _run(installation, script, arguments, body='', *, private=False):
    """Pass prompts and private configuration through stdin, never through argv."""
    # Dot lives beside the core. The isolated embedded interpreter ignores
    # PYTHONPATH, so give its existing entry point the core import directory.
    entry = [script] if script.parent == SCRIPTS else [
        '-c', "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
              "sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')", str(SCRIPTS), script]
    env = dict(child_environment(), PAOS_INSTALLATION_FILE=str(installation))
    env.pop('PAOS_LIBRARY_ROOTS_CONFIG', None)
    result = subprocess.run([PYTHON, '-B', '-X', 'utf8', *entry, *arguments], env=env,
                            input=body, encoding='utf-8', capture_output=True,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=35)
    if result.returncode:
        if private:
            raise ValueError('Dot 操作未成功，请核对站点、工位和 Windows 凭据')
        try:
            problem = json.loads(result.stderr or result.stdout)
        except json.JSONDecodeError as exc:
            raise ValueError('本地命令未返回有效结果') from exc
        if isinstance(problem, dict) and 'ok' in problem:
            return problem
        raise ValueError('本地命令未完成')
    return json.loads(result.stdout)


def _cli(installation, *args, body=''):
    return _run(installation, SCRIPTS/'paos.py',
                ['--installation-file', str(installation), '--json', *args], body)


def wake(installation, request):
    from paos_desktop_health import inspect_homes
    from paos_wake_setup import AGY, bind, prompt, station

    action = request['action']
    if action in ('health', 'repair'):
        return inspect_homes(installation, request, repair=action == 'repair')
    pid, who = str(request['project_id']), request['home']
    if action == 'onboard_prompt':
        return dict(ok=True, prompt=prompt(installation, pid, who, request['driver']))
    station(installation, pid, who)
    if action == 'status':
        return _cli(installation, 'wake', 'status', pid, who)
    if action == 'trigger':
        message = request['prompt']
        if not isinstance(message, str) or not message.strip():
            raise ValueError('请填写要发送的提醒')
        return _cli(installation, 'wake', 'trigger', pid, who, '--prompt', '-', body=message)
    if action != 'bind':
        raise ValueError('未知唤醒操作')
    driver, session = request['driver'], request['session_id']
    config = request.get('driver_config') or {}
    if driver == 'antigravity' and not config:
        return _run(installation, AGY, ['--installation-file', str(installation), '--home', who,
                                        '--session-id', session])
    return bind(installation, pid, who, driver, session, config)


def mint(installation, action, request):
    from paos_mint import execute
    from argparse import Namespace
    if action == 'reminders':
        return execute(Namespace(mint_command='presence-status', home=request['home'], reminders=True),
                       installation)
    if action not in {'arm', 'cancel'}:
        raise ValueError('未知预约操作')
    point = request.get('id')
    if not point and action == 'arm':
        point = 'review-' + uuid4().hex[:12]
    if not point:
        raise ValueError('取消需要原预约号')
    args = ['mint', action, request['home'], '--task', request['task'], '--id', point]
    if action == 'arm':
        args += ['--at', request['at'], '--source-ref', request.get('source_ref') or 'task:' + request['task']]
        if request.get('note'):
            args += ['--note', request['note']]
    return _cli(installation, *args)


class Services:
    """Control only the configured installation. Quitting never stops a borrowed worker."""

    def __init__(self, installation):
        self.installation = installation
        self.owned = {}

    @property
    def preferences(self):
        return effective_data_root(load_installation_descriptor(self.installation)) / 'runtime/plugins/preferences.json'

    def worker(self, key):
        if key not in TITLES:
            raise ValueError('未知服务')
        return Worker(self.installation, 'mint' if key == 'watch' else key)

    def status(self, key):
        worker = self.worker(key)
        saved = preferences(self.preferences).get(worker.key, {})
        status = worker.status()
        return dict(key=key, title=TITLES[key], running=bool(status.get('running')),
                    pid=status.get('pid'), endpoint=status.get('endpoint', ''),
                    detail=status.get('detail', '与 Mint 共用进程' if key == 'watch' else ''),
                    background=saved.get('background', True))

    def items(self):
        if not self.installation.is_file():
            return []
        return [self.status(key) for key in TITLES]

    def action(self, key, action, request):
        worker = self.worker(key)
        if action == 'config':
            if key == 'dot' and request.get('action'):
                op = request['action']
                if op not in ('profile', 'check', 'save'):
                    raise ValueError('未知 Dot 操作')
                path = worker.entry.with_name('configure.py')
                result = _run(self.installation, path, [op], json.dumps(request) if op == 'save' else '',
                              private=True)
                return dict(ok=True, **result)
            if not isinstance(request.get('background'), bool):
                raise ValueError('请选择是否保留后台')
            update_preferences(self.preferences, {worker.key: {'background': request['background']}})
        elif action == 'start':
            if key == 'cat' and 'port' not in preferences(self.preferences).get('cat', {}):
                # The active installation may already own the old default port.
                update_preferences(self.preferences, {'cat': {'port': 0}})
            result = worker.start()
            if worker._process and result.get('pid') == worker._process.pid:
                self.owned[worker.key] = worker
        elif action == 'stop':
            process = self.owned.get(worker.key, worker)
            result = process.stop()
            if not result.get('running'):
                self.owned.pop(worker.key, None)
        elif action != 'status':
            raise ValueError('未知服务操作')
        return dict(ok=True, **self.status(key))

    def close(self, stop_background=False):
        for key, worker in list(self.owned.items()):
            if stop_background or not self.status(key)['background']:
                if worker.status().get('pid') == worker._process.pid:
                    worker.stop()
            self.owned.pop(key, None)
