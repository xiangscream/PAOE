"""Read phase inputs from the registered Home. This command has no writers.

Unresolved Current task references select no business Task. The exact Tasks
section remains available for Home maintenance; explicit task IDs must resolve.
"""

from __future__ import annotations

import paos_inbox as inbox
from collections.abc import Callable, Iterable
import os
import re
from pathlib import Path
from urllib.parse import unquote

from paos_guide_paths import guide_path
from paos_note import latest, note_of
from paos_todo import TodoProblem, parse_todo, task_beginnings
from paos_workstation import posix_windows_drive_locator


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_NON_GUIDANCE_PAGES = {"readme.md", "system-overview.md", "migration-map.md", "extensions.md"}


def guidance_text(text, section="", *, ssot_only=False, original=False, journal=False):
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
        if journal and not section:
            # An unanchored journal has a lead and appended level-two entries.
            # Never promote an entire change history into recovery contacts.
            entries = [i for i, level, _ in headings if level == 2]
            if len(entries) > 2:
                return "".join(lines[:entries[0]] + lines[entries[-2]:]).rstrip()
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


_STAFF_REF = re.compile(r"(?<![A-Za-z0-9])S\d{2,}(?![A-Za-z0-9])")


def _staff_in_heading(heading):
    match = re.search(r"(?i)(?<![A-Za-z0-9])s(\d{2,})(?![A-Za-z0-9])", heading)
    return "S" + match.group(1) if match else ""


def _staff_line_refs(line):
    """Find staff IDs in prose, not in link destinations or file paths."""
    line = re.sub(r"\]\((?:<[^>]+>|[^)]*)\)", "]", line)
    refs = []
    for token in line.split():
        clean = token.strip("[](){}<>.,;:，。；：、")
        if "/" in clean or "\\" in clean or clean.lower().endswith((".md", ".txt")):
            if not re.match(r"^(?:assign|wait-for|mail|task|team|stage|fact):", clean, re.I):
                continue
        refs.extend(_STAFF_REF.findall(clean))
    return refs


def _team_entries(text: str) -> list[dict]:
    """沿原稿标出的工号恢复分工。已交接的旧职责不再列为活动人选。"""
    from paos_directory import role, sections
    entries = []
    for group, heading, fields in sections(text):
        staff = _staff_in_heading(heading)
        if not staff:
            continue
        status = ("已交接" if group=="已交接成员" else fields.get("成员状态", "")).rstrip("。")
        active = not status or bool(re.search(r"(?<![不未非])(?:在队|在岗)",status))
        duty = role(fields, group) or fields.get("说明","")
        entries.append({
            "staff": staff, "active": active, "status": status or "在队",
            "duty": duty.rstrip("。"),
            "harness": (fields.get("Harness") or fields.get("运行端") or "").rstrip("。"),
            "contact": (fields.get("工位与联系") or fields.get("工位") or fields.get("原工位") or "").rstrip("。"),
        })
    return entries


def _project_profiles(text):
    """Read the generated PROJECTS.md roster when it is present; never infer staff IDs."""
    profiles, project = {}, ""
    for line in text.splitlines():
        if line.startswith("## "):
            project = ""
        project_match = re.search(r"项目\s*(\d+)", line)
        if project_match:
            project = project_match.group(1)
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells:
            continue
        staff = _STAFF_REF.search(cells[0])
        if not staff:
            continue
        def plain(cell):
            return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cell).strip()
        entry = re.search(r"\]\(<?([^)>]+)>?\)", cells[0])
        todo = re.search(r"\]\(<?([^)>]+)>?\)", cells[-1]) if len(cells) > 3 else None
        contact = " · ".join(
            value for value in (
                cells[0],
                cells[-1] if len(cells) > 3 else "",
            ) if value
        )
        profiles[staff.group(0)] = {
            "staff": staff.group(0),
            "project": project or "未注明",
            "status": next((s for s in ("暂停","已交接","备用") if len(cells)>2 and " · "+s in cells[2]),"名册未注明"),
            "duty": plain(cells[1]) if len(cells) > 1 else "",
            "harness": plain(cells[2]) if len(cells) > 2 else "",
            "contact": contact,
            "entry": entry.group(1) if entry else "",
            "todo": todo.group(1) if todo else "",
        }
    return profiles


