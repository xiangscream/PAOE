"""从共同经历找到原件。入口看主题，问题查段落，需要语义联想仍走已有的 QMD。

查询时只核对经历目录的文件清单。库外缓存保存词项、标题和段落位置，
不保留第二份正文，也不参与用户或 Agent 的决定。停掉程序没有后台索引进程。
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from unicodedata import normalize
from urllib.parse import quote

TOPICS = ("Background", "Projects", "Topics", "心得")
VIEWS = {"topics": TOPICS, "originals": ("Sessions", "Materials"), "daily": ("Daily",),
         "intake": ("Intake",)}
GROUPS = (*TOPICS, "Daily", "Sessions", "Materials", "Autonomous", "Intake")
TERM = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")


def add_memory_parser(group: argparse._SubParsersAction) -> None:
    """不指定问题时只查主题入口。不要求向量、API 密钥或常驻服务。"""
    command = group.add_parser("memory", help="按主题、日期或问题读共同经历的原件")
    command.add_argument("query", nargs="?", default="", help="关键词。无查询时只列主题入口")
    command.add_argument("--project", default="", help="经历库登记号")
    command.add_argument("--view", choices=["all", *VIEWS], default="all",
                         help="筛选检索结果。intake 只查 EXM/Intake 内已归档的收藏与深读稿")
    command.add_argument("--date", help="按日记文件名查某天，例如 2026-01-10")
    command.add_argument("--limit", type=int, default=5, help="最多返回的篇数，默认 5 篇")
    command.add_argument("--exact", help="只显示正文或标题中有这段原话的候选")
    command.add_argument("--refresh", action="store_true", help="显式重读原件，例如恢复旧备份之后")


def _walk(folder: Path) -> Iterator[tuple[Path, os.stat_result]]:
    """Windows 目录项已有修改时间与大小。只枚举指定经历范围，不碰工位信箱或外部资料。"""
    with os.scandir(folder) as listing:
        for entry in listing:
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            # Directory junctions are not symlinks on Windows. Following them
            # could index another installation or recurse into our own parent.
            info = entry.stat(follow_symlinks=False)
            if os.name == 'nt' and info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT:
                continue
            if entry.is_dir(follow_symlinks=False):
                yield from _walk(Path(entry.path))
            elif entry.name.endswith(".md") and entry.is_file(follow_symlinks=False):
                yield Path(entry.path), info


def notes(root: Path, groups: tuple[str, ...] = GROUPS) -> Iterator[tuple[Path, os.stat_result]]:
    """跟随现有经历库收录约定。项目的当前任务仍由 INDEX、TEAM 和本人 TODO 负责。"""
    if not root.is_dir():
        raise ValueError(f"无法打开登记的经历库 · {root}")
    # Windows can spell a parent as RUNNER~1. Compare each child to its
    # canonical parent, but keep the caller's spelling for relative paths.
    canonical = root.resolve()
    for group in groups:
        folder = root / group
        if folder.is_dir() and folder.resolve() == canonical / group:
            yield from _walk(folder)
    if groups == GROUPS:
        history = root / "HISTORY.md"
        if history.is_file() and history.resolve() == canonical / history.name:
            yield history, history.stat()


def terms(value: str) -> list[str]:
    """中文按相邻两字检索，英文名称和编号按连续词检索。索引和输入共用同一规则。"""
    result = []
    for word in TERM.findall(normalize("NFKC", value).casefold()):
        if word[0].isascii() or len(word) == 1:
            result.append(word)
        else:
            result.extend(word[i : i + 2] for i in range(len(word) - 1))
    return result


def passages(raw: bytes) -> Iterator[tuple[int, int, str, str, str]]:
    """按原文的段落分隔，保留字节位置，只在命中时回读。标题用于跳转，不依赖行号。"""
    title = section = fence = ""
    start = offset = 0
    for row in [*raw.splitlines(keepends=True), b""]:
        line = row.decode("utf-8-sig")
        marker = FENCE.match(line)
        if marker and not fence:
            fence = marker[1]
        elif marker and marker[1].startswith(fence) and not marker[2].strip():
            fence = ""
        heading = HEADING.match(line) if not fence else None
        end = offset + len(row)
        if heading or not line.strip():
            if start < offset:
                yield start, offset, title, section, raw[start:offset].decode("utf-8-sig")
            if heading:
                if heading[1] == "#":
                    title, section = heading[2], ""
                else:
                    section = heading[2]
            start = end
        offset = end


def outline(root: Path) -> list[dict]:
    """只从合成页提取标题。哪怕没有建立任何检索索引也可以使用。"""
    result = []
    for path, _ in sorted(notes(root, TOPICS)):
        heads = []
        for line in path.read_text("utf-8-sig").splitlines():
            match = HEADING.match(line)
            if match and len(match[1]) <= 2:
                heads.append(match[2])
        result.append({"file": path.relative_to(root).as_posix(), "headings": heads})
    return result


def _index_one(db: sqlite3.Connection, path: Path, name: str, stamp: tuple[int, int]) -> None:
    """只为新增或改变的原件编制词项。文件位置和标题留给人直接核查。"""
    db.execute("INSERT INTO pages VALUES(?,?,?)", (name, *stamp))
    for start, end, title, section, body in passages(path.read_bytes()):
        row = db.execute(
            "INSERT INTO spots(name,first,last,heading) VALUES(?,?,?,?)",
            (name, start, end, section or title),
        ).lastrowid
        readable = re.sub(r"\]\([^\n]*?\)", "]", body)
        columns = (path.stem + " " + title, section, readable)
        db.execute(
            "INSERT INTO words(rowid,title,head,body) VALUES(?,?,?,?)",
            [row, *(" ".join(terms(col)) for col in columns)],
        )


def update(db: sqlite3.Connection, root: Path, *, refresh: bool = False) -> dict:
    """只在主动查询时处理增量。缓存移走即可重建，原库始终只读。"""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='words'").fetchone():
        if sqlite3.sqlite_version_info < (3, 43, 0):
            raise ValueError("段落查询需要 SQLite 3.43 及以上。主题入口和日期查阅可直接使用。")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS pages(name TEXT PRIMARY KEY, modified INT, size INT);
            CREATE TABLE IF NOT EXISTS spots(id INTEGER PRIMARY KEY, name TEXT, first INT, last INT, heading TEXT);
            CREATE INDEX IF NOT EXISTS by_name ON spots(name);
            CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(title, head, body, content='', contentless_delete=1);
        """)
    fresh = {
        p.relative_to(root).as_posix(): (stat.st_mtime_ns, stat.st_size) for p, stat in notes(root)
    }
    prior = {name: (modified, size) for name, modified, size in db.execute("SELECT * FROM pages")}
    removed = prior.keys() - fresh.keys()
    changed = {p for p, stamp in fresh.items() if refresh or prior.get(p) != stamp}
    if changed or removed:
        with db:
            for name in sorted(removed | changed):
                db.execute(
                    "DELETE FROM words WHERE rowid IN (SELECT id FROM spots WHERE name=?)", (name,)
                )
                db.execute("DELETE FROM spots WHERE name=?", (name,))
                db.execute("DELETE FROM pages WHERE name=?", (name,))
                if name in changed:
                    _index_one(db, root / name, name, fresh[name])
    return dict(files=len(fresh), read=len(changed), removed=len(removed))


