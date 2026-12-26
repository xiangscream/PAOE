"""Prepare new inboxes and switch existing Homes offline.

Existing recipients need paused writers and a backup for migration.

check only inspects. apply commits the full snapshot before publishing the
selector. A retry removes matching old inputs only. rollback exports current
facts (including post-switch changes) before retiring the selector.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import paos_inbox as inbox
from paos_attention_service import resolve_home_by_registry
from paos_data_paths import data_root, project_scope, rooter_scope
from paos_mail import _atomic_create, parse_mail_frontmatter
from paos_notice import _parse_notice_text, export_input


def inputs(home):
    """Ignore onboarding READMEs, receiver code, and retired historical trees."""
    legacy = set()
    for area, names in (("notices", ("read", "claimed", "handled", "deleted",
                                     "activation", "organization")),
                        ("mailbox", ("handled", "archived", "deleted"))):
        base = home / area
        originals = "*.md" if area == "mailbox" else "notice-*.md"
        patterns = [originals] + [
            f".{name}/*/*.json" if name in ("activation", "organization")
            else f".{name}/*.json" for name in names]
        for pattern in patterns:
            for path in base.glob(pattern):
                if path.is_symlink() or not path.resolve().is_relative_to(home):
                    raise ValueError(f"Unexpected input location: {path}")
                if not path.is_file():
                    continue
                if pattern == "notice-*.md":
                    item = _parse_notice_text(path.read_text(encoding="utf8"), path=path)
                    if item["source_kind"] == "mail":
                        legacy.add(item["source_ref"])
                if pattern == "*.md":
                    meta = parse_mail_frontmatter(path.read_text(encoding="utf-8-sig"))
                    if not meta.get("message_id") and not legacy.intersection(
                            (path.stem, path.name, "legacy-mail-file:" + path.name,
                             "rooter-mail-file:" + path.name)):
                        if path.name.lower() == "readme.md" and not meta.get("schema"):
                            continue
                        raise ValueError(f"Unidentified mailbox document, inspect before switching: {path}")
                yield path.relative_to(home).as_posix(), path


def snapshot(home):
    rows = {}
    for key, path in inputs(home):
        raw = path.read_bytes()
        if key.endswith(".json"):
            json.loads(raw)
        rows[key] = (raw, path.stat().st_mtime_ns)
    return rows


def stored(home, db):
    with inbox.connect(home, db) as conn:
        return {k: (raw, stamp) for k, raw, stamp in
                conn.execute("SELECT locator, content, modified FROM facts")}


def stage(home, db, rows):
    db.parent.mkdir(parents=True, exist_ok=True)
    if not db.exists():
        # Concurrent initializations must not remove another staging file
        # or replace a database published by the other writer.
        with tempfile.TemporaryDirectory(dir=db.parent) as tmp:
            temporary = Path(tmp) / db.name
            with closing(sqlite3.connect(temporary)) as conn, conn:
                conn.executescript(inbox.TABLES)
                conn.execute("INSERT INTO owner VALUES(?,?)", (str(home), inbox.SCHEMA))
                conn.executemany("INSERT INTO facts VALUES(?,?,?)",
                                 ((k, *v) for k, v in rows.items()))
            try:
                if os.name == "nt":
                    temporary.rename(db)
                else:
                    os.link(temporary, db)
            except FileExistsError:
                # Verify the winning writer's owner and bytes below.
                pass
    if stored(home, db) != rows:
        raise ValueError("Staged inbox differs from source. Keep both and check the backup.")


def publish_selector(directory, home, db):
    """Store the final address even when the Home itself is still staged."""
    location = os.path.relpath(db, home) if db.drive == home.drive else str(db)
    if not _atomic_create(directory / inbox.MARKER,
                          json.dumps({"schema": inbox.SCHEMA, "database": location})):
        raise ValueError("Home selector changed during setup")


def prepare_new(directory, home, project, installation):
    """Prepare empty storage before a newly registered recipient becomes visible.

    An interrupted publication may leave an empty database. Reuse it only
    after checking its final owner and contents. Never import old mail here.
    """
    home = home.resolve()
    vault = Path(project["root_path"]).resolve()
    if home != vault / "Workstations" / home.name:
        raise ValueError("Recipient must be in the registered project")
    db = (data_root(installation) / "mail" / project_scope(project["id"])
          / "inbox" / (home.name + ".sqlite3")).resolve()
    if db.is_relative_to(vault):
        raise ValueError("Inbox Data must be outside the project vault")
    stage(home, db, {})
    publish_selector(directory, home, db)


def migrate(home: Path, db: Path, action="check"):
    home, db = home.resolve(), db.resolve()
    if not (home / "TODO.md").is_file() or db.is_relative_to(home):
        raise ValueError("Expected an existing Home and a separate Data root")
    marker = home / inbox.MARKER
    selected = inbox.database(home)
    if selected and selected != db:
        raise ValueError("Selected inbox differs from registered Data location")
    rows = stored(home, db) if selected else snapshot(home)
    result = {"home": home.name, "action": action, "selected": bool(selected),
              "facts": len(rows), "mail": sum(k.startswith("mailbox/") and k.endswith(".md") for k in rows),
              "receipts": sum(k.startswith("notices/notice-") for k in rows)}
    if action == "check":
        return result
    if action == "apply":
        if not selected:
            stage(home, db, rows)
            if snapshot(home) != rows:
                raise ValueError("Input changed while staging. Pause writers and recheck.")
            publish_selector(home, home, db)
        pending = list(inputs(home))
        for key, path in pending:
            if key not in rows or path.read_bytes() != rows[key][0]:
                raise ValueError(f"Legacy input changed. Preserve both: {path}")
        # Keep the legacy source identities until the last body has exited.
        for key, path in reversed(pending):
            if path.read_bytes() != rows[key][0]:
                raise ValueError(f"Input changed during switch: {path}")
            path.unlink()
        return dict(result, selected=True)
    if action != "rollback":
        raise ValueError(action)
    if not selected:
        return result
    for key, (raw, stamp) in rows.items():
        path = home / key
        if (not path.resolve().is_relative_to(home) or
                Path(key).parts[0] not in ("mailbox", "notices")):
            raise ValueError(f"Invalid recipient locator: {key}")
        payload = export_input(path, raw)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(path.suffix + ".restoring")
            temp.write_bytes(payload)
            os.utime(temp, ns=(stamp, stamp))
            temp.rename(path)
        if path.read_bytes() != payload:
            raise ValueError(f"Rollback would overwrite a changed input: {path}")
    restored = snapshot(home)
    if (stored(home, db) != rows or set(restored) != set(rows)
            or any(restored[k][0] != export_input(home / k, raw) for k, (raw, _) in rows.items())):
        raise ValueError("Concurrent change during rollback, selector retained")
    marker.unlink()
    db.rename(db.with_name(db.name + ".rolled-back-" + str(os.stat(home).st_mtime_ns)))
    return dict(result, selected=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-file", type=Path, required=True)
    parser.add_argument("--home", required=True)
    parser.add_argument("action", choices=("check", "apply", "rollback"))
    args = parser.parse_args()
    ref = resolve_home_by_registry(args.home, installation_file=str(args.installation_file))
    scope = rooter_scope() if ref["home_kind"] == "rooter" else project_scope(ref["project_id"])
    db = data_root(args.installation_file) / "mail" / scope / "inbox" / (ref["home_id"] + ".sqlite3")
    print(json.dumps(migrate(Path(ref["home_path"]), db, args.action), ensure_ascii=False))


if __name__ == "__main__":
    main()
