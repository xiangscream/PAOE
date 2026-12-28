"""将同一笔记的短写入交给操作系统排队。不创建锁文件，不定时探测磁盘。

两个进程先读同一份工号表再分别写回，后写会覆盖前写。只有这种需要
先读再写的地方才串行。写者退出即释放，不需要人为判断锁的年龄。
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Iterator


class BusyWriter(TimeoutError):
    """只有等待写者超时才转成业务错误。保护块自身的 IO 异常继续向上传。"""


@contextlib.contextmanager
def edit_file(path: Path, *, timeout: float = 10.0) -> Iterator[None]:
    """同一原件的替换与参与保护的追加共用这把锁，普通读取不等待。"""
    parent = Path(path).parent
    parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        import fcntl

        fd = os.open(parent, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)
        return

    from ctypes import WinDLL, WinError, get_last_error, wintypes as w

    kernel = WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes, create.restype = (w.LPVOID, w.BOOL, w.LPCWSTR), w.HANDLE
    wait = kernel.WaitForSingleObject
    wait.argtypes, wait.restype = (w.HANDLE, w.DWORD), w.DWORD
    kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = (w.HANDLE,)
    # 替换笔记会换文件编号，父目录在同一工位保持不变。
    folder = parent.stat()
    handle = create(
        None, False, f"Local\\PAOE.edit.{folder.st_dev}.{folder.st_ino}.{path.name.casefold()}"
    )
    if not handle:
        raise WinError(get_last_error())
    try:
        ready = wait(handle, max(0, int(timeout * 1000)))
        if ready == 258:  # WAIT_TIMEOUT
            raise BusyWriter(f"另一位写入者仍在使用 {path}")
        # WAIT_ABANDONED 也表示已接管。重新读原件可以看见上一次真正完成的写入。
        if ready not in (0, 128):
            raise WinError(get_last_error())
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)