def _roster_path(project, guide_root):
    candidates = [project / "PROJECTS.md"]
    if guide_root is not None:
        candidates.append(Path(guide_root).resolve().parent / "PROJECTS.md")
    return next((path for path in candidates if path.is_file()), candidates[0])


def _linked_task_texts(text, home_path, project=None, *, already_read=None):
    """Read explicit project-local links from the focused Task, keeping their sections.

    Ordinary prose links are relative to the Home TODO first and may also use
    the project root. Explicit cross-project sources stay on the original
    source-ref read path; a prose link may never escape the project root.
    """
    home_path = Path(home_path).resolve()
    project = Path(project or home_path).resolve()
    texts, missing = [], []
    for match in re.finditer(r"\[[^\]]*\]\((?:<([^>]+)>|([^)]+))\)", text):
        raw = (match.group(1) or match.group(2) or "").strip()
        if not raw or raw.startswith(("#", "//")):
            continue
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", raw) and not re.match(r"^[A-Za-z]:[/\\]", raw):
            continue
        filename, _, anchor = raw.partition("#")
        paths = [local_source(base, filename) for base in (home_path, project)]
        path = next(
            (
                candidate for candidate in paths
                if candidate is not None
                and candidate.resolve().is_relative_to(project)
                and candidate.is_file()
            ),
            None,
        )
        if path is not None and path == already_read:
            continue
        if path is None:
            if filename.lower().endswith((".md", ".txt")):
                missing.append(raw)
            continue
        try:
            if path.suffix.lower() not in {".md", ".txt"} or path.stat().st_size > 2_000_000:
                continue
            body = path.read_text(encoding="utf-8-sig")
            try:
                texts.append(guidance_text(body, unquote(anchor), original=True, journal=True))
            except ValueError:
                missing.append(raw)
        except (OSError, UnicodeError):
            missing.append(raw)
    return texts, missing


def _structured_refs(refs):
    """Split explicit assignment refs from ordinary prose references."""
    contracts, raw = [], []
    for ref in refs:
        if ref.startswith(("assign:", "team-member:")):
            # Only the assignee segment names a person. A legacy Home suffix
            # and the task title are not staff numbers.
            staff = ref.split(":", 1)[1].partition("/")[0]
            if _STAFF_REF.fullmatch(staff):
                contracts.append((staff, ref))
            else:
                raw.append(ref)
        elif ref.startswith("assign-mail:"):
            raw.append(ref)
    return contracts, raw


