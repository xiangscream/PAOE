"""The Windows window belongs to this copy of PAOE, never to a personal profile."""
from __future__ import annotations

from contextlib import ExitStack
import ctypes as c
from ctypes import wintypes as w
import errno
import os
from pathlib import Path
import subprocess


# The Windows dynamic range can start at 1025. These are the entries in
# https://fetch.spec.whatwg.org/#port-blocking above that boundary. A loopback
# socket on one of them can answer a health check but cannot open in a browser.
BLOCKED_BROWSER_PORTS = {
    1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000,
    6566, 6665, 6666, 6667, 6668, 6669, 6679, 6697, 10080,
}


def bind_for_browser(create_server, *, live_workspace=False, **settings):
    """Choose a usable listener before publishing the URL or starting a thread.

    Keep a rejected binding only until Windows selects a different port. Each
    attempt therefore consumes one distinct entry in the finite set above.
    There is no probe of other applications and no timer after startup.
    """
    with ExitStack() as rejected:
        if live_workspace:
            # The default desktop already prefers 18421. Give the user's
            # existing workspace a distinct address for Clipper pairing.
            try:
                return create_server(**settings, port=18422)
            except OSError as error:
                if error.errno != errno.EADDRINUSE and getattr(error, 'winerror', 0) != 10048:
                    raise
                settings['port'] = 0
        server = create_server(**settings)
        while server.server_port in BLOCKED_BROWSER_PORTS:
            rejected.callback(server.server_close)
            server = create_server(**settings, port=0)
        return server


def app_browser() -> Path | None:
    """Use an installed app-mode browser without consulting PATH or running a shell."""
    for suffix in ('Microsoft/Edge/Application/msedge.exe', 'Google/Chrome/Application/chrome.exe'):
        for key in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
            if root := os.environ.get(key):
                candidate = Path(root) / suffix
                if candidate.is_file():
                    return candidate
    return None


def focus_window(pid: int) -> bool:
    """Restore this profile's window. Other Edge windows must not steal the request."""
    user = c.WinDLL('user32')
    who = w.DWORD()
    windows = []
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.EnumWindows.argtypes = [callback, w.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    user.IsWindowVisible.argtypes = user.IsIconic.argtypes = [w.HWND]
    user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    user.ShowWindow.argtypes = [w.HWND, c.c_int]
    user.SetForegroundWindow.argtypes = [w.HWND]

    @callback
    def collect(hwnd, _):
        user.GetWindowThreadProcessId(hwnd, c.byref(who))
        if who.value == pid and user.IsWindowVisible(hwnd):
            name = c.create_unicode_buffer(128)
            user.GetClassNameW(hwnd, name, len(name))
            if name.value.startswith('Chrome_WidgetWin_'):
                windows.append(hwnd)
        return True

    user.EnumWindows(collect, 0)
    if not windows:
        return False
    handle = windows[0]
    if user.IsIconic(handle):
        user.ShowWindow(handle, 9)  # SW_RESTORE
    user.SetForegroundWindow(handle)
    return True


class Window:
    """Demo, preview and live each own their browser window and profile."""

    def __init__(self, profile: Path):
        self.profile = profile
        self.child: subprocess.Popen | None = None

    def show(self, make_url) -> None:
        """Issue a new ticket only if we actually need to navigate."""
        if self.child and self.child.poll() is None and focus_window(self.child.pid):
            return
        url = make_url()
        browser = app_browser()
        if browser is None:
            os.startfile(url)
            return
        self.child = subprocess.Popen([
            str(browser), '--app=' + url, '--user-data-dir=' + str(self.profile),
            '--no-first-run', '--no-default-browser-check', '--disable-background-mode',
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
