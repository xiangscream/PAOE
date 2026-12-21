"""从项目登记查人。试着给同一员工分别运行 team 和 peers。

team 列出整个项目的固定工位，peers 从同一份名册中去掉查询者。
安装维护人 Rooter 可以帮助任何项目，单列在 installation_support。
命令入口已经核对过查询者身份。这里读本机资料，不发送消息或启动会话。
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from paos_agent_numbers import NumbersProblem, load_numbers, resolve_numbers_path
from paos_contact import (
    CONTACT_SCHEMA, build_team_rows, parse_team_payload, summarize_team_row, team_member_statuses,
)
from paos_installation import load_installation_descriptor
from paos_registry import ProjectRegistry, RegistryProblem
from paos_workstation import posix_windows_drive_locator

PEERS_SCHEMA = "paos-peers/v2"


def _staff_numbers(installation_path: Path, installation: dict[str, Any],
                   explicit: str | None) -> dict[str, str]:
    """读取工位到员工号的对照表，命令行指定的文件优先。

    这里的员工号只用于展示与匹配 TEAM 标题。没有可用的号码表时，
    仍可按已核实的工位查人，文本标明“员工号未登记”。不能用这个
    空表放行身份校验，按员工号发起查询的检查已在 paos.execute 完成。
    """
    try:
        return load_numbers(resolve_numbers_path(explicit, installation_path, installation))
    except (NumbersProblem, OSError, ValueError, RuntimeError):
        # 登记不可读或路径无法展开时，只省略显示号码，不另猜一份登记。
        return {}


def _installation_support(installation: dict[str, Any], numbers: dict[str, str]) -> list[dict[str, str | bool]]:
    """从本次安装登记生成支持入口。没登记就返回空列表。

    ENTRY 文件存在只能说明有入口。即使知道联系命令，也不能推断
    Rooter 的会话此刻在线，或已经接手了工作。
    """
    raw = str(installation.get("rooter_home") or "").strip()
    if not raw:
        return []
    home = Path(posix_windows_drive_locator(raw)).expanduser()
    entry = home / "ENTRY.md"
    rooter_label = numbers.get("rooter-001") or "rooter-001"
    return [{
        "agent_id": "rooter-001",
        "home_kind": "rooter",
        "scope": "installation",
        "purpose": "安装、Runtime 入口与恢复维护",
        "home_path": str(home),
        "entry_path": str(entry),
        "entry_exists": entry.is_file(),
        "runtime_state": "not_probed",
        "send_hint": f"agent send <本人项目ID> --to {rooter_label} --remind",
        "contact_hint": f"wake status rooter {rooter_label}",
    }]


def execute_roster(args: argparse.Namespace, registry: ProjectRegistry) -> dict[str, Any] | str:
    """读取已核对身份的 team 或 peers 请求，返回 JSON 对象或终端文本。

    项目登记决定成员范围，TEAM.md 补充角色与成员状态，工位原件提供
    当前工作。--summary 缩短输出，仍按同一批成员取数。项目未登记或
    无法定位时，入口把 RegistryProblem 转成带错误码的命令回执。
    """
    project = registry.read(args.project_id)
    root_raw = str(args.root or project.get("root_path") or "").strip()
    if not root_raw:
        raise RegistryProblem(
            "contact_project_root_missing",
            "未提供 --root，且 Project 没有 root_path；无法定位 Workstations。",
        )
    root = Path(posix_windows_drive_locator(root_raw)).expanduser()
    team_file = root / "TEAM.md"
    installation = load_installation_descriptor(registry.installation_path)
    numbers = _staff_numbers(registry.installation_path, installation, args.agent_numbers_file)
    roster = build_team_rows(project, root, installation_path=registry.installation_path, numbers_map=numbers)
    rows = roster["agents"]
    if args.summary:
        statuses = team_member_statuses(str(team_file), [row["agent_id"] for row in rows], numbers_map=numbers)
        rows = [summarize_team_row(row, statuses) for row in rows]

    # 排除的是查询者的工位，不能按显示名或项目负责人过滤。
    # 例如 Rooter 查询 peers 时，他本来就不在项目名册里，成员应全部保留。
    is_team = args.command == "team"
    if not is_team:
        rows = [row for row in rows if row["agent_id"] != args.agent_id]
    if args.probe:
        # 旧命令仍允许 --probe，回执明确标注没有做在线探测。
        for row in rows:
            row["runtime_contact"].update(state_basis="probe_never_run", checked_at=None)

    payload: dict[str, Any] = {
        "ok": True,
        "schema": CONTACT_SCHEMA if is_team else PEERS_SCHEMA,
        "project_id": args.project_id,
        "agent_id": args.agent_id,
        "roster_filter": roster["roster_filter"],
        "roster_scope": "project_registry",
        "agents" if is_team else "peers": rows,
        "coordinator_home_id": project.get("coordinator_home_id"),
        "team_source": {"path": str(team_file), "exists": team_file.is_file()},
        "installation_support": _installation_support(installation, numbers),
    }
    if is_team:
        payload["meta"] = {
            "backend": "local_files",
            "installation": installation,
            "note": (
                "TEAM=长期固定工位名册，与 Session 状态分离；本读面不探测原生 Runtime，"
                "--probe 是兼容性 no-op；Contact 只显示已登记的事实，不据此声称在线或实际接手。"
                "人工打开会话与实际提醒分开；本命令不启动 Harness。"
            ),
        }
    if args.summary:
        payload["summary"] = True
    if args.json_output:
        return payload
    return _render_roster(payload, numbers.get(args.agent_id) or "员工号未登记")


def _render_roster(payload: dict[str, Any], subject_label: str) -> str:
    """把同一份命令回执排成文本，不再读盘。

    peers 的列表没有查询者本人，所以标题用调用方传入的员工号。
    共用的行渲染器只读 agents 字段，临时换键不改原始回执。
    """
    is_team = payload["schema"] == CONTACT_SCHEMA
    label = "team" if is_team else "peers"
    rows = payload["agents" if is_team else "peers"]
    lines = [
        f"PAOS {label} — {subject_label} @ {payload['project_id']}",
        f"Roster ({payload['roster_filter']}): {len(rows)}",
    ]
    parse_team_payload({"agents": rows}, lines)
    source = payload["team_source"]
    lines.append(f"TEAM roles source: {source['path']} (exists={source['exists']})")
    for support in payload["installation_support"]:
        lines.append(
            f"Installation support: {support['agent_id']} ({support['purpose']}); "
            f"ENTRY={support['entry_path']} (exists={support['entry_exists']}); "
            f"contact={support['contact_hint']}; runtime={support['runtime_state']}"
        )
    if is_team:
        installation = payload["meta"]["installation"]
        lines.append(f"Installation locator: {installation['path'] or 'not configured'}")
        if installation["source_root"]:
            lines.append(f"Source root: {installation['source_root']}")
        lines.append(f"Note: {payload['meta']['note']}")
    return "\n".join(lines)
