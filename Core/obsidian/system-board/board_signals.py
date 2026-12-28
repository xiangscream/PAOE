"""Append-only local signal log for the System board.

The log lives under the installation Data root, outside the vault.  It stores
compact observed changes of the board snapshot plus new human annotations.
Readers use a monotonically increasing sequence cursor or observed/occurred
timestamps.  Snapshot comparison is persistent: the first observation only
seeds a baseline, reopening does not replay old state, and changes that happen
while the board is hidden appear as one net difference next time it is read.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout

LOG_SCHEMA = "paoe-board-signal/v1"
READ_SCHEMA = "paoe-board-signal-read/v1"
STATE_SCHEMA = "paoe-board-signal-state/v1"
STATE_FILE = "signals.state.json"
LOG_FILE = "signals.jsonl"
ANNOTATION_FILES = ("Works/作品意图.md", "Works/作品批注.md")
TASK_FIELDS = ("title", "state", "waiting", "plan", "present", "work", "artifact_ref", "intent")
PERSON_FIELDS = ("pid", "id", "staff", "role", "focus", "presence", "error")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _iso_from_ns(value: int | None) -> str | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value / 1_000_000_000, timezone.utc).isoformat(
        timespec="milliseconds"
    )


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.astimezone()


def _sha_stamp(path: Path) -> str | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return f"{stat.st_mtime_ns}-{stat.st_size}"


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
    os.replace(handle.name, path)


def _normalize_links(value: Any) -> list[dict[str, Any]]:
    rows = []
    for item in value or []:
        if isinstance(item, dict):
            rows.append(
                {key: item.get(key) for key in ("home", "task", "kind") if key in item}
            )
    return sorted(rows, key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))


def _task_view(item: dict[str, Any]) -> dict[str, Any]:
    result = {key: item.get(key) for key in TASK_FIELDS}
    result["links"] = _normalize_links(item.get("links"))
    return result


def _person_view(item: dict[str, Any]) -> dict[str, Any]:
    return {key: item.get(key) for key in PERSON_FIELDS}


class BoardSignals:
    """Persist and read board signals without touching board/business writes."""

    def __init__(self, data_root: str | Path):
        self.directory = Path(data_root) / "runtime" / "system-board"
        self.path = self.directory / LOG_FILE
        self.state_path = self.directory / STATE_FILE

    @staticmethod
    def active_collaborators(path, roots, people, files) -> list[str]:
        """Use already visible task references and current sessions. No extra Home reads."""
        from paos_work_guard import references
        return sorted({person['staff'] for who, person in people.items()
                       if who in files and person.get('presence') == 'active'
                       and any(references(path, person['pid'], roots, files[who].parent,
                                          item['present'], item['intent']['links'])
                               for item in person['tasks'])})

    # ----- reading -----------------------------------------------------
    def _iter_events(self):
        if not self.path.is_file():
            return
        with self.path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)

    def _last_seq(self) -> int:
        last = 0
        for event in self._iter_events():
            last = max(last, int(event.get("seq", 0)))
        return last

    def read(
        self,
        *,
        after: int = 0,
        since: str | None = None,
        until: str | None = None,
        limit: int | None = None,
        time_field: str = "observed",
        kinds: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        if time_field not in {"observed", "occurred"}:
            raise ValueError("time_field 只能是 observed 或 occurred")
        start, end = _parse_time(since), _parse_time(until)
        allowed = set(kinds or ())
        rows = []
        cursor = int(after)
        for event in self._iter_events():
            seq = int(event.get("seq", 0))
            if seq <= int(after):
                continue
            if allowed and event.get("kind") not in allowed:
                continue
            stamp = _parse_time(event.get(time_field + "_at"))
            if start and (stamp is None or stamp < start):
                continue
            if end and (stamp is None or stamp > end):
                continue
            rows.append(event)
            cursor = seq
            if limit is not None and len(rows) >= limit:
                break
        return {
            "ok": True,
            "schema": READ_SCHEMA,
            "path": str(self.path),
            "events": rows,
            "count": len(rows),
            "next_cursor": cursor,
        }

    def status(self) -> dict[str, Any]:
        count = 0
        cursor = 0
        first = last = None
        for event in self._iter_events():
            count += 1
            cursor = max(cursor, int(event.get("seq", 0)))
            first = first if first is not None else event.get("observed_at")
            last = event.get("observed_at") or last
        return {
            "ok": True,
            "schema": READ_SCHEMA,
            "path": str(self.path),
            "state_path": str(self.state_path),
            "exists": self.path.is_file(),
            "event_count": count,
            "next_cursor": cursor,
            "first_observed_at": first,
            "last_observed_at": last,
        }

    # ----- writing -----------------------------------------------------
    def _load_state(self) -> dict[str, Any] | None:
        if not self.state_path.is_file():
            return None
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _empty_state(self) -> dict[str, Any]:
        return {
            "schema": STATE_SCHEMA,
            "cursor": self._last_seq(),
            "snapshot_initialized": False,
            "people": {},
            "tasks": {},
            "annotations": {},
            "annotation_files": {},
        }

    def _next_seq(self, state: dict[str, Any]) -> int:
        state["cursor"] = int(state.get("cursor", 0)) + 1
        return state["cursor"]

    def _append(self, state: dict[str, Any], events: list[dict[str, Any]]) -> None:
        if not events:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")

    @staticmethod
    def _snapshot_views(snapshot: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        people: dict[str, Any] = {}
        tasks: dict[str, Any] = {}
        for person in snapshot.get("people") or []:
            if not isinstance(person, dict) or not person.get("id"):
                continue
            home = str(person["id"])
            people[home] = _person_view(person)
            for task in person.get("tasks") or []:
                if not isinstance(task, dict) or not task.get("id"):
                    continue
                tasks[home + "/" + str(task["id"])] = _task_view(task)
        return people, tasks

    @staticmethod
    def _mtime(snapshot: dict[str, Any], home: str) -> tuple[str | None, str]:
        path = (snapshot.get("watch") or {}).get(home)
        if not path:
            return None, "unknown"
        try:
            stamp = Path(path).stat().st_mtime
            return _iso_from_ns(int(stamp * 1_000_000_000)), "todo_mtime"
        except OSError:
            return None, "unknown"

    def _diff_snapshot(
        self, snapshot: dict[str, Any], state: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
        people, tasks = self._snapshot_views(snapshot)
        old_people = state.get("people") or {}
        old_tasks = state.get("tasks") or {}
        events: list[dict[str, Any]] = []
        observed = _now()
        for home in sorted(set(old_people) | set(people)):
            before, after = old_people.get(home), people.get(home)
            if before == after:
                continue
            # Presence/role changes do not have a trustworthy occurrence time;
            # a TODO mtime belongs to task writes, not to this member event.
            occurred, basis = None, "unknown"
            action = "added" if before is None else "removed" if after is None else "changed"
            event = {
                "kind": "member",
                "action": action,
                "observed_at": observed,
                "occurred_at": occurred,
                "occurred_basis": basis,
                "home": home,
                "before": before,
                "after": after,
            }
            if action == "changed":
                event["changes"] = {
                    key: {"before": before.get(key), "after": after.get(key)}
                    for key in PERSON_FIELDS
                    if before.get(key) != after.get(key)
                }
            events.append(event)
        for key in sorted(set(old_tasks) | set(tasks)):
            before, after = old_tasks.get(key), tasks.get(key)
            if before == after:
                continue
            home = key.split("/", 1)[0]
            occurred, basis = self._mtime(snapshot, home)
            action = "added" if before is None else "removed" if after is None else "changed"
            event = {
                "kind": "task",
                "action": action,
                "observed_at": observed,
                "occurred_at": occurred,
                "occurred_basis": basis,
                "home": home,
                "task": key.split("/", 1)[1],
                "title": (after or before or {}).get("title"),
                "state": (after or before or {}).get("state"),
                "before": before,
                "after": after,
            }
            if action == "changed":
                changes = {}
                for field in TASK_FIELDS:
                    if before.get(field) != after.get(field):
                        changes[field] = {"before": before.get(field), "after": after.get(field)}
                old_links, new_links = before.get("links") or [], after.get("links") or []
                if old_links != new_links:
                    changes["links"] = {
                        "added": [item for item in new_links if item not in old_links],
                        "removed": [item for item in old_links if item not in new_links],
                    }
                event["changes"] = changes
            events.append(event)
        return events, people, tasks

    def _read_annotation_rows(
        self, roots: dict[str, Path], state: dict[str, Any] | None = None,
        *, force: bool = False,
    ) -> list[tuple[str, dict[str, Any]]]:
        from feedback import entries

        stamps = state.setdefault("annotation_files", {}) if state is not None else {}
        rows = []
        for pid, root in sorted(roots.items()):
            for relative in ANNOTATION_FILES:
                key = pid + "/" + relative
                path = Path(root) / relative
                stamp = _sha_stamp(path)
                if not force and state is not None and stamps.get(key) == stamp:
                    continue
                if state is not None:
                    stamps[key] = stamp
                if not path.is_file():
                    continue
                try:
                    for row in entries(path):
                        if isinstance(row, dict) and row.get("id"):
                            rows.append((pid, row))
                except (OSError, ValueError, TypeError):
                    continue
        return rows

    def _annotation_events(
        self, rows: list[tuple[str, dict[str, Any]]], state: dict[str, Any], observed: str
    ) -> list[dict[str, Any]]:
        seen = state.setdefault("annotations", {})
        events = []
        for pid, row in sorted(rows, key=lambda pair: (str(pair[1].get("at") or ""), str(pair[1].get("id") or ""))):
            ident = str(row.get("id") or "")
            if not ident or ident in seen:
                continue
            event = {
                "kind": "annotation",
                "action": "added",
                "observed_at": observed,
                "occurred_at": row.get("at"),
                "occurred_basis": "annotation_at",
                "id": ident,
                "project": pid,
                "annotation_kind": row.get("kind"),
                "text": row.get("text"),
                "work": row.get("work"),
                "anchor": row.get("anchor"),
                "to": list(row.get("to") or []),
                "notify": list(row.get("notify") or []),
                "tasks": list(row.get("tasks") or []),
                "previous": row.get("previous") or "",
                "approved": row.get("approved") or "",
                "target": row.get("target") or {},
            }
            seen[ident] = {"project": pid, "at": row.get("at")}
            events.append(event)
        return events

    def _collect_annotations(
        self, roots: dict[str, Path], state: dict[str, Any], observed: str,
        *, seed_only: bool = False, force: bool = False,
    ) -> list[dict[str, Any]]:
        rows = self._read_annotation_rows(roots, state, force=force)
        if seed_only:
            seen = state.setdefault("annotations", {})
            for pid, row in rows:
                if row.get("id"):
                    seen.setdefault(str(row["id"]), {"project": pid, "at": row.get("at")})
            return []
        return self._annotation_events(rows, state, observed)

    def observe(self, snapshot: dict[str, Any], roots: dict[str, Path], *, changed: set[str] | None = None) -> None:
        """Record one visible snapshot; the first call only establishes state."""
        self.directory.mkdir(parents=True, exist_ok=True)
        with layout.editing(self.path):
            state = self._load_state() or self._empty_state()
            observed = _now()
            if not state.get("snapshot_initialized"):
                state["people"], state["tasks"] = self._snapshot_views(snapshot)
                state["snapshot_initialized"] = True
                state["annotations"] = {}
                state["annotation_files"] = {}
                self._collect_annotations(roots, state, observed, seed_only=True, force=True)
                _atomic_json(self.state_path, state)
                return
            # A second window may have advanced the shared baseline. Only
            # fresh TODO reads can replace that window's task records.
            if changed is None:
                events, people, tasks = self._diff_snapshot(snapshot, state)
                events.extend(self._collect_annotations(roots, state, observed))
            else:
                current = [p for p in snapshot["people"] if p["id"] in changed]
                previous = {
                    "people": {h: p for h, p in state["people"].items() if h in changed},
                    "tasks": {k: t for k, t in state["tasks"].items() if k.partition("/")[0] in changed},
                }
                events, updated, items = self._diff_snapshot(dict(snapshot, people=current), previous)
                people, tasks = state["people"], state["tasks"]
                people.update(updated)
                for key in previous["tasks"]:
                    del tasks[key]
                tasks.update(items)
            if not events:
                return
            for event in events:
                event["seq"] = self._next_seq(state)
            self._append(state, events)
            state["people"], state["tasks"] = people, tasks
            _atomic_json(self.state_path, state)

    def annotation(self, pid: str, row: dict[str, Any], roots: dict[str, Path]) -> None:
        """Append one annotation after feedback writes it; id is the dedupe key."""
        if not row.get("id"):
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        with layout.editing(self.path):
            state = self._load_state() or self._empty_state()
            if not state.get("annotations"):
                self._collect_annotations(roots, state, _now(), seed_only=True, force=True)
                state.setdefault("annotations", {}).pop(str(row["id"]), None)
            observed = _now()
            events = self._annotation_events([(pid, row)], state, observed)
            if not events:
                return
            for event in events:
                event["seq"] = self._next_seq(state)
            self._append(state, events)
            _atomic_json(self.state_path, state)


def _data_root(installation_file: str | None) -> Path:
    install = Path(
        installation_file
        or os.environ.get("PAOS_INSTALLATION_FILE")
        or Path.home() / ".paos/installation.json"
    ).expanduser()
    descriptor = json.loads(install.read_text(encoding="utf-8-sig"))
    return Path(descriptor["data_root"]).expanduser()


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-file")
    parser.add_argument("--data-root")
    commands = parser.add_subparsers(dest="action", required=True)
    read = commands.add_parser("read")
    read.add_argument("--after", type=int, default=0)
    read.add_argument("--since")
    read.add_argument("--until")
    read.add_argument("--limit", type=int)
    read.add_argument("--time-field", choices=("observed", "occurred"), default="observed")
    read.add_argument("--kind", action="append", default=[])
    commands.add_parser("status")
    args = parser.parse_args(argv)
    root = Path(args.data_root) if args.data_root else _data_root(args.installation_file)
    signals = BoardSignals(root)
    if args.action == "status":
        result = signals.status()
    else:
        result = signals.read(
            after=args.after, since=args.since, until=args.until, limit=args.limit,
            time_field=args.time_field, kinds=args.kind,
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