def _team_context(home, staff_number, project, guide_root, task_texts, invalid_literals=(),
                  *, team_text: str, project_fallback="", structured_refs=()):
    """Expose current assignments, prose mentions and the project team for recovery.

    Only structured assignment refs are agreements; prose mentions are
    reference-only. The current project TEAM.md overrides the generated
    PROJECTS roster, and inactive TEAM entries stay visible as inactive.
    """
    team_path = project / "TEAM.md"
    project_id = str(home.get("project_id") or project_fallback or "")
    roster_path = _roster_path(project, guide_root)
    try:
        roster_text = roster_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        roster_text = ""
    team = _team_entries(team_text)
    profiles = _project_profiles(roster_text)
    profiles.update({entry["staff"]: {**entry, "project": project_id} for entry in team})
    contracts, raw_contracts = _structured_refs(structured_refs)
    contract_staff = {}
    for staff, ref in contracts:
        contract_staff.setdefault(staff, []).append(ref)
    contract_names = set(contract_staff)

    def profile_line(staff, *, label, reference):
        profile = profiles.get(staff)
        if not profile:
            return f"- [地址/工号待核实: {staff}]｜{label}：{reference}｜名册入口：{roster_path}"
        project_label = profile.get("project") or project_id or "项目未注明"
        runtime = profile.get("harness") or "运行端未注明"
        duty = profile.get("duty") or "职责见 TEAM"
        status = profile.get("status") or "名册未注明"
        contact = profile.get("contact") or profile.get("entry") or str(team_path)
        return (
            f"- {staff}（{project_label} · {runtime}）｜状态：{status}｜{label}：{reference}｜"
            f"TEAM 实职：{duty}｜原件/联系：{contact}"
        )

    lines = ["项目团队与具名分工（恢复参考）", ""]
    lines.append("本次约定（仅结构化分工）：")
    if contract_staff or raw_contracts:
        for staff, refs in contract_staff.items():
            lines.append(profile_line(staff, label="约定依据", reference="；".join(refs)))
        for ref in raw_contracts:
            lines.append(f"- 结构化约定原文：{ref}（未展开为个人分工）")
    else:
        lines.append("（本任务无结构化分工记录）")

    mentions = {}
    for text in task_texts:
        for raw in text.splitlines():
            for staff in _staff_line_refs(raw):
                if staff == staff_number or staff in contract_names:
                    continue
                contexts = mentions.setdefault(staff, [])
                context = " ".join(raw.split())[:300]
                if len(contexts) < 2 and context not in contexts:
                    contexts.append(context)
    lines.append("普通提及（仅实职、状态与出处，不作派工）：")
    if mentions:
        for staff in mentions:
            lines.append(profile_line(staff, label="提及出处", reference="；".join(mentions[staff])))
    else:
        lines.append("（无）")

    inactive = [
        entry for entry in team
        if not entry["active"] and entry["staff"] != staff_number
    ]
    if inactive:
        lines.append("本项目 TEAM 非在队成员（按原态列出）：")
        for entry in inactive:
            lines.append(
                f"- {entry['staff']}（{project_id or '项目未注明'} · "
                f"{entry['harness'] or '运行端未注明'}）｜状态：{entry['status']}｜"
                f"TEAM 实职：{entry['duty'] or '职责见 TEAM'}｜原件/联系：{entry['contact'] or team_path}"
            )

    colleagues = [
        f"- {entry['staff']} · {entry['harness'] or '运行端未注明'} · {entry['duty'] or '职责见 TEAM'}"
        for entry in team if entry["active"] and entry["staff"] != staff_number
    ]
    lines.append("本项目在队成员：")
    lines.extend(colleagues or ["（未发现其他在队成员）"])
    for literal in dict.fromkeys(invalid_literals):
        if literal and not any(f"[地址/工号待核实: {literal}]" in line for line in lines):
            lines.append(f"- [地址/工号待核实: {literal}]｜名册入口：{roster_path}")
    lines.append(f"团队原件：{team_path}")
    if project_id and staff_number:
        lines.append(
            f"名册入口：{roster_path}｜查找项目团队：`paos team {project_id} {staff_number}` "
            f"或 `paos peers {project_id} {staff_number}`"
        )
    else:
        lines.append(f"名册入口：{roster_path}")
    return "\n".join(lines)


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


def _read_text(path: Path, *, is_input: bool) -> tuple[str, str]:
    """Read bytes and version from the same inbox record or open file."""
    if is_input and inbox.address(path):
        raw, stamp = inbox.read(path)
        return raw.decode("utf-8-sig").replace("\r\n", "\n"), f"{stamp}:{len(raw)}"
    with path.open("r", encoding="utf-8-sig") as stream:
        text = stream.read()
        stat = os.fstat(stream.fileno())
    return text, f"{stat.st_mtime_ns}:{stat.st_size}"


def _filed_mail(home: dict, path: Path) -> dict | None:
    """A late reminder can refer to filed mail. Filing alone never means completion."""
    from paos_input_cleanup import read_deleted

    folder = Path(home["home_path"])
    if path.parent != folder / "mailbox":
        return None
    receipt = read_deleted(folder, "mail", path.stem, home["home_id"])
    if not receipt or not receipt["was_read"]:
        return None
    if receipt["was_handled"]:
        return {"reason": "mail_already_handled"}
    if receipt.get("disposition") in {"transferred", "read_only", "withdrawn", "superseded"}:
        return {"reason": "mail_filed", "disposition": receipt["disposition"],
                "preserved_ref": receipt.get("preserved_ref", "")}
    return None


