"""Read phase inputs from the registered Home. This command has no writers.

Unresolved Current task references select no business Task. The exact Tasks
section remains available for Home maintenance; explicit task IDs must resolve.
"""

from __future__ import annotations

import paos_inbox as inbox
import os
import re
from pathlib import Path
from urllib.parse import unquote

from paos_guide_paths import guide_path
from paos_todo import TodoProblem, parse_todo, task_header_id
from paos_workstation import posix_windows_drive_locator


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_NON_GUIDANCE_PAGES = {"readme.md", "system-overview.md", "migration-map.md", "extensions.md"}


def guidance_text(text, section="", *, ssot_only=False, original=False):
    """Select an original section and, in marked documents, its rule blocks."""
    headings, blocks = [], []
    fence = None
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        marker = _FENCE.match(line)
        if fence:
            if (marker and marker[1][0] == fence[1][0] and len(marker[1]) >= len(fence[1])
                    and not marker[2].strip()):
                start, _, rule = fence
                if rule:
                    blocks.append((start, "".join(lines[start + 1:index]).strip()))
                fence = None
            continue
        if marker:
            fence = (index, marker[1], marker[2].strip() == "paoe-ssot")
        elif heading := _HEADING.match(line):
            headings.append((index, len(heading[1]), heading[2]))
    if section:
        matches = [row for row in headings if row[2] == section]
        if len(matches) != 1:
            if original:
                raise ValueError("section_ambiguous" if matches else "section_missing")
            return ""
        start, level, _ = matches[0]
        end = next((i for i, n, _ in headings if i > start and n <= level), len(lines))
    else:
        start, end = 0, len(lines)
    if original:
        return "".join(lines[start:end]).rstrip()
    if not blocks and not (fence and fence[2]):
        if ssot_only:
            return ""
        return "".join(lines[start:end]).rstrip() if section else text
    result, previous = [], None
    for index, body in blocks:
        if start <= index < end and body:
            heading = next((i for i, _, _ in reversed(headings) if start <= i < index), None)
            if heading is not None and heading != previous:
                result.append(lines[heading].rstrip())
                previous = heading
            result.append(body)
    return "\n\n".join(result)


def guide_is_reference(path, roots):
    """Navigation and examples can be linked without injecting their prose."""
    for root in roots:
        if path.is_relative_to(root):
            rel = path.relative_to(root)
            return (path.name.lower() in _NON_GUIDANCE_PAGES
                    or any(p.lower() in {"starter", "examples"} for p in rel.parts[:-1]))
    return False


def _section(text, header):
    lines = text.splitlines(keepends=True)
    level = len(header) - len(header.lstrip("#"))
    start = next((i for i, line in enumerate(lines) if line.rstrip() == header), None)
    if start is None:
        return ""
    end = next(
        (i for i in range(start + 1, len(lines)) if re.match(r"^#{1," + str(level) + r"}\s", lines[i])),
        len(lines),
    )
    return "".join(lines[start:end]).rstrip()


def local_source(root, locator):
    """Resolve file locators without treating an HTTP reference as a local file."""
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", locator):
        return None
    raw = unquote(locator.split("#", 1)[0])
    return (root / posix_windows_drive_locator(raw)).resolve()


def _current_task(todo):
    states = {"task:" + task["id"]: task["state"] for task in todo["tasks"]}
    anchors = [
        ref for ref in todo["current"]["context_refs"]
        if ref.startswith("task:") and states.get(ref) not in ("done", "cancelled")
    ]
    if len(anchors) == 1 and anchors[0] in states:
        return anchors[0][5:], []
    return "", anchors


def read_current_task(home):
    path = Path(home["home_path"]) / "TODO.md"
    try:
        todo = parse_todo(path.read_text(encoding="utf-8-sig"))
    except (TodoProblem, OSError, UnicodeError) as exc:
        reason = exc.code if isinstance(exc, TodoProblem) else str(exc)
        return {"ok": False, "missing": [{"kind": "current", "path": str(path), "reason": reason}]}
    task_id, _ = _current_task(todo)
    return {"ok": True, "task_id": task_id}


