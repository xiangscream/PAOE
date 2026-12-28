"""显式建位时补齐项目入口。项目正文只首写，TEAM 只补当前成员缺项。"""
from pathlib import Path
import os
import re
from tempfile import NamedTemporaryFile

from paos_agents_common import CommonError, START, END, managed_section, source_block
from paos_directory import sections, role as member_role
from paos_local_writer import BusyWriter, edit_file
from paos_workstation import (
    WorkstationProblem, _direct_path_link, _publish_text_if_absent, posix_windows_drive_locator,
)


def _agents(template, title, links, experience):
    source = source_block(template / "AGENTS.md")
    text = f"# {title} · Agent 工作入口\n\n"
    if links:
        text += "## Libraries 与工具\n\n" + " · ".join(links) + "\n\n"
    if experience:
        root = Path(posix_windows_drive_locator(experience))
        entries = (("内容首页", "HOME.md"), ("项目与来源", "INDEX.md"),
                   ("共同背景", "Background/共同背景.md"))
        memory = [_direct_path_link(label, root / name) for label, name in entries
                  if root.is_absolute() and (root / name).is_file()]
        if memory:
            text += "## 共同经历\n\n" + " · ".join(memory) + "\n\n"
    return (text + START + "\n" + managed_section(source) + END + "\n\n"
            "## 本项目运行约定\n\n[项目首页](INDEX.md) · [成员分工](TEAM.md) · [历史](HISTORY.md)\n")


def _member(text, staff, agent, duty):
    """在当前成员段内插入，保留下一节、历史身份、已有职责和原换行。"""
    nl = "\r\n" if "\r\n" in text else "\n"
    group = re.search(r"(?m)^##[ \t]+当前成员[ \t]*\r?$", text)
    if not group:
        # A handwritten roster may have third-level names but no group.
        # Put its existing member under the recognized heading without copying it.
        heading = re.search(r"(?m)^###[ \t]+" + re.escape(staff) + r"[ \t]*\r?$", text)
        if heading and not re.search(r"(?m)^##[ \t]", text[:heading.start()]):
            text = text[:heading.start()] + "## 当前成员" + nl * 2 + text[heading.start():]
            return _member(text, staff, agent, duty)
        text = text + nl * 2 + "## 当前成员" + nl
        start = len(text)
    else:
        start = group.end()
    end = re.compile(r"(?m)^#{1,2}[ \t]").search(text, start)
    stop = end.start() if end else len(text)
    match = re.compile(r"(?m)^###[ \t]+" + re.escape(staff) + r"[ \t]*\r?$").search(text, start, stop)
    if match:
        following = re.compile(r"(?m)^###[ \t]").search(text, match.end(), stop)
        if following:
            stop = following.start()
        existing = text[match.start():stop]
        _, _, fields = next(sections(existing))
        lines = []
    else:
        existing, fields = "", {}
        lines = [f"### {staff}", "", "- 成员状态：在队"]
    if duty and not member_role(fields, "当前成员"):
        lines.append(f"- 职责/专长：{duty}")
    for label in ("ENTRY", "TODO"):
        path = f"Workstations/{agent}/{label}.md"
        if path not in existing:
            lines.append(f"- [{label}]({path})")
    if not lines:
        return text
    return text[:stop].rstrip("\r\n") + (nl if match else nl * 2) + nl.join(lines) + nl * 2 + text[stop:]


def prepare_notes(root, project, agent, staff, role, template, links, experience):
    """同一项目串行补人。发布前重读 TEAM，发现编辑冲突则保留现场。"""
    title = project.get("title") or "项目 " + project["id"]
    team = root / "TEAM.md"
    agents = root / "AGENTS.md"
    coordinator = project["organization"]["coordinator_session_id"]
    duty = role or ("Coordinator" if agent == coordinator else "")
    notes = {
        root / "INDEX.md": (f"# {title}\n\n[成员与当前任务](TEAM.md) · [工作入口](AGENTS.md) · "
                            f"[成果与历史](HISTORY.md)\n\n负责人：{coordinator}\n"),
        root / "HISTORY.md": f"# {title} · 成果与历史\n\n[项目首页](INDEX.md)\n",
    }
    created = []
    try:
        with edit_file(team):
            for path in (agents, team, *notes):
                if path.is_symlink() or (path.exists() and not path.is_file()):
                    raise WorkstationProblem("project_note_conflict", f"项目入口不是普通文件：{path}")
            if not agents.exists():
                notes[agents] = _agents(template, title, links, experience)
            if not team.exists():
                notes[team] = _member(f"# {title} · 成员\n\n[项目首页](INDEX.md)\n", staff, agent, duty)
            for path, body in notes.items():
                if not path.exists() and _publish_text_if_absent(path, body):
                    created.append(str(path))
            if str(team) not in created:
                original = team.read_bytes()
                text = original.decode("utf8")
                updated = _member(text, staff, agent, duty)
                if updated != text:
                    with NamedTemporaryFile(dir=root, delete=False) as out:
                        tmp = Path(out.name)
                        out.write(updated.encode("utf8"))
                    try:
                        if team.read_bytes() != original:
                            raise WorkstationProblem("team_changed", "TEAM 已变化，请从原工位重试。")
                        os.replace(tmp, team)
                    finally:
                        tmp.unlink(missing_ok=True)
    except (BusyWriter, CommonError, OSError, UnicodeError) as error:
        raise WorkstationProblem("project_notes_failed", str(error)) from error
    return {"path": str(agents), "status": "created" if str(agents) in created else "preserved",
            "created_paths": created}
