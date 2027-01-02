"""Run the shipped desktop entry points in a disposable, offline Windows profile.

Run directly with a Desktop ZIP for the real acceptance test. Unit discovery
also exercises the archive rules before the integration build exists.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import errno
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock
from urllib.parse import urlsplit
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import desktop_release as package


class ArchiveTests(unittest.TestCase):
    def test_live_pairing_keeps_an_address_separate_from_the_demo(self):
        from Core.desktop.desktop_window import bind_for_browser
        ready = Mock(server_port=18422)
        start = Mock(return_value=ready)
        self.assertIs(bind_for_browser(start, live_workspace=True), ready)
        start.assert_called_once_with(port=18422)
        start = Mock(side_effect=[OSError(errno.EADDRINUSE, 'busy'), Mock(server_port=51515)])
        self.assertEqual(bind_for_browser(start, live_workspace=True).server_port, 51515)
        start.assert_called_with(port=0)
        with self.assertRaises(PermissionError):
            bind_for_browser(Mock(side_effect=PermissionError()), live_workspace=True)

    def test_browser_never_gets_a_port_that_passes_http_but_blocks_navigation(self):
        """Reproduce Windows assigning 6697 before the UI tries to navigate."""
        from Core.desktop.desktop_window import bind_for_browser
        ready = Mock(server_port=18421)
        start = Mock(return_value=ready)
        self.assertIs(bind_for_browser(start, readonly=False), ready)
        start.assert_called_once_with(readonly=False)

        first, second, preview = Mock(server_port=6697), Mock(server_port=6000), Mock(server_port=52012)
        attempts = Mock(side_effect=[first, second, preview])
        self.assertIs(bind_for_browser(attempts, readonly=True), preview)
        self.assertEqual(attempts.call_count, 3)
        attempts.assert_called_with(readonly=True, port=0)
        first.server_close.assert_called_once()
        second.server_close.assert_called_once()
        preview.server_close.assert_not_called()

    def test_repeatable_and_never_replaces_different_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'desktop.zip'
            files = {'app/a.js': b'one', 'PAOE.vbs': b'two'}
            package.write_desktop(output, files)
            original = output.read_bytes()
            package.write_desktop(output, dict(reversed(list(files.items()))))
            with self.assertRaisesRegex(ValueError, 'same version'):
                package.write_desktop(output, {'app/a.js': b'new'})
            self.assertEqual(output.read_bytes(), original)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(set(archive.namelist()), {package.ROOT + f for f in files})

    def test_machine_files_never_belong_in_desktop(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('../project.md', 'app/auth.json', 'app/.obsidian/local.json'):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    package.write_desktop(Path(tmp) / 'desktop.zip', {name: b'private'})

    def test_addons_are_companions_not_part_of_the_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(Path(tmp) / 'source.zip', 'w') as source:
                for name in (*package.ENTRIES, *package.APP_FILES):
                    source.writestr('Sys/Core/desktop/' + name, 'entry')
                source.writestr('Sys/Core/extension/paoe-clipper/manifest.json', '{}')
                source.writestr('Sys/plugins/README.md', 'development docs')
                source.writestr('Sys/plugins/sample/plugin.json', '{}')
                source.writestr('Sys/plugins/sample/parser.py', 'print(1)')
                source.writestr('Sys/plugins/not_installed/notes.md', 'draft')
                files, clipper = package.source_folders(source, 'Sys/')
                self.assertIn('plugins/sample/parser.py', files)
                self.assertFalse(any('app/plugins' in name or name.endswith('notes.md') for name in files))
                self.assertEqual(clipper, {'manifest.json': b'{}'})
                source.writestr('Sys/plugins/sample/preferences.json', '{}')
                with self.assertRaisesRegex(ValueError, 'user profile'):
                    package.source_folders(source, 'Sys/')


def clean_environment(root: Path) -> dict[str, str]:
    """Windows supplies cmd.exe. Everything else must come from the ZIP."""
    env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'COMSPEC')}
    env.update(PATH='', TEMP=str(root), TMP=str(root), USERPROFILE=str(root),
               LOCALAPPDATA=str(root / 'Local'), APPDATA=str(root / 'Roaming'))
    return env


def request(port: int, path: str, cookie: str = '', data: dict | None = None,
            expected: int = 200) -> dict:
    client = HTTPConnection('127.0.0.1', port, timeout=20)
    try:
        headers = {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{port}'}
        if cookie:
            headers['Cookie'] = cookie
        client.request('GET' if data is None else 'POST', path,
                       None if data is None else json.dumps(data).encode(), headers)
        response = client.getresponse()
        result = json.loads(response.read())
        if response.status != expected:
            raise AssertionError((path, response.status, result.get('error')))
        if response.status == 200 and path == '/api/auth/session':
            result['cookie'] = response.getheader('Set-Cookie').split(';', 1)[0]
        return result
    finally:
        client.close()


@contextmanager
def running(folder: Path, *, preview: bool = False, live: bool = False, browser: bool = False):
    """Read one readiness line. A test timeout never leaves the test host running."""
    env = clean_environment(folder.parent)
    entry = [env['COMSPEC'], '/d', '/c', 'PAOE-Live.cmd' if live else 'PAOE.cmd']
    if preview:
        entry.append('--preview-live')
    command = [*entry, '--no-browser']
    started = time.perf_counter()
    with subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8') as process:
        with ThreadPoolExecutor(1) as pool:
            try:
                line = pool.submit(process.stdout.readline).result(timeout=30)
                if not line:
                    raise AssertionError(process.stderr.read())
                ready = json.loads(line)
                port = ready['port']
                token = urlsplit(ready['url']).fragment.removeprefix('token=')
                health = request(port, '/api/health')
                assert (health['pid'], health['readonly']) == (ready['pid'], preview)
                print('Desktop ready in %.3f s, readonly=%s' % (time.perf_counter()-started, preview))
                # Repeating the same launch reaches the same instance without
                # opening a second listener or exposing a second ticket.
                again = subprocess.run(command, cwd=folder, env=env, check=True,
                                       capture_output=True, timeout=20, encoding='utf-8')
                reused = json.loads(again.stdout)
                assert reused['reused'] and 'url' not in reused
                assert (reused['port'], reused['pid']) == (port, ready['pid'])
                state_dir = folder / 'Data/runtime' / ('live' if live else 'preview' if preview else 'desktop')
                instance = state_dir / 'instance.json'
                assert json.loads(instance.read_bytes()) == dict(port=port, pid=health['pid'], readonly=preview)
                if browser:
                    # Playwright must exchange the one-time fragment itself.
                    yield port, token
                    subprocess.run([*entry, '--stop'],
                                   cwd=folder, env=env, check=True, timeout=25)
                else:
                    ticket = {'token': token}
                    cookie = request(port, '/api/auth/session', data=ticket)['cookie']
                    request(port, '/api/auth/session', data=ticket, expected=401)
                    yield port, cookie
                    request(port, '/api/shutdown', cookie, {'stop_background': False})
                if process.wait(timeout=20) or instance.exists():
                    raise AssertionError('Exit did not clear the live desktop state')
            finally:
                if process.poll() is None:
                    # Only this process tree was started in this temporary profile.
                    subprocess.run([str(Path(env['SystemRoot'])/'System32/taskkill.exe'),
                                    '/PID', str(process.pid), '/T', '/F'], capture_output=True, timeout=10)


def quick_start(folder: Path, port: int, cookie: str, project: dict) -> None:
    """Run the command from the shipped README and find the result in the board.

    Keep PATH empty here too. The generated paos.cmd must be sufficient by
    itself, even when launched outside an existing developer shell.
    """
    home = project['homes'][0]
    env = clean_environment(folder.parent)
    result = subprocess.run(
        [env['COMSPEC'], '/d', '/c', r'.\Data\bin\paos.cmd', 'task', 'new', home,
         '--title', '整理开场白', '--quote', '开头只讲一件事', '--next', '写出两句开场白'],
        cwd=folder, env=env, capture_output=True, encoding='utf-8', check=True, timeout=30)
    assert not result.stderr, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt['task_id'] == 'T1' and receipt['home'] == home
    assert Path(receipt['path']) == Path(project['path']) / 'Workstations' / home / 'TODO.md'
    board = request(port, '/api/rpc', cookie, {'op': 'snapshot', 'value': None})['value']
    tasks = next(p['tasks'] for p in board['people'] if p['id'] == home)
    assert any(t['id'] == 'T1' and t['title'] == '整理开场白' for t in tasks)


def first_connection(folder: Path, port: int, cookie: str, project: dict) -> None:
    """A copyable setup message is not a binding, let alone a live wake-up."""
    def call(action: str, **fields):
        return request(port, '/api/setup/wake', cookie, dict(
            action=action, project_id=project['id'], home=home, **fields))

    home = project['homes'][0]
    for driver in ('codex', 'antigravity', 'opencode', 'dsh'):
        prompt = call('onboard_prompt', driver=driver)['prompt']
        for text in (home, driver, str(folder / 'Data/installation.json'), 'ENTRY.md', 'TODO.md'):
            assert text in prompt, text
    assert call('health')['items'][0]['state'] == 'unbound'

    # This session belongs only to our disposable profile. No host or message
    # is required to repair the CLI. Its absence must remain visible afterwards.
    call('bind', driver='codex', session_id='offline-desktop-example')
    cli = folder / 'Data/bin/paos.cmd'
    original = cli.read_bytes()
    cli.unlink()
    assert call('health')['items'][0]['auto_repairable']
    result = call('repair')
    assert result['repaired'] and cli.read_bytes() == original
    assert result['items'][0]['state'] == 'needs_repair'
    assert call('repair')['repaired'] == []
    print('Four setup prompts, unbound, local repair and still-disconnected session passed')


def intake_launcher(folder: Path) -> None:
    """Exercise only argument handling, with no owner account and no network.

    An operator often runs from the folder containing the approved list. A
    shortcut that changes directories would read an unrelated file of the
    same name in the app. Record the exact file, arguments and exit status.
    """
    root = folder.parent
    env = clean_environment(root)
    cmd = str(folder/'PAOE-Intake.cmd')
    cli = folder/'plugins/paoe-intake/cli.py'
    saved = cli.read_bytes()
    parent = root / '本次选择 & 练习'
    parent.mkdir()
    approved = parent/'两条 选择.json'
    approved.write_text('["sample:1", "sample:3"]', encoding='utf8')

    def run(*args):
        command = subprocess.list2cmdline([cmd, *args])
        return subprocess.run(f'"{env["COMSPEC"]}" /d /s /c "{command}"', env=env, cwd=parent,
                              capture_output=True, encoding='utf8', timeout=15)

    hint = run('--help')
    assert hint.returncode == 0
    for operation in ('hydrate', 'refresh-subtitles', 'refresh-video'):
        assert operation in hint.stdout, operation
    parked = root/'intake-module.py'
    cli.rename(parked)
    try:
        absent = run('--help')
        assert absent.returncode == 2 and 'not installed' in absent.stderr
        cli.write_text("""import json, sys
