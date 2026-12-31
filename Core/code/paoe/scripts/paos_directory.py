"""从 TEAM 原文一次读出负责人、角色、宿主和已经发生的交接。工号不从目录尾号猜。"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from paos_agent_numbers import NumbersProblem


def _team_heading_home(
    candidate: str, registered_ids: set[str], numbers_map: dict[str, str] | None
) -> str | None:
    """Resolve a TEAM heading by Home id or staff number; never guess by suffix."""
    candidate = str(candidate or "").strip()
    if candidate in registered_ids:
        return candidate
    matches = sorted(
        agent_id
        for agent_id, label in (numbers_map or {}).items()
        if str(label or "").strip().upper() == candidate.upper()
    )
    if len(matches) > 1:
        raise NumbersProblem(
            "staff_number_ambiguous",
            f"员工号 {candidate.upper()} 映射到多个 Home，需先澄清：{matches}",
            {"staff_number": candidate.upper(), "matches": matches},
        )
    home = matches[0] if matches else None
    return home if home in registered_ids else None


def sections(text: str) -> Iterator[tuple[str, str, dict[str, str]]]:
    """读取每个三级成员标题下明示的字段。保留二级标题，区别当前与已交接。"""
    group = heading = ""
    fields: dict[str, str] = {}
    for row in text.splitlines():
        if match := re.match(r"^(#{1,3})\s+(.+?)\s*$", row):
            if heading:
                yield group, heading, fields
            fields = {}
            heading = ""
            if len(match[1]) < 3:
                group = match[2]
            else:
                heading = match[2]
        elif heading:
            if match := re.match(r"^\s*-\s*([^：:]+?)\s*[：:]\s*(.+?)\s*$", row):
                fields.setdefault(match[1].strip(), match[2])
            elif row.strip() and not row.lstrip().startswith("-"):
                fields.setdefault("说明", row.strip())
    if heading:
        yield group, heading, fields


def role(fields: dict[str, str], group: str) -> str:
    """旧职责仅是找接手人的线索，避免把历史作者当成本轮负责人。"""
    if group == "已交接成员":
        return "已交接 · " + (fields.get("原职责") or fields.get("职责") or "查看 TEAM 交接记录")
    return fields.get("职责/专长") or fields.get("职责") or fields.get("专长") or ""


def directory(text: str, registered: set[str], numbers: dict[str, str] | None) -> dict[str, dict]:
    """同一位同事若重新在岗，现职高于过去的交接资料。"""
    found = {}
    for group, heading, fields in sections(text):
        if group not in {"当前成员", "已交接成员"}:
            continue
        owner = _team_heading_home(heading, registered, numbers)
        if not owner or (group == "已交接成员" and owner in found):
            continue
        found[owner] = dict(
            role=role(fields, group),
            harness=fields.get("Harness") or fields.get("运行端", ""),
            status="已交接" if group == "已交接成员" else fields.get("成员状态", ""),
        )
    return found


def active_member(owner: str, project_root: str | Path, runtime: str) -> bool:
    """Use the same explicit TEAM exclusions for login recovery and activity."""
    row = read_directory(Path(project_root) / "TEAM.md", {owner}, None).get(owner)
    labels = {"codex": ("Codex",), "opencode": ("OpenCode",), "dsh": ("DSH", "DeepSeek Harness"),
              "antigravity": ("Antigravity App", "Antigravity Desktop")}
    if runtime == "antigravity" and row and row["harness"].rstrip("。") == "Antigravity":
        labels[runtime] = ("Antigravity",)
    return bool(row and row["harness"].startswith(labels.get(runtime, ()))
                and not row["status"].startswith(("已交接", "暂停", "退役", "已退役", "备用", "未启用", "已停用"))
                and "人工联系" not in row["status"])


def read_directory(
    path: Path, registered: set[str], numbers: dict[str, str] | None
) -> dict[str, dict]:
    """TEAM 缺失时仍能从登记表找入口，职责留空。"""
    try:
        text = path.read_text("utf-8-sig")
    except (OSError, UnicodeError):
        return {}
    return directory(text, registered, numbers)