def _hit(path: Path, heading: str, text: str, exact: str = "") -> dict:
    """返回可直接打开的原件和精确摘录。候选相关度不表示事实已经确认。"""
    link = str(path) + ("#" + heading if heading else "")
    text = text.strip()
    begin = max(0, text.find(exact) - 90)
    excerpt = text[begin : begin + max(360, len(exact) + 90)]
    return {
        "file": path.as_posix(),
        "heading": heading,
        "excerpt": excerpt,
        "open": "obsidian://open?path=" + quote(link, safe=""),
    }


def literal(root: Path, phrase: str, view: str, limit: int) -> list[dict]:
    """查原话时按原文逐字匹配，包括单个汉字、标点或链接中的词。此操作不经过分词。"""
    matches = []
    for path, _ in sorted(notes(root, VIEWS.get(view, GROUPS))):
        if len(matches) >= limit:
            break
        raw = path.read_bytes()
        if phrase.encode("utf-8") not in raw:
            continue
        for _, _, title, section, body in passages(raw):
            heading = section or title
            if phrase in body or phrase in heading:
                matches.append(_hit(path, heading, body, phrase))
                break
    return matches


def search(
    db: sqlite3.Connection,
    root: Path,
    query: str,
    *,
    limit: int = 5,
    view: str = "all",
    exact: str = "",
) -> list[dict]:
    """按 BM25 取每篇最相关的一段。需要逐字匹配时，直接用原文核对。"""
    if exact and not query:
        return literal(root, exact, view, limit)
    keys = dict.fromkeys(terms(query))
    if not keys or limit <= 0:
        return []
    expression = " OR ".join('"' + t + '"' for t in keys)
    rows = db.execute(
        """
        SELECT s.name,s.first,s.last,s.heading,p.modified,p.size
        FROM words JOIN spots s ON words.rowid=s.id JOIN pages p ON p.name=s.name
        WHERE words MATCH ? ORDER BY rank
    """,
        (expression,),
    )
    found = {}
    for name, start, end, heading, mtime, size in rows:
        if name in found or (view in VIEWS and name.split("/")[0] not in VIEWS[view]):
            continue
        path = root / name
        with path.open("rb") as stream:
            live = os.fstat(stream.fileno())
            if (live.st_mtime_ns, live.st_size) != (mtime, size):
                raise ValueError(f"查询期间原稿已变化，请重新查询 · {path}")
            stream.seek(start)
            passage = stream.read(end - start).decode("utf-8-sig").strip()
        if exact and exact not in passage and exact not in heading:
            continue
        found[name] = _hit(path, heading, passage, exact)
        if len(found) >= limit:
            break
    return list(found.values())


