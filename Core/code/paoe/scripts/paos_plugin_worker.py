"""Manage one local worker per enabled desktop extension. Nothing runs on a clock here.

The worker owns a Windows event. Its lifetime follows the worker, even on crash.
A small status file contains just the process identity and optional loopback URL.
It is never enough on its own to claim that a service is running. Stopping uses
that event, so pending mail and file writes can drain before shutdown.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
from typing import Iterator

# A directly launched embedded python.exe has no script directory on sys.path.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from paos_activity import child_environment
from paos_content_watch_win32 import api, close_event, set_event, INFINITE
from paos_installation import effective_data_root, load_installation_descriptor

EXTENSIONS = ("mint", "cat", "dot")
SYNCHRONIZE = 0x00100000
MODIFY_EVENT = 0x0002


def kernel():
    """Declare pointer widths once per operation, including 64-bit process handles."""
    dll = api()
    dll.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
    dll.OpenEventW.restype = w.HANDLE
    dll.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    dll.OpenProcess.restype = w.HANDLE
    dll.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    dll.WaitForSingleObject.restype = w.DWORD
    return dll


@contextmanager
def existing(name: str) -> Iterator[int | None]:
    """Open a stop signal only when the worker exists. A query creates no state."""
    handle = kernel().OpenEventW(SYNCHRONIZE | MODIFY_EVENT, False, name)
    if not handle and c.get_last_error() != 2:
        raise c.WinError(c.get_last_error())
    try:
        yield handle
    finally:
        if handle:
            close_event(handle)


class Worker:
    """Provide a common lifecycle. Each extension still owns its actual work."""

    def __init__(self, installation: Path, key: str):
        self.installation = installation.resolve()
        cfg = load_installation_descriptor(self.installation)
        self.data = effective_data_root(cfg)
        source = Path(cfg["source_root"])
        # A source checkout keeps the same workers under Core/runtime. Both
        # shipped shells install them beside paoe-core instead.
        plugins = (source.parents[3] if source.parents[2].name == "paoe-core"
                   else source.parents[1] / "runtime")
        self.entry = plugins / ("paoe-" + key) / "service.py"
        self.key = key
        self._process = None
        folder = self.data.stat()
        self.name = f"Local\\PAOE.{folder.st_dev}.{folder.st_ino}.{key}.stop"
        self.record = self.data / "runtime" / "plugins" / (key + ".json")

    def status(self) -> dict:
        with existing(self.name) as live:
            if not live:
                return dict(running=False)
            if not self.record.is_file():
                return dict(running=False, starting=True, detail="正在启动")
            return json.loads(self.record.read_text("utf-8"))

    def start(self) -> dict:
        """Start once. Read a single readiness message, without repeated checks."""
        current = self.status()
        if current.get("running") or current.get("starting"):
            return current
        if not self.entry.is_file():
            raise FileNotFoundError("未安装该插件 · " + str(self.entry))
        self.record.parent.mkdir(parents=True, exist_ok=True)
        log = self.record.with_suffix(".log")
        executable = Path(sys.executable)
        if executable.name.lower() == 'pythonw.exe':
            executable = executable.with_name('python.exe')
        command = [
            str(executable),
            "-B",
            "-X",
            "utf8",
            str(Path(__file__).resolve()),
            self.key,
            "serve",
            "--installation-file",
            str(self.installation),
        ]
        env = dict(child_environment(), PAOS_INSTALLATION_FILE=str(self.installation))
        env.pop("PAOS_LIBRARY_ROOTS_CONFIG", None)
        with log.open("wb") as diagnostics:
            proc = subprocess.Popen(
                command,
                cwd=self.record.parent, env=env,
                stdout=subprocess.PIPE,
                stderr=diagnostics,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        self._process = proc
        with proc.stdout as reply:
            line = reply.readline()
        if not line:
            proc.wait()
            tail = log.read_text("utf-8", errors="replace").strip().splitlines()
            raise RuntimeError((tail[-1] if tail else "服务启动失败") + f" · {log}")
        return json.loads(line)

    def stop(self) -> dict:
        """Ask the owner to stop. Never terminate another PID or forcibly kill a worker."""
        with existing(self.name) as live:
            if not live:
                return dict(running=False)
            status = self.status()
            dll = kernel()
            process = (
                dll.OpenProcess(SYNCHRONIZE, False, status["pid"]) if "pid" in status else None
            )
            set_event(live)
        if process:
            try:
                result = dll.WaitForSingleObject(process, 90000)
                if result == 258:
                    return dict(**status, detail="正在收完已接的工作")
                if result != 0:
                    raise c.WinError(c.get_last_error())
            finally:
                dll.CloseHandle(process)
        if self._process is not None:
            self._process.wait()
        return self.status()

    def serve(self) -> None:
        """Run inside the worker, publishing the address only after the plugin is ready."""
        dll = kernel()
        handle = dll.CreateEventW(None, True, False, self.name)
        if not handle:
            raise c.WinError(c.get_last_error())
        if c.get_last_error() == 183:  # A simultaneous launch already owns this service.
            close_event(handle)
            print(json.dumps(self.status()), flush=True)
            return
        self.record.unlink(missing_ok=True)
        stop = Event()

        def wait_for_close() -> None:
            dll.WaitForSingleObject(handle, INFINITE)
            stop.set()

        def ready(*, endpoint: str = "") -> None:
            record = dict(running=True, pid=os.getpid(), endpoint=endpoint)
            text = json.dumps(record)
            temp = self.record.with_suffix(".tmp")
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, self.record)
            print(text, flush=True)
            sys.stdout.close()
            sys.stdout = sys.stderr

        waiter = Thread(target=wait_for_close, name="PAOE stop", daemon=True)
        waiter.start()
        try:
            os.environ["PAOS_INSTALLATION_FILE"] = str(self.installation)
            sys.path.insert(0, str(self.entry.parent))
            spec = importlib.util.spec_from_file_location(
                "paoe_" + self.key + "_service", self.entry
            )
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            module.run(self.installation, self.data, stop, ready)
        finally:
            set_event(handle)
            waiter.join()
            self.record.unlink(missing_ok=True)
            close_event(handle)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key", choices=EXTENSIONS)
    parser.add_argument("action", choices=["start", "status", "stop", "serve"])
    parser.add_argument("--installation-file", required=True, type=Path)
    args = parser.parse_args()
    owner = Worker(args.installation_file, args.key)
    if args.action == "serve":
        owner.serve()
    else:
        print(json.dumps(getattr(owner, args.action)(), ensure_ascii=False))


if __name__ == "__main__":
    main()
