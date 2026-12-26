"""One overlapped directory subscription; no worker thread or filesystem polling."""

import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager
import math
import os
import struct
from threading import Event, Thread
import time


class Overflow(OSError):
    pass


class OVERLAPPED(c.Structure):
    _fields_ = [("Internal", c.c_size_t), ("InternalHigh", c.c_size_t),
                ("Offset", w.DWORD), ("OffsetHigh", w.DWORD), ("hEvent", w.HANDLE)]


def api():
    if os.name != "nt":
        raise OSError("content watch requires Windows")
    dll = c.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "CreateFileW": ([w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE], w.HANDLE),
        "CreateEventW": ([c.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR], w.HANDLE),
        "ReadDirectoryChangesW": ([w.HANDLE, c.c_void_p, w.DWORD, w.BOOL, w.DWORD, c.c_void_p, c.POINTER(OVERLAPPED), c.c_void_p], w.BOOL),
        "GetOverlappedResult": ([w.HANDLE, c.POINTER(OVERLAPPED), c.POINTER(w.DWORD), w.BOOL], w.BOOL),
        "CancelIoEx": ([w.HANDLE, c.POINTER(OVERLAPPED)], w.BOOL),
        "WaitForSingleObject": ([w.HANDLE, w.DWORD], w.DWORD),
        "WaitForMultipleObjects": ([w.DWORD, c.POINTER(w.HANDLE), w.BOOL, w.DWORD], w.DWORD),
        "ResetEvent": ([w.HANDLE], w.BOOL),
        "SetEvent": ([w.HANDLE], w.BOOL),
        "SetConsoleCtrlHandler": ([c.c_void_p, w.BOOL], w.BOOL),
        "CloseHandle": ([w.HANDLE], w.BOOL),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
    return dll


@contextmanager
def console_stop(stop: Event):
    """Let Ctrl+C and Ctrl+Break end a CLI watch even when no files change.

    Python runs signal handlers on the main thread, which may be waiting
    indefinitely. Windows calls this handler on its own thread. Setting the
    existing stop event wakes ContentWatcher and preserves its final drain.
    """
    kernel = api()

    @c.WINFUNCTYPE(w.BOOL, w.DWORD)
    def handle(code: int) -> bool:
        if code not in (0, 1):  # Other console events belong to their original handlers.
            return False
        stop.set()
        return True

    if not kernel.SetConsoleCtrlHandler(handle, True):
        raise c.WinError(c.get_last_error())
    try:
        yield
    finally:
        if not kernel.SetConsoleCtrlHandler(handle, False):
            raise c.WinError(c.get_last_error())


class DirectorySubscription:
    def __init__(self, root, *, buffer_size=64 * 1024, recursive=True):
        self.root = root
        self.recursive = recursive
        self.dll = api()
        self.handle = self.dll.CreateFileW(str(root), 1, 7, None, 3, 0x42000000, None)
        if self.handle == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        self.event = self.dll.CreateEventW(None, True, False, None)
        if not self.event:
            self.dll.CloseHandle(self.handle)
            raise c.WinError(c.get_last_error())
        self.buffer = c.create_string_buffer(buffer_size)
        self.overlapped = OVERLAPPED(hEvent=self.event)
        self.pending = False
        try:
            self.arm()
        except OSError:
            self.close()
            raise

    def arm(self):
        self.dll.ResetEvent(self.event)
        self.overlapped = OVERLAPPED(hEvent=self.event)
        if not self.dll.ReadDirectoryChangesW(self.handle, self.buffer, len(self.buffer),
                                             self.recursive, 0x1B, None, c.byref(self.overlapped), None):
            error = c.get_last_error()
            if error != 997:  # ERROR_IO_PENDING
                raise c.WinError(error)
        self.pending = True

    def wait(self, timeout):
        """Wait for this subscription's native event; False means deadline."""
        milliseconds = max(0, int(timeout * 1000))
        result = self.dll.WaitForSingleObject(self.event, milliseconds)
        if result == 258:  # WAIT_TIMEOUT
            return False
        if result != 0:
            raise c.WinError(c.get_last_error())
        return True

    def poll(self):
        wait = self.dll.WaitForSingleObject(self.event, 0)
        if wait == 258:
            return []
        if wait != 0:
            raise c.WinError(c.get_last_error())
        size = w.DWORD()
        ok = self.dll.GetOverlappedResult(self.handle, c.byref(self.overlapped), c.byref(size), False)
        error = 0 if ok else c.get_last_error()
        self.pending = False
        if error and error not in (234, 1022):
            raise c.WinError(error)
        payload = self.buffer.raw[:size.value]
        self.arm()  # Keep collecting while the caller reconciles or hashes originals.
        if error or not size.value:
            raise Overflow("directory notifications lost; reconcile required")
        names, offset = [], 0
        while True:
            advance, action, length = struct.unpack_from("<III", payload, offset)
            name = payload[offset + 12:offset + 12 + length].decode("utf-16-le")
            names.append(self.root / name)
            if not advance:
                break
            offset += advance
        return names

    def close(self):
        if self.handle is None:
            return
        try:
            if self.pending:
                # Cancellation is a request. Keep buffer/OVERLAPPED alive until completion.
                if not self.dll.CancelIoEx(self.handle, c.byref(self.overlapped)):
                    error = c.get_last_error()
                    if error != 1168:  # already completed
                        raise c.WinError(error)
                size = w.DWORD()
                if not self.dll.GetOverlappedResult(self.handle, c.byref(self.overlapped), c.byref(size), True):
                    error = c.get_last_error()
                    if error not in (995, 1022, 234):
                        raise c.WinError(error)
        finally:
            self.dll.CloseHandle(self.handle)
            self.dll.CloseHandle(self.event)
            self.handle = None
            self.pending = False


