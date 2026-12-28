"""Start the bundled HTTP host once. A second launch only signals the running copy.

The address in instance.json is for diagnostics. The Windows event is the live
identity, so stale files and recycled PIDs cannot select or kill another program.
No login ticket is written to disk. The web host is always in this process.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes as c
from ctypes import wintypes as w
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
from threading import Thread
import traceback

APP = Path(__file__).resolve().parent
ROOT = APP.parent
# python314._pth includes Core/scripts. It intentionally ignores PYTHONPATH.
sys.path.insert(0, str(APP))
from desktop_window import Window, bind_for_browser
from paos_content_watch_win32 import INFINITE, close_event, console_stop, set_event
from paos_local_writer import edit_file
from paos_plugin_worker import SYNCHRONIZE, existing, kernel


class Signal:
    """One auto-reset event coalesces double-clicks without a timer or socket."""

    def __init__(self, name: str):
        self.handle = kernel().CreateEventW(None, False, False, name)
        if not self.handle:
            raise c.WinError(c.get_last_error())

    def set(self) -> None:
        set_event(self.handle)

    def close(self) -> None:
        close_event(self.handle)


def check_ready(port: int, readonly: bool) -> None:
    """The server is already bound. Ask it once before publishing the address."""
    client = HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        client.request('GET', '/api/health')
        response = client.getresponse()
        info = json.loads(response.read())
        if (response.status != 200 or not info.get('ok') or info.get('pid') != os.getpid()
                or info.get('mode') != 'desktop' or info.get('readonly') is not readonly):
            raise RuntimeError('本地服务未按所选模式启动。')
    finally:
        client.close()


def run_server(server, stop: Signal) -> None:
    """The web app can request shutdown too. Wake the launcher either way."""
    try:
        server.serve_forever()
    finally:
        stop.set()


def shutdown(server, thread: Thread) -> None:
    server.shutdown()
    thread.join()


def stop_owner(name: str, pid: int) -> None:
    """Return only after Windows releases the embedded runtime for an upgrade.

    The named event requests exit. The process handle is for waiting only.
    The HTTP listener can disappear slightly before the final DLL is unloaded.
    """
    dll = kernel()
    with existing(name + '.stop') as stop:
        if not stop:
            return
        process = dll.OpenProcess(SYNCHRONIZE, False, pid)
        if not process:
            raise c.WinError(c.get_last_error())
        try:
            set_event(stop)
            result = dll.WaitForSingleObject(process, 20000)
            if result == 258:
                raise TimeoutError('正在退出。等待服务关闭后再移动程序目录。')
            if result != 0:
                raise c.WinError(c.get_last_error())
        finally:
            dll.CloseHandle(process)


def report(**result) -> None:
    if sys.stdout is not None:
        print(json.dumps(result, ensure_ascii=False), flush=True)


def launch(args: argparse.Namespace) -> None:
    readonly = args.preview_live
    data = ROOT / 'Data'
    # Each shortcut owns its window, process and profile. Only the explicit
    # --live shortcut may write to an existing installation. Never copy its
    # descriptor into the demo or open a new setup over a missing workspace.
    mode = 'live' if args.live else 'preview' if readonly else 'desktop'
    runtime = data / 'runtime' / mode
    existing_workspace = args.live or readonly
    installation = (Path.home() / '.paos' if existing_workspace else data) / 'installation.json'
    if existing_workspace and not args.stop and not installation.is_file():
        raise FileNotFoundError('未找到本机已有的 PAOE 工作区。请先打开 PAOE.vbs 体验独立版。')
    os.environ['PAOS_INSTALLATION_FILE'] = str(installation)
    record = runtime / 'instance.json'
    window = Window(runtime / 'desktop-profile')
    dll = kernel()

    with ExitStack() as owner:
        # Serialize only the interval between seeing no owner and /health.
        # Reuse the same Win32 primitive as Core. No locks on project files.
        with edit_file(record, timeout=20):
            folder = runtime.stat()
            name = f'Local\\PAOE.desktop.{folder.st_dev}.{folder.st_ino}'
            with existing(name + '.open') as live:
                if live:
                    status = json.loads(record.read_bytes())
                    if args.stop:
                        stop_owner(name, status['pid'])
                        report(running=False)
                        return
                    elif not args.no_browser:
                        c.windll.user32.AllowSetForegroundWindow(status['pid'])
                        set_event(live)
                    report(**status, reused=True)
                    return
            record.unlink(missing_ok=True)
            if args.stop:
                report(running=False)
                return

            from paos_desktop_server import create_server
            # Live and demo have separate pairing addresses, even if opened
            # in a different order tomorrow. Read-only needs no pairing.
            server = bind_for_browser(
                create_server, live_workspace=args.live,
                installation_file=installation, board_root=APP / 'system-board',
                runtime_dir=runtime, readonly=readonly, plugins_root=ROOT / 'plugins')
            owner.callback(server.server_close)
            stop = Signal(name + '.stop')
            owner.callback(stop.close)
            thread = Thread(target=run_server, args=(server, stop), name='PAOE HTTP')
            thread.start()
            owner.callback(shutdown, server, thread)
            port = server.server_port
            check_ready(port, readonly)
            status = dict(pid=os.getpid(), port=port, readonly=readonly)
            record.write_text(json.dumps(status), encoding='utf-8')
            owner.callback(record.unlink, missing_ok=True)
            show = Signal(name + '.open')
            owner.callback(show.close)

        def login_url() -> str:
            return f'http://127.0.0.1:{port}/#token={server.issue_token()}'

        if args.no_browser:
            # Only the explicit test client receives a ticket on its pipe.
            report(**status, reused=False, url=login_url())
        else:
            window.show(login_url)
            report(**status, reused=False)
        handles = (w.HANDLE * 2)(stop.handle, show.handle)
        with console_stop(stop):
            while True:
                event = dll.WaitForMultipleObjects(len(handles), handles, False, INFINITE)
                if event == 0:
                    return
                if event != 1:
                    raise c.WinError(c.get_last_error())
                window.show(login_url)


def main() -> None:
    parser = argparse.ArgumentParser(description='PAOE Windows desktop')
    workspace = parser.add_mutually_exclusive_group()
    workspace.add_argument('--preview-live', action='store_true', help='只读预览本机已登记的工作区')
    workspace.add_argument('--live', action='store_true', help='打开本机已登记的工作区，操作会写入真实资料')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--stop', action='store_true', help='退出本窗口对应的桌面服务')
    action.add_argument('--no-browser', action='store_true', help='本地测试。首次启动输出含登录票的 JSON，请勿分享')
    launch(parser.parse_args())


def show_error(kind, exc, tb) -> None:
    """Explorer has no stderr. Leave a useful log and a visible recovery path."""
    message = str(exc)
    try:
        log = ROOT / 'Data' / 'runtime' / 'launcher.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(''.join(traceback.format_exception(kind, exc, tb)), encoding='utf-8')
        message += f'\n\n详细记录：{log}'
    except OSError as error:
        message += f'\n\n无法写入日志：{error}'
    if sys.stderr is None:
        c.windll.user32.MessageBoxW(None, message, 'PAOE', 0x10)
    else:
        sys.__excepthook__(kind, exc, tb)


if __name__ == '__main__':
    sys.excepthook = show_error
    main()