def memory_root(installation: Path, project: str = '') -> tuple[Path, str]:
    from paos_installation import load_installation_descriptor
    from paos_registry import ProjectRegistry
    from paos_workstation import posix_windows_drive_locator

    descriptor = load_installation_descriptor(installation)
    if not project and descriptor.get("experience_root"):
        location = descriptor["experience_root"]
        collection = "personal"
    else:
        collection = project or "3005"
        location = ProjectRegistry(installation).read_record(collection)["root_path"]
    return Path(posix_windows_drive_locator(location)).resolve(), collection


def execute_memory(args: argparse.Namespace, installation: Path, *, readonly=False) -> dict:
    """沿登记项目读取。大范围语义检索仍可使用 search --scope experience。"""
    from datetime import date
    from paos_installation import load_installation_descriptor, effective_data_root
    root, collection = memory_root(installation, args.project)
    if args.date:
        day = date.fromisoformat(args.date)
        path = root / "Daily" / f"{day}.md"
        rows = [_hit(path, "", path.read_text("utf-8-sig"))] if path.is_file() else []
        return dict(ok=True, date=str(day), results=rows)
    if args.exact and not (args.query or args.refresh):
        return dict(
            ok=True, exact=args.exact, results=literal(root, args.exact, args.view, args.limit)
        )
    if not (args.query or args.exact or args.refresh):
        return dict(ok=True, home=(root / "HOME.md").as_posix(), topics=outline(root))
    if readonly:
        cache = ":memory:"
    else:
        data = effective_data_root(load_installation_descriptor(installation))
        cache = data / "exm" / f"passages-{collection}.sqlite3"
        cache.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cache)) as db:
        stats = update(db, root, refresh=args.refresh)
        results = search(
            db, root, args.query, view=args.view, exact=args.exact or "", limit=args.limit
        )
    return dict(
        ok=True,
        query=args.query,
        coverage=stats,
        results=results,
        note="结果为原文候选，当前决定请核对项目 INDEX。",
    )