def read_context(home, *, staff_number, reason="resume", task_id="", sources=(),
                 guide_root=None, workflow_root=None, stable=False):
    home_path = Path(home["home_path"])
    project = Path(home["project_root"]) if home["project_root"] else home_path
    guide_roots = []
    if guide_root is not None:
        root = Path(guide_root).resolve()
        guide_roots = [root, root.with_name("Guide-Experiment")]
    rooter = home["home_kind"] == "rooter"
    turn = reason in {"turn", "request"}
    documents, missing, references, omitted = [], [], [], []
    result = {
        "schema": "paoe-context/v1",
        "home_id": home["home_id"],
        "task_id": "" if stable else task_id,
        "reason": reason,
        "documents": documents,
        "missing": missing,
        "references": references,
        "omitted": omitted,
    }
    if turn:
        result["authority"] = (
            "以下 Current、Task 和角色是本次工作的当前依据。"
            "旧上下文中的 Current、Task、动作和角色仅用于追溯，后续工作以本段为准。"
        )
    seen = set()

    def read(kind, path, *, transform=None, optional=False, section=""):
        path = Path(path)
        issues = omitted if optional else missing
        try:
            if kind == "input" and inbox.address(path):
                raw, stamp = inbox.read(path)
                text = raw.decode("utf-8-sig").replace("\r\n", "\n")
                version = f"{stamp}:{len(raw)}"
            else:
                with path.open("r", encoding="utf-8-sig") as f:
                    text = f.read()
                    stat = os.fstat(f.fileno())
                    version = f"{stat.st_mtime_ns}:{stat.st_size}"
        except FileNotFoundError:
            # A queued reminder can arrive after the recipient has filed the mail.
            # Only a request may use that receipt. Explicit recovery still needs the original.
            if reason == "request" and kind == "input" and path.parent == home_path / "mailbox":
                from paos_input_cleanup import read_deleted

                receipt = read_deleted(home_path, "mail", path.stem, home["home_id"])
                if receipt and receipt["was_read"] and receipt["was_handled"]:
                    omitted.append({"kind": kind, "path": str(path), "reason": "mail_already_handled"})
                    return ""
            issues.append({"kind": kind, "path": str(path), "reason": "missing"})
            return ""
        except (OSError, UnicodeError) as exc:
            issues.append({"kind": kind, "path": str(path), "reason": str(exc)})
            return ""
        if kind in {"guide", "home_rules", "work_lead", "work_guidance"} or any(
                path.resolve().is_relative_to(root) for root in guide_roots):
            body = guidance_text(text, section)
        elif section:
            # Business originals include prose, even when they quote a rule block.
            try:
                body = guidance_text(text, section, original=True)
            except ValueError as exc:
                issues.append({"kind": kind, "path": str(path), "section": section, "reason": str(exc)})
                return ""
        else:
            body = transform(text) if transform else text
        if not body.strip():
            issues.append({"kind": kind, "path": str(path), "reason": "text_missing"})
        elif (kind, str(path), section) not in seen:
            seen.add((kind, str(path), section))
            documents.append(
                {
                    "kind": kind,
                    "path": str(path),
                    "body": body,
                    "version": version,
                    **({"section": section} if section else {}),
                }
            )
        return body if kind == "guide" else text

    if not turn:
        guide = read("guide", project / "AGENTS.md")
        if not rooter:
            read("home_rules", home_path / "AGENTS.md", optional=True)
            read("role", project / "TEAM.md", transform=lambda text: _section(text, "### " + staff_number))
            read("project", project / "INDEX.md")
        read("entry", home_path / "ENTRY.md")
    todo_path = home_path / "TODO.md"
    if stable:
        todo_text = read("pinned", todo_path, transform=lambda t: _section(t, "# Pinned"), optional=True)
    else:
        todo_text = read(
            "current", todo_path,
            transform=lambda t: "\n\n".join(
                part for part in ("" if turn else _section(t, "# Pinned"), _section(t, "# Current")) if part
            ),
        )
    related = []
    if todo_text:
        try:
            todo = parse_todo(todo_text)
        except TodoProblem as exc:
            missing.append({"kind": "current", "path": str(todo_path), "reason": exc.code})
        else:
            related = list(todo["current"].get("context_refs", []))
            if not task_id:
                task_id, anchors = _current_task(todo)
                if task_id and not stable:
                    result["task_id"] = task_id
                elif anchors and not task_id and not stable:
                    result["task_selection"] = {
                        "state": "unresolved",
                        "context_refs": anchors,
                    }
                    documents.append(
                        {
                            "kind": "task_recovery",
                            "path": str(todo_path),
                            "version": next(d["version"] for d in documents if d["kind"] == "current"),
                            "body": _section(todo_text, "# Tasks"),
                        }
                    )
            if task_id:
                task = next((t for t in todo["tasks"] if t["id"] == task_id), None)
                if not task:
                    missing.append({"kind": "task", "path": str(todo_path), "reason": "task_missing"})
                else:
                    if not stable:
                        rows = _section(todo_text, "# Tasks").splitlines(keepends=True)[1:]
                        start = next(i for i, row in enumerate(rows) if task_header_id(row) == task_id)
                        end = next((i for i in range(start + 1, len(rows)) if task_header_id(rows[i])),
                                   len(rows))
                        documents.append(
                            {
                                "kind": "task",
                                "path": str(todo_path),
                                "version": next(d["version"] for d in documents if d["kind"] == "current"),
                                "body": "".join(rows[start:end]).strip(),
                            }
                        )
                    related += task["source_refs"]
                    if any(ref.startswith("team-plan:") for ref in task["source_refs"]):
                        read("work_lead", project / "WORK-LEAD.md")
    if turn:
        references.extend(dict.fromkeys(ref for ref in related if not ref.startswith("task:")))
        entry = home_path / "ENTRY.md"
        navigation = [f"[本人 ENTRY](<{entry.as_posix()}>)"]
        if not rooter:
            navigation.append(f"[项目 INDEX](<{(project / 'INDEX.md').as_posix()}>)")
        if guide_roots:
            navigation.append(f"[System Guide](<{(guide_roots[0] / 'README.md').as_posix()}>)")
        navigation.append('按需查方法：`paos library search "问题"`')
        documents.append({"kind": "navigation", "path": str(entry),
                          "body": " · ".join(navigation), "version": "1"})
    else:
        background = re.search(r"\[共同背景\]\((?:<([^>]+)>|([^)]+))\)", guide)
        if background:
            locator = background.group(1) or background.group(2)
            path = local_source(project, locator)
            if path is None:
                missing.append({"kind": "background", "path": locator, "reason": "local_source_required"})
            else:
                read("background", path)
        else:
            missing.append({
                "kind": "background",
                "path": str(project / "AGENTS.md"),
                "reason": "background_locator_missing",
            })

    # Explicit inputs are required. Other external links remain references.
    documents_roots = [*guide_roots, *([Path(workflow_root).resolve()] if workflow_root else [])]
    for locator in dict.fromkeys([*sources, *related]):
        raw, _, anchor = locator.partition("#")
        candidate = None
        file_ref = raw.removeprefix("file:")
        if not re.match(r"^[\w-]+:", file_ref) or re.match(r"^[a-z]:[/\\]", file_ref, re.I):
            candidate = local_source(project, file_ref)
            if candidate is not None and guide_roots and candidate.parent == guide_roots[0]:
                candidate = guide_path(guide_roots[0], candidate.name)
        if candidate is not None and guide_is_reference(candidate, guide_roots):
            if locator not in references:
                references.append(locator)
            continue
        if turn:
            if raw.startswith("workflow:"):
                path = local_source(Path(workflow_root), raw.removeprefix("workflow:")) if workflow_root else None
                scoped = path is not None and path.is_relative_to(Path(workflow_root).resolve())
                if not scoped or path.suffix.lower() != ".md":
                    missing.append({"kind": "work_guidance", "path": locator, "reason": "workflow_original_required"})
                    continue
            else:
                path = candidate
                scoped = path is not None and path.suffix.lower() == ".md" and any(
                    path.is_relative_to(root) for root in documents_roots)
            if scoped:
                read("work_guidance", path, section=unquote(anchor),
                     optional=locator not in sources and not locator.startswith("workflow:"))
                continue
            if locator not in sources:
                continue
        if locator.startswith("mail:"):
            mid = locator.removeprefix("mail:").removesuffix(".md")
            path = (
                home_path / "mailbox" / (mid + ".md") if re.fullmatch(r"[A-Za-z0-9._-]+", mid) else None
            )
        elif re.match(r"^[a-z]+(?:-[a-z]+)*:", locator, re.I) and not re.match(
            r"^[a-z]:[/\\]", locator, re.I
        ):
            path = None
        else:
            path = candidate
        if path is None:
            references.append(locator)
            (missing if locator in sources else omitted).append(
                {"kind": "input", "path": locator, "reason": "requires_original_reader"}
            )
            continue
        if path.suffix.lower() not in {".md", ".txt"} or path.is_dir():
            references.append(locator)
            (missing if locator in sources else omitted).append(
                {"kind": "input", "path": locator, "reason": "text_original_required"}
            )
            continue
        read("input", path, optional=locator not in sources, section=unquote(anchor))
    result["ok"] = not missing
    return result