MAX_WAIT_HANDLES = 64  # Windows WaitForMultipleObjects limit
INFINITE = 0xFFFFFFFF
WAIT_TIMEOUT = 258
WAIT_FAILED = 0xFFFFFFFF


def create_manual_event():
    """Create a manually reset native event used to interrupt the stop wait."""
    dll = api()
    handle = dll.CreateEventW(None, True, False, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    return handle


def set_event(handle):
    if handle and not api().SetEvent(handle):
        raise c.WinError(c.get_last_error())


def close_event(handle):
    if handle:
        api().CloseHandle(handle)


def _wait_batch(dll, handles, milliseconds):
    array = (w.HANDLE * len(handles))(*handles)
    result = dll.WaitForMultipleObjects(len(handles), array, False, milliseconds)
    if result == WAIT_TIMEOUT:
        return False
    if result == WAIT_FAILED:
        raise c.WinError(c.get_last_error())
    return True


def wait_any(streams, timeout):
    """Wait on every subscription event, including handles beyond the first 64.

    Windows WaitForMultipleObjects accepts at most 64 handles. With more, the
    first 62 stay in the main wait and short-lived helper threads wait on the
    remaining chunks plus one cancel event; any signal sets a shared wake
    event, so the last handle still wakes us immediately. No background service
    is kept: helpers exist only for the duration of one oversized wait.
    """
    handles = [getattr(stream, "event", None) for stream in streams]
    handles = [handle for handle in handles if handle]
    if not handles:
        if timeout is not None and timeout > 0:
            time.sleep(timeout)
        return False
    milliseconds = INFINITE if timeout is None else max(0, math.ceil(timeout * 1000))
    dll = api()
    if len(handles) <= MAX_WAIT_HANDLES:
        return _wait_batch(dll, handles, milliseconds)
    wake = dll.CreateEventW(None, True, False, None)
    cancel = dll.CreateEventW(None, True, False, None)
    if not wake or not cancel:
        error = c.get_last_error()
        if wake:
            dll.CloseHandle(wake)
        if cancel:
            dll.CloseHandle(cancel)
        raise c.WinError(error)
    errors = []
    threads = []

    def wait_chunk(chunk):
        try:
            array = (w.HANDLE * (len(chunk) + 1))(*chunk, cancel)
            result = dll.WaitForMultipleObjects(len(chunk) + 1, array, False, INFINITE)
            if result == WAIT_FAILED:
                raise c.WinError(c.get_last_error())
            if result < len(chunk):
                dll.SetEvent(wake)
        except BaseException as exc:  # Propagate the native error on the waiting thread.
            errors.append(exc)
            dll.SetEvent(wake)

    signaled = False
    try:
        for offset in range(62, len(handles), 63):
            chunk = handles[offset:offset + 63]
            thread = Thread(target=wait_chunk, args=(chunk,), daemon=True)
            thread.start()
            threads.append(thread)
        array = (w.HANDLE * MAX_WAIT_HANDLES)(*handles[:62], wake, cancel)
        result = dll.WaitForMultipleObjects(MAX_WAIT_HANDLES, array, False, milliseconds)
        if result == WAIT_FAILED:
            raise c.WinError(c.get_last_error())
        signaled = result != WAIT_TIMEOUT
    finally:
        dll.SetEvent(cancel)
        for thread in threads:
            thread.join(1)
        dll.CloseHandle(wake)
        dll.CloseHandle(cancel)
    if errors:
        raise errors[0]
    return signaled
