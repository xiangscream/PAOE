"""原话与行动按发生顺序放在一起。单人用任务正文，合作者只追加一份共享原稿。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from urllib.parse import unquote
import os
import re

def _open_append(name: str, flags: int) -> int:
    """Windows 的普通追加分两步找末尾和写入。让系统在同一次写入中决定末尾。"""
    if os.name != "nt":
        return os.open(name, flags, 0o666)
    from ctypes import WinDLL, WinError, get_last_error, wintypes as w
    import msvcrt

    kernel = WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    # FILE_APPEND_DATA 单独使用，不授予覆盖旧字节的 FILE_WRITE_DATA。
    # 与已打开的编辑器共享读、写和改名。OPEN_ALWAYS 在缺文件时建原件。
    handle = create(name, 0x04, 0x01 | 0x02 | 0x04, None, 4, 0x80, None)
    if handle == w.HANDLE(-1).value:
        raise WinError(get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(w.HANDLE(handle))
        raise


def append(path: Path, block: str) -> None:
    """不同作者只追加自己的段落，正文连同锚点一次写出，不回写整篇。"""
    data = ("\n" + block.rstrip("\n") + "\n").encode("utf-8")
    # A desktop replacement and this append must agree on the same pathname.
    # Otherwise the append can land on the old handle after the rename.
    from paos_local_writer import edit_file
    with edit_file(path), open(path, "ab", buffering=0, opener=_open_append) as stream:
        if stream.write(data) != len(data):
            raise OSError(f"段落未写完整，请检查原件 · {path}")



ENTRY = re.compile(r"^#{2,3} (?:\d{4}-\d\d-\d\dT|\d+ 月 \d+ 日)", re.M)
INTENT = re.compile(r"\[意图稿\]\((?:<([^>]+)>|([^)]+))\)", re.M)


def stamp() -> str:
    """原稿保留当地时间和时区，画板可以只显示简写。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def latest(text: str, *, at: str = "", count: int = 2) -> str:
    """默认读开头与最近两节。明确传入块号时回到原来那一节。"""
    starts = [h.start() for h in ENTRY.finditer(text)]
    if not starts:
        if at and "^"+at not in text.splitlines():
            raise ValueError("原稿里没有这个块号")
        return text
    if at:
        for start,end in zip(starts, starts[1:]+[len(text)]):
            if "^"+at in text[start:end].splitlines():
                return text[start:end].strip()
        raise ValueError("原稿里没有这个块号")
    if len(starts) <= count:
        return text
    # A personal task can start with a direct quotation. A shared draft may
    # instead put the original request in the paragraph under the first date.
    lead = text[:starts[0]].rstrip()
    if not re.search(r"^> ", lead, re.M):
        first=text[starts[0]:starts[1]]
        if re.search(r"^> ",first,re.M):
            lead=text[:starts[1]].rstrip()
            if starts[1]==starts[-count]:
                return text
    return lead + "\n\n[中间经过见原稿]\n\n" + text[starts[-count]:]


def intent_link(head: str) -> re.Match | None:
    """接受作者段落中的链接。引用、行内代码和围栏里的示例不能指定写入目标。"""
    fence = ""
    for line in head.splitlines():
        content = line.lstrip()
        marker = re.match(r"^(\x60{3,}|~{3,})(.*)$", content)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if fence or content.startswith(">") or line.startswith(("    ","\t")):
            continue
        if match := INTENT.search(re.sub(r"(\x60+).*?\1", "", content)):
            return match
    return None


def note_of(home: dict, task: dict) -> Path:
    """只认作者在正文开头给出的意图稿。历史中的链接和引用不能改写下一次写入位置。"""
    todo = Path(home["home_path"]) / "TODO.md"
    head = ENTRY.split(task["body"], maxsplit=1)[0]
    match = intent_link(head)
    if not match:
        return todo
    name = unquote((match[1] or match[2]).split("#")[0])
    base = todo.parent if name.startswith(("./", "../")) else Path(home.get("project_root") or todo.parent)
    return (base / name).resolve()


def quote_lines(value: str) -> str:
    """原话整段引用，哪怕原话中是一条 Markdown 任务，也不会变成新的任务头。"""
    return "\n".join("> "+line for line in value.strip().splitlines())


def paragraph(author: str, via: str, prompt: str, response: str, anchor: str, *, personal: bool) -> str:
    """回应跟在原话下方。独立的块号可用 Obsidian 直达，收信后也能按号恢复。"""
    heading = "###" if personal else "##"
    lines = [f"{heading} {stamp()} · {via} · {author}"]
    if prompt.strip():
        lines.append(quote_lines(prompt))
    if response.strip():
        # TODO 正文的保留行只出现在左侧。响应中的示例用引用隔开。
        text = response.strip()
        if personal and re.search(r"^(?:# |## T[0-9]+\s*$|- \[.\] |  - \*\*)", text, re.M):
            text = quote_lines(text)
        lines.append(text)
    lines.append("^" + anchor)
    return "\n\n".join(lines)
