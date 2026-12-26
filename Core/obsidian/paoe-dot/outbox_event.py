"""A Windows doorbell for the existing relay. The SQLite queue owns every letter."""

from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes
from pathlib import Path

kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.CreateEventW.argtypes = (c.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
kernel.CreateEventW.restype = wintypes.HANDLE
kernel.SetEvent.argtypes = (wintypes.HANDLE,)
kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel.WaitForSingleObject.restype = wintypes.DWORD
kernel.CloseHandle.argtypes = (wintypes.HANDLE,)


@contextmanager
def outbox_event(state: Path):
    """Sender and relay share one auto-reset event per state directory, never a file."""
    name = "Local\\PAOE.Outbox." + state.resolve().as_posix().casefold()
    handle = kernel.CreateEventW(None, False, False, name)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        yield handle
    finally:
        kernel.CloseHandle(handle)


def signal(handle: int) -> None:
    """Several commits can coalesce because a single wake drains all queued rows."""
    if not kernel.SetEvent(handle):
        raise c.WinError(c.get_last_error())


def wait(handle: int, retry: bool) -> None:
    """An empty local outbox waits indefinitely. Only unfinished sends have a deadline."""
    result = kernel.WaitForSingleObject(handle, 15_000 if retry else 0xFFFFFFFF)
    if result == 0xFFFFFFFF:
        raise c.WinError(c.get_last_error())