def _task_excerpt(text: str, task: dict, brief: bool) -> str:
    """Keep the author's exact header, prose and fields. Only shorten dated journal entries."""
    rows = _section(text, "# Tasks").splitlines(keepends=True)[1:]
    starts = task_beginnings(rows)
    start = starts[task["id"]]
    end = next((i for i in starts.values() if i > start), len(rows))
    body = "".join(rows[start:end]).strip()
    journal = task.get("body")
    return body.replace(journal, latest(journal), 1) if brief and journal else body


class _Recovery:
    """One read only. No cache or selection survives the caller's request."""

    def __init__(self, home: dict, reason: str, guide_root: Path | None, brief: bool):
        self.home = home
        self.folder = Path(home["home_path"])
        self.project = Path(home["project_root"]) if home["project_root"] else self.folder
        self.rooter = home["home_kind"] == "rooter"
        self.reason = reason
        self.turn = reason in {"turn", "request"}
        self.brief = brief
        self.guides: list[Path] = []
        if guide_root is not None:
            root = Path(guide_root).resolve()
            self.guides = [root, root.with_name("Guide-Experiment")]
        self.documents: list[dict] = []
        self.missing: list[dict] = []
        self.omitted: list[dict] = []
        self.references: list[str] = []
        self.seen: set[tuple[str, str, str]] = set()
        self.related: list[str] = []
        self.task_refs: list[str] = []
        self.task_body = ""
        self.shared: Path | None = None
        self.project_id = ""

    def read(self, kind: str, path: Path, *, transform: Callable[[str], str] | None = None,
             optional: bool = False, section: str = "") -> str | None:
        """Publish the requested slice, returning raw TODO and TEAM for this same read."""
        issues = self.omitted if optional else self.missing
        origin = {"kind": kind, "path": str(path)}
        try:
            text, version = _read_text(path, is_input=kind == "input")
        except FileNotFoundError:
            receipt = _filed_mail(self.home, path) if self.reason == "request" and kind == "input" else None
            if receipt:
                self.omitted.append({**origin, **receipt})
            else:
                issues.append({**origin, "reason": "missing"})
            return None
        except (OSError, UnicodeError) as exc:
            issues.append({**origin, "reason": str(exc)})
            return None

        if kind in {"guide", "home_rules", "work_lead", "work_guidance"} or any(
                path.resolve().is_relative_to(root) for root in self.guides):
            body = guidance_text(text, section)
        elif section:
            # A business original may quote rules. Preserve surrounding prose.
            try:
                body = guidance_text(text, section, original=True)
            except ValueError as exc:
                issues.append({**origin, "section": section, "reason": str(exc)})
                return None
        else:
            body = transform(text) if transform else text
        key = (kind, str(path), section)
        if not body.strip():
            issues.append({**origin, "reason": "text_missing"})
        elif key not in self.seen:
            self.seen.add(key)
            self.documents.append({**origin, "body": body, "version": version,
                                   **({"section": section} if section else {})})
        return body if kind == "guide" else text

    def select_task(self, result: dict, task_id: str, stable: bool) -> None:
        """Never guess among Current anchors. Stable context may follow refs but omits task prose."""
        path = self.folder / "TODO.md"
        if stable:
            text = self.read("pinned", path, transform=lambda t: _section(t, "# Pinned"), optional=True)
        else:
            headings = ("# Current",) if self.turn else ("# Pinned", "# Current")
            text = self.read("current", path, transform=lambda t: "\n\n".join(
                part for h in headings if (part := _section(t, h))))
        if not text:
            return
        try:
            todo = parse_todo(text)
        except TodoProblem as exc:
            self.missing.append({"kind": "current", "path": str(path), "reason": exc.code})
            return

        self.project_id = str(todo.get("project_id") or "")
        self.related.extend(todo["current"].get("context_refs", []))
        if not task_id:
            task_id, anchors = _current_task(todo)
            if not stable and not task_id and anchors:
                result["task_selection"] = {"state": "unresolved", "context_refs": anchors}
                self.add_task_text("task_recovery", path, _section(text, "# Tasks"))
        if not task_id:
            return
        if not stable:
            result["task_id"] = task_id
        task = next((t for t in todo["tasks"] if t["id"] == task_id), None)
        if not task:
            self.missing.append({"kind": "task", "path": str(path), "reason": "task_missing"})
            return
        if not stable:
            self.task_body = _task_excerpt(text, task, self.brief)
            self.add_task_text("task", path, self.task_body)
            if not self.turn:
                note = note_of(self.home, task)
                if note != path and note.suffix.lower() == ".md":
                    self.shared = note
                    self.related.append(note.as_posix())
        self.task_refs = list(task["source_refs"])
        self.related.extend(self.task_refs)
        if any(ref.startswith("team-plan:") for ref in self.task_refs):
            self.read("work_lead", self.project / "WORK-LEAD.md")

    def add_task_text(self, kind: str, path: Path, body: str) -> None:
        version = next(d["version"] for d in self.documents if d["kind"] == "current")
        self.documents.append({"kind": kind, "path": str(path), "version": version, "body": body})

    def navigation(self) -> None:
        """Ordinary turns keep navigation and relevant guidance instead of rereading the project."""
        self.references.extend(dict.fromkeys(ref for ref in self.related if not ref.startswith("task:")))
        entry = self.folder / "ENTRY.md"
        links = [f"[本人 ENTRY](<{entry.as_posix()}>)"]
        if not self.rooter:
            links.append(f"[项目 INDEX](<{(self.project / 'INDEX.md').as_posix()}>)")
        if self.guides:
            links.append(f"[System Guide](<{(self.guides[0] / 'README.md').as_posix()}>)")
        links.append('按需查方法：`paos library search "问题"`')
        self.documents.append({"kind": "navigation", "path": str(entry),
                               "body": " · ".join(links), "version": "1"})

    def background(self, guide: str) -> None:
        link = re.search(r"\[共同背景\]\((?:<([^>]+)>|([^)]+))\)", guide)
        if not link:
            self.omitted.append({"kind": "background", "path": str(self.project / "AGENTS.md"),
                                 "reason": "background_locator_missing"})
            return
        locator = link.group(1) or link.group(2)
        path = local_source(self.project, locator)
        if path is None:
            self.missing.append({"kind": "background", "path": locator, "reason": "local_source_required"})
        else:
            self.read("background", path)

    def inputs(self, sources: Iterable[str], workflow_root: str | Path | None) -> list[str]:
        """Read explicit originals in order. Only task-related texts inform the team summary."""
        explicit = tuple(sources)
        workflow = Path(workflow_root).resolve() if workflow_root else None
        roots = [*self.guides, workflow] if workflow else self.guides
        task_inputs = []
        for locator in dict.fromkeys([*explicit, *self.related]):
            raw, _, anchor = locator.partition("#")
            path = self.source_path(raw)
            if path is not None and guide_is_reference(path, self.guides):
                if locator not in self.references:
                    self.references.append(locator)
                continue
            required = locator in explicit
            if self.turn:
                if raw.startswith("workflow:"):
                    path = local_source(workflow, raw.removeprefix("workflow:")) if workflow else None
                    if workflow is None or path is None or not path.is_relative_to(workflow) or path.suffix.lower() != ".md":
                        self.missing.append({"kind": "work_guidance", "path": locator,
                                             "reason": "workflow_original_required"})
                        continue
                    required = True
                if path and path.suffix.lower() == ".md" and any(path.is_relative_to(root) for root in roots):
                    self.read("work_guidance", path, section=unquote(anchor), optional=not required)
                    continue
                if not required:
                    continue

            if locator.startswith("mail:"):
                mid = locator.removeprefix("mail:").removesuffix(".md")
                path = self.folder / "mailbox" / (mid + ".md") if re.fullmatch(r"[A-Za-z0-9._-]+", mid) else None
            elif locator.startswith("file:"):
                # file: can select guidance above, but named business sources
                # still belong to their registered original reader.
                path = None
            if path is None or path.suffix.lower() not in {".md", ".txt"} or path.is_dir():
                self.references.append(locator)
                issues = self.missing if required else self.omitted
                issues.append({"kind": "input", "path": locator,
                               "reason": "requires_original_reader" if path is None else "text_original_required"})
                continue
            before = len(self.documents)
            excerpt = self.brief and path == self.shared and not anchor and not required
            self.read("input", path, optional=not required, section=unquote(anchor),
                      transform=latest if excerpt else None)
            if (locator in self.task_refs or path == self.shared) and len(self.documents) > before:
                task_inputs.append(guidance_text(self.documents[-1]["body"], original=True, journal=not anchor))
        return task_inputs

    def source_path(self, raw: str) -> Path | None:
        name = raw.removeprefix("file:")
        if re.match(r"^[\w-]+:", name) and not re.match(r"^[a-z]:[/\\]", name, re.I):
            return None
        path = local_source(self.project, name)
        if path and self.guides and path.parent == self.guides[0]:
            return guide_path(self.guides[0], path.name)
        return path

    def team(self, text: str, staff: str, guide_root: Path | None, inputs: list[str]) -> None:
        texts, broken = inputs, []
        if self.task_body:
            linked, broken = _linked_task_texts(self.task_body, self.folder, self.project, already_read=self.shared)
            texts = [self.task_body, *inputs, *linked]
        invalid = [
            issue["path"] for issue in [*self.missing, *self.omitted]
            if issue.get("kind") in {"input", "work_guidance"}
            and issue.get("reason") in {"missing", "requires_original_reader", "text_original_required"}
            and (re.match(r"^[A-Za-z]:[/\\]", issue["path"])
                 or not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", issue["path"]))
        ]
        body = _team_context(self.home, staff, self.project, guide_root, texts, invalid + broken,
                             team_text=text, project_fallback=self.project_id, structured_refs=self.task_refs)
        if body:
            self.documents.append({"kind": "team", "path": str(self.project / "TEAM.md"),
                                   "version": "1", "body": body})


def read_context(home: dict, *, staff_number: str, reason: str = "resume", task_id: str = "",
                 sources: Iterable[str] = (), guide_root: Path | None = None,
                 workflow_root: str | Path | None = None, stable: bool = False,
                 full_journal: bool = False) -> dict:
    """Read a Home in display order. Missing required originals remain visible in the result."""
    ctx = _Recovery(home, reason, guide_root, brief=not full_journal and reason != "stage" and not stable)
    result = {
        "schema": "paoe-context/v1", "home_id": home["home_id"],
        "task_id": "" if stable else task_id, "reason": reason,
        "documents": ctx.documents, "missing": ctx.missing,
        "references": ctx.references, "omitted": ctx.omitted,
    }
    team_text = None
    if ctx.turn:
        result["authority"] = (
            "以下 Current、Task 和角色是本次工作的当前依据。"
            "旧上下文中的 Current、Task、动作和角色仅用于追溯，后续工作以本段为准。"
        )
    else:
        guide = ctx.read("guide", ctx.project / "AGENTS.md")
        if not ctx.rooter:
            ctx.read("home_rules", ctx.folder / "AGENTS.md", optional=True)
            team_text = ctx.read("role", ctx.project / "TEAM.md",
                                  transform=lambda text: _section(text, "### " + staff_number))
            ctx.read("project", ctx.project / "INDEX.md")
        ctx.read("entry", ctx.folder / "ENTRY.md")

    ctx.select_task(result, task_id, stable)
    if ctx.turn:
        ctx.navigation()
    else:
        ctx.background(guide or "")
    inputs = ctx.inputs(sources, workflow_root)
    if team_text is not None:
        ctx.team(team_text, staff_number, guide_root, inputs)
    result["ok"] = not ctx.missing
    return result
