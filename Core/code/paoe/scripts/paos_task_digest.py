"""Project the content journal onto current registered TODOs. Never consume or store snapshots."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re

from paos_content import read_changes_db
from paos_content_watch import ContentScope
from paos_note import ENTRY
from paos_todo import read_todo, TodoProblem


def _utc(stamp):
    value = datetime.fromisoformat(stamp)
    # SQLite CURRENT_TIMESTAMP is UTC, task log headings carry their own offset.
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _window(data, since, after):
    """Read the boundary and last event per original in one brief read transaction."""
    end = datetime.now(timezone.utc).replace(microsecond=0)
    if after is None:
        match = re.fullmatch(r"([1-9]\d*)([mhd])", since or "2h")
        if not match:
            raise ValueError("--since 用正整数和 m、h 或 d，例如 2h")
        seconds = int(match[1]) * {"m": 60, "h": 3600, "d": 86400}[match[2]]
        if seconds > end.timestamp():
            raise ValueError("--since 超出事件时间范围")
        start = end - timedelta(seconds=seconds)
    elif after < 0:
        raise ValueError("--after-seq 不能为负")
    else:
        start = None

    with read_changes_db(data) as db:
        if db is None:
            return start, end, []
        db.execute("BEGIN")
        if after:
            row = db.execute("SELECT recorded_at FROM changes WHERE seq<=? ORDER BY seq DESC LIMIT 1",
                             (after,)).fetchone()
            if row:
                start = _utc(row[0])
        # Sequence is authoritative for --after-seq. Its timestamp only bounds log headings.
        cutoff = start.strftime("%Y-%m-%d %H:%M:%S") if after is None else ""
        rows = db.execute("""
            SELECT locator, max(seq) AS seq, recorded_at FROM changes
            WHERE seq > ? AND recorded_at >= ?
            GROUP BY locator ORDER BY seq DESC
        """, (after or 0, cutoff)).fetchall()
    return start, end, rows


# Only a deliberately shared, anchored result is eligible. Never return a Pinned section
# or scan to an arbitrary later anchor; the next line may be private.
_ASSISTANCE = re.compile(
    r"^### (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})) · 临时协助\n"
    r"\n?[^\s#>\x60~^<][^\n]*\n\n\^visible-[\w-]+$", re.M)


def _assistance(pinned):
    """Ignore examples in Markdown fences and hidden notes. Keep original block offsets."""
    fence = ""
    comment_end = ""
    offset = 0
    for line in pinned.splitlines(keepends=True):
        pos = offset
        offset += len(line)
        marker = re.match(r"^(\x60{3,}|~{3,})(.*)$", line.lstrip())
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif comment_end:
            if comment_end in line:
                comment_end = ""
        elif marker:
            fence = marker[1]
        elif "<!--" in line and line.rfind("<!--") > line.rfind("-->"):
            comment_end = "-->"
        elif line.count("%%") % 2:
            comment_end = "%%"
        elif match := _ASSISTANCE.match(pinned, pos):
            if "<!--" in match[0] or "%%" in match[0]:
                continue  # Even a shared result must not expose inline private comments.
            try:
                at = _utc(match[1])
            except ValueError:
                continue
            yield at, {"task": None, "kind": "assistance", "text": match[0]}


def _blocks(doc, start, end):
    """Merge dated entries without attaching a temporary result to the current task."""
    found = [(at, item) for at, item in _assistance(doc["pinned"])
             if (start is None or at >= start) and at <= end]
    for task in doc["tasks"]:
        text = task.get("body", "")
        heads = list(ENTRY.finditer(text))
        for i, head in enumerate(heads):
            if not head.group().startswith("### "):
                continue
            stop = heads[i+1].start() if i+1 < len(heads) else len(text)
            block = text[head.start():stop].strip()
            token = block.split(None, 2)[1]
            try:
                at = _utc(token)
            except ValueError:
                continue  # Other handwritten headings are not dated task log entries.
            if (start is None or at >= start) and at <= end:
                # Personal task logs end at their anchor. Later handwritten text is not part of the entry.
                anchor = re.search(r"^\^[\w-]+[ \t]*$", block, re.M)
                if anchor:
                    block = block[:anchor.end()]
                found.append((at, {"task": task["id"], "text": block}))
    return [item for _, item in sorted(found, key=lambda pair: pair[0], reverse=True)]


def digest(installation, args):
    """Prefer the roster to long excerpts. Report omitted material, never advance a cursor."""
    if args.max_chars < 512:
        raise ValueError("--max-chars 至少为 512")
    scope = ContentScope(installation)
    if args.project is not None and args.project not in scope.projects:
        raise ValueError("没有这个登记项目")
    start, end, rows = _window(scope.data, args.since, args.after_seq)
    members, artifacts = [], []
    result = dict(ok=True, since=start.isoformat() if start else None, until=end.isoformat(),
                  truncated=False, member_count=0, artifact_count=0, members=members, artifacts=artifacts)

    def fits():
        if len(json.dumps(result, ensure_ascii=False, indent=2)) <= args.max_chars:
            return True
        result["truncated"] = True
        return False

    # A journal locator is evidence of a change, never authority to read an arbitrary path.
    changed = []
    works = []
    for row in rows:
        path = Path(row["locator"])
        if not path.is_absolute() or ".." in path.parts:
            continue
        identity = scope.todos.get(path)
        if args.project and not path.is_relative_to(scope.projects[args.project]):
            continue
        if args.project and identity and identity[0] != args.project:
            continue
        if not scope.allows(path):
            continue
        event = dict(seq=row["seq"], recorded_at=_utc(row["recorded_at"]).isoformat())
        if identity:
            project, owner = identity
            changed.append((path, dict(home=owner, project=project, **event)))
        else:
            works.append(dict(path=str(path), **event))
    result.update(member_count=len(changed), artifact_count=len(works))
    for _, member in changed:
        members.append(member)
        if not fits():
            members.pop()
            break
    logs = []
    for path, member in changed[:len(members)]:
        try:
            doc = read_todo(path)
        except TodoProblem as error:
            member["error"] = error.code
        else:
            if (doc["project_id"], doc["home_id"]) != (member["project"], member["home"]):
                member["error"] = "todo_identity_mismatch"
            else:
                member["current"] = {k: v for k, v in doc["current"].items()
                                     if v and k not in ("context_refs", "result_refs")}
                member["blocks"] = []
        if not fits():
            for key in ("current", "blocks", "error"):
                member.pop(key, None)
            continue
        if "blocks" in member:
            logs.append((member, _blocks(doc, start, end)))
    # Keep a long first entry from hiding other seats or the paths of changed work.
    for item in works:
        artifacts.append(item)
        if not fits():
            artifacts.pop()
            break
    for member, blocks in logs:
        for block in blocks:
            member["blocks"].append(block)
            if not fits():
                # Preserve a readable prefix if possible, including JSON escaping and indentation.
                text = block["text"]
                lo, hi = 0, min(len(text), args.max_chars)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    block["text"] = text[:mid] + "…"
                    if fits():
                        lo = mid
                    else:
                        hi = mid - 1
                if lo:
                    block["text"] = text[:lo] + "…"
                else:
                    member["blocks"].pop()
                break
    return result