from pathlib import Path
assert sys.argv[1:4] == ['--live','hydrate','--ids-file']
print(json.dumps(json.loads(Path(sys.argv[4]).read_text('utf8'))))
sys.exit(7)
""", encoding='utf8')
        actual = run('hydrate', '--ids-file', approved.name)
        assert actual.returncode == 7 and json.loads(actual.stdout) == ['sample:1', 'sample:3']
    finally:
        parked.replace(cli)
    assert cli.read_bytes() == saved and not (root/'.paos/installation.json').exists()
    print('Intake: bundled help, relative Unicode list, plugin removal and original exit code passed')


def plugin_lifecycle(folder: Path) -> None:
    """Only the disposable extraction is changed. Leave the base board running
    when a plugin is disabled, then start it with that directory absent.
    """
    plugins = folder / 'plugins'
    names = {p.parent.name for p in plugins.glob('*/plugin.json')}
    assert {'paoe-intake', 'paoe-rsi', 'paoe-guapi-corner'} <= names

    def enabled(port, cookie):
        entries = request(port, '/api/plugins', cookie)['plugins']
        assert not any(entry.get('error') for entry in entries), entries
        return {entry['id'] for entry in entries if entry['enabled']}

    def check_board(port, cookie):
        board = request(port, '/api/rpc', cookie, {'op': 'snapshot', 'value': None})['value']
        assert any(t['title'] == '整理开场白' for home in board['people'] for t in home['tasks'])

    with running(folder) as (port, cookie):
        assert enabled(port, cookie) == names
        for name in sorted(names):
            path = f'/api/plugins/{name}/toggle'
            request(port, path, cookie, {'enabled': False})
            assert enabled(port, cookie) == names - {name}
            check_board(port, cookie)
            request(port, path, cookie, {'enabled': True})
            assert enabled(port, cookie) == names

    # Keep the same app, projects, and preferences. Move each sample directory
    # out of the discovery root and restore it before trying the next one.
    for name in sorted(names):
        source, aside = plugins / name, folder / name
        assert source.resolve().parent == plugins.resolve() and not aside.exists()
        source.rename(aside)
        try:
            with running(folder) as (port, cookie):
                assert enabled(port, cookie) == names - {name}
                check_board(port, cookie)
        finally:
            aside.rename(source)
    print('Desktop plugin toggle and restart without each directory:', ', '.join(sorted(names)))


def check_desktop_entries(bundle: zipfile.ZipFile) -> None:
    """Check the files a user actually opens, including the standalone README."""
    retired = ('再装配套插件', '命令面板', '绑定或唤醒', '登记新的会话地址',
               '只提醒这个工位', 'paos install board', 'paos install obsidian',
               '%E6%80%BB%E8%A7%88.base', '总览.base')
    for name in bundle.namelist():
        if name.endswith('.md'):
            text = bundle.read(name).decode('utf-8-sig')
            for phrase in retired:
                if phrase in text:
                    raise ValueError(f'Retired setup instruction in {name}: {phrase}')
        if name.startswith(package.ROOT + 'app/') and Path(name).name in {'main.js', 'manifest.json'}:
            raise ValueError('Unexpected host entry in desktop runtime: ' + name)


def smoke(archive: Path) -> None:
    """A fresh folder, a growing workspace, a restart and a read-only preview."""
    with tempfile.TemporaryDirectory(prefix='PAOE 空白电脑 ') as tmp:
        root = Path(tmp).resolve()
        folder = root / 'PAOE-Desktop'
        with zipfile.ZipFile(archive) as bundle:
            check_desktop_entries(bundle)
            for member in bundle.namelist():
                if not member.startswith(package.ROOT):
                    raise ValueError('Unexpected top-level desktop entry')
                package.release.validate_path(member)
            bundle.extractall(root)
        # No arguments must exit before opening UI Automation or contacting any task.
        helper = folder / 'app/paoe-core/Core/code/paoe/scripts/runtime_transports/paoe-gemini.exe'
        if subprocess.run([str(helper)], cwd=root, timeout=10).returncode != 1:
            raise ValueError('Packaged Gemini helper did not reject a missing task')
        projects = [root / title for title in ('样稿 一', 'Field notes', '第三个项目')]
        for path in projects:
            path.mkdir()
            (path / '原稿.md').write_text('保留原稿', encoding='utf-8')
        with running(folder) as (port, cookie):
            assert not request(port, '/api/health')['initialized']
            request(port, '/api/setup/state', expected=401)
            state = request(port, '/api/setup/state', cookie)
            assert not state['initialized']
            request(port, '/api/setup/init', cookie, {
                'system_root': str(root/'新工作区'),
                'projects': [{'name': projects[0].name, 'path': str(projects[0])}],
            })
            for i, project in enumerate(projects, 1):
                if i > 1:
                    request(port, '/api/setup/project', cookie, {'path': str(project), 'name': project.name})
                state = request(port, '/api/setup/state', cookie)
                assert state['initialized']
                assert {Path(p['path']) for p in state['projects']} == set(projects[:i])
            first = state['projects'][0]
            first_connection(folder, port, cookie, first)
            quick_start(folder, port, cookie, first)
        intake_launcher(folder)
        plugin_lifecycle(folder)
        descriptor = folder / 'Data/installation.json'
        assert not (root/'.paos/installation.json').exists()
        # Missing live registration must not silently open the demo for writing.
        missing = subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'PAOE-Live.cmd', '--no-browser'],
                                 cwd=folder, env=clean_environment(root), capture_output=True,
                                 encoding='utf8', timeout=20)
        assert missing.returncode and '未找到本机已有的 PAOE 工作区' in missing.stderr
        with running(folder) as (port, cookie):
            assert len(request(port, '/api/setup/state', cookie)['projects']) == 3

        # Use the disposable descriptor as the "existing machine" and protect
        # a genuine project file. No reference to the developer's profile.
        live = root/'.paos/installation.json'
        live.parent.mkdir(exist_ok=True)
        live.write_bytes(descriptor.read_bytes())
        with running(folder, live=True) as (work, session), running(folder) as (demo, demo_session):
            origin = request(work, '/api/setup/state', session)
            assert not origin['readonly'] and Path(origin['installation_file']) == live
            assert work != demo
            assert Path(request(demo, '/api/setup/state', demo_session)['installation_file']) == descriptor
            request(work, '/api/plugins/paoe-intake/extension-pair', session, {})
            with running(folder, preview=True) as (peek, peek_session):
                assert peek not in (demo, work)
                assert request(peek, '/api/setup/state', peek_session)['readonly']
                request(peek, '/api/plugins/paoe-intake/extension-pair', peek_session, {}, expected=403)
            assert request(work, '/api/health')['ok']
        with running(folder, preview=True) as (port, cookie):
            assert request(port, '/api/health')['initialized']
            request(port, '/api/plugins/paoe-intake/toggle', cookie, {'enabled':False}, expected=403)
            wake = dict(project_id=first['id'], home=first['homes'][0])
            assert request(port, '/api/setup/wake', cookie, dict(wake, action='health'))['items']
            request(port, '/api/setup/wake', cookie, dict(wake, action='repair'), expected=403)
            request(port, '/api/setup/project', cookie, {'path': str(root/'unwanted')}, expected=403)
            assert not (root/'unwanted').exists()
        assert descriptor.read_bytes() == live.read_bytes()
        assert all((p/'原稿.md').read_text(encoding='utf-8') == '保留原稿' for p in projects)
        with zipfile.ZipFile(archive) as bundle:
            for area in ('app', 'plugins'):
                files = {p.relative_to(root).as_posix() for p in (folder/area).rglob('*') if p.is_file()}
                assert files == {n for n in bundle.namelist() if n.startswith(package.ROOT + area + '/')}
            for name in bundle.namelist():
                if (root/name).read_bytes() != bundle.read(name):
                    raise AssertionError('Desktop modified ' + name)
        print('Empty PATH: 1, 2, 3 projects, first CLI task, reopen and simultaneous demo/live/readonly passed')


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1].endswith('.zip'):
        smoke(Path(sys.argv[1]))
    else:
        unittest.main()
