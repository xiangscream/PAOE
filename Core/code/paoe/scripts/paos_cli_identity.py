"""把员工号解析为登记工位，核对项目范围和历史别名。只定位，不创建工位。"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any, Callable

from paos_agent_numbers import (
    NumbersProblem,
    agent_id_for_staff_number,
    load_numbers,
    resolve_numbers_path,
)
from paos_attention_home import (
    AttentionServiceProblem,
    resolve_rooter_home as attention_resolve_rooter_home,
    resolve_home_by_registry,
)
from paos_cli_io import CliError
from paos_home import HomeProblem
from paos_installation import (
    InstallationProblem,
    load_installation_descriptor,
    resolve_installation_path,
)
from paos_registry import ProjectRegistry, RegistryProblem
from paos_installation import posix_windows_drive_locator


def _session_detail(project: dict[str, Any], session_id: str) -> dict[str, Any]:
    """在同一份项目登记中核对成员。这里的 session 表示固定工位，不代表在线。"""
    session = next((item for item in project["sessions"] if item["id"] == session_id), None)
    if session is None:
        raise CliError("工位成员未登记。", error_code="home_agent_unknown")
    return {"session": session, "project_revision": project.get("revision")}


def find_by_id(
    items: list[dict[str, Any]], object_id: str, label: str
) -> dict[str, Any]:
    for item in items:
        if item.get("id") == object_id:
            return item
    raise CliError(
        f"{label} not found: {object_id}",
        error_code="not_found",
    )


def _resolve_agent_identity(
    identity: str, *, installation_path: Path | None = None,
) -> dict[str, Any]:
    """Read-only identity entry for the independent CAT adapter.

    The CAT backend may ask with its historical `home_id` or the canonical
    S number. This returns the one registered Home and Project; it never
    creates a seat, a mapping, or a Runtime.
    """
    try:
        ref = resolve_home_by_registry(
            identity, installation_file=str(installation_path or "") or None)
    except (AttentionServiceProblem, HomeProblem) as problem:
        raise CliError(str(problem), error_code=problem.code,
                       details=problem.details) from problem
    try:
        numbers = load_numbers(resolve_numbers_path(
            None, installation_path or Path(__file__).parent))
    except NumbersProblem as problem:
        raise CliError(f"员工号登记不可用：{problem}",
                       error_code=problem.code,
                       details=problem.details) from problem
    home_id = str(ref["home_id"])
    if home_id.upper().startswith("S") and home_id[1:].isdigit():
        staff_number = home_id
        aliases = sorted(
            key for key, value in numbers.items()
            if value.upper() == home_id.upper() and key != home_id)
    else:
        staff_number = str(numbers.get(home_id) or "")
        aliases = [home_id] if home_id in numbers else []
    if len(aliases) > 1:
        raise CliError(
            f"员工 {home_id} 对应多个历史 Home，无法给出唯一遗留别名：{aliases}",
            error_code="attention_recipient_home_ambiguous",
            details={"home_id": home_id, "matches": aliases},
        )
    return {
        "ok": True,
        "schema": "paos-agent-identity/v1",
        "input": identity,
        "home_id": home_id,
        "staff_number": staff_number,
        "legacy_home_id": aliases[0] if aliases else "",
        "project_id": ref["project_id"],
        "home_kind": ref["home_kind"],
        "home_path": ref["home_path"],
    }


def _resolve_staff_number_recipients(args: argparse.Namespace) -> list[str]:
    """Resolve S numbers through the registered local staff map.

    This is the one CLI identity boundary for normal Home and recipient
    parameters. Home ids stay machine locators; an explicit Sxxx token resolves
    through the current registry (or the still-registered old Home before
    migration). Unknown/ambiguous mappings raise instead of falling back.
    """
    installation_path = getattr(args, "installation_file", None) or resolve_installation_path()
    resolved: list[str] = []

    def _swap(token: str) -> str:
        token = str(token).strip()
        if token.upper().startswith("S") and token[1:].isdigit():
            # resolve_home_by_registry returns the real current Home: post-
            # migration Sxxx, or the still-registered old Home pre-migration.
            try:
                ref = resolve_home_by_registry(
                    token, installation_file=str(installation_path))
                return str(ref["home_id"])
            except AttentionServiceProblem as problem:
                # Preserve the CLI's existing precise number errors for an
                # unknown/history-only S. Broken number config is not caught.
                if problem.code != "attention_recipient_home_not_registered":
                    raise
                return agent_id_for_staff_number(
                    token,
                    explicit_path=getattr(args, "agent_numbers_file", None),
                    installation_path=installation_path)
        return token

    to_value = getattr(args, "to", None)
    if isinstance(to_value, list):
        args.to = [_swap(raw) for raw in list(to_value)]
        resolved = list(args.to)
    elif isinstance(to_value, (str, bytes)) and str(to_value or "").strip():
        args.to = _swap(str(to_value))
    agents = getattr(args, "agents", None)
    if isinstance(agents, list):
        args.agents = [_swap(raw) for raw in list(agents)]
    resolved_fields: dict[str, tuple[str, str]] = {}
    for field in ("agent_id", "session_id", "sender_id", "from_agent",
                  "home_id", "coordinator"):
        value = getattr(args, field, None)
        if isinstance(value, (str, bytes)) and str(value or "").strip():
            original = str(value).strip()
            mapped = _swap(original)
            setattr(args, field, mapped)
            if mapped != original and original.upper().startswith("S") and original[1:].isdigit():
                resolved_fields[field] = (original.upper(), mapped)
    args._staff_number_resolved = resolved_fields
    home_values = getattr(args, "home", None)
    if isinstance(home_values, list):
        args.home = [_swap(raw) for raw in list(home_values)]
    elif isinstance(home_values, (str, bytes)) and str(home_values or "").strip():
        original = str(home_values).strip()
        mapped = _swap(original)
        args.home = mapped
        if mapped != original and original.upper().startswith("S") and original[1:].isdigit():
            resolved_fields["home"] = (original.upper(), mapped)
    return resolved


def _validate_resolved_identity_subject(args: argparse.Namespace,
                                         registry: ProjectRegistry,
                                         installation_path: Path) -> None:
    """Reject a direct/resolved Home that is not currently registered.

    Sxxx maps through the installation SSOT; direct Home IDs are checked too, so
    a historical Home cannot bypass a normal read/wake command. Creation and
    explicit registration commands are excluded.
    """
    resolved_fields = getattr(args, "_staff_number_resolved", {}) or {}
    if args.command == "cat":
        home_pattern = re.compile(r"^(?:\d+-s\d+|rooter-001)$")
        for field in ("home", "sender_id"):
            value = str(getattr(args, field, "") or "").strip()
            entry = resolved_fields.get(field)
            if not value or not (entry or home_pattern.match(value)):
                continue
            label = entry[0] if entry else value
            try:
                resolve_home_by_registry(value, installation_file=str(installation_path))
            except (AttentionServiceProblem, HomeProblem, CliError) as exc:
                raise CliError(
                    f"员工号/Home {label} 未登记或已退役。",
                    error_code=("staff_number_history_unregistered" if entry else "home_agent_unknown"),
                    details={"staff_number": label, "agent_id": value},
                ) from exc
        return
    if args.command not in {"status", "orient", "inbox", "peers", "team", "wake"}:
        return
    home = str(getattr(args, "agent_id", "") or "").strip()
    if not home:
        return
    entry = resolved_fields.get("agent_id")
    label = entry[0] if entry else home
    error_code = "staff_number_history_unregistered" if entry else "home_agent_unknown"
    project_id = str(getattr(args, "project_id", "") or "").strip()
    if project_id == "rooter":
        route = _rooter_home_root(installation_path)
        if route and home == route[0]:
            return
        raise CliError(
            f"员工号/Home {label} 映射到 {home}，但不是本安装 Rooter Home。",
            error_code=error_code,
            details={"staff_number": label, "agent_id": home, "project_id": project_id},
        )
    try:
        project = registry.read(project_id)
    except (CliError, RegistryProblem):
        return
    # The installation Rooter may consult a registered roster without joining it.
    # This exception is only for reads of the registered project, never another path.
    if args.command in {"team", "peers"} and home == "rooter-001":
        route = _rooter_home_root(installation_path)
        override = getattr(args, "root", None)
        if override and Path(posix_windows_drive_locator(override)).expanduser().resolve() != Path(
                posix_windows_drive_locator(project["root_path"])).expanduser().resolve():
            raise CliError("Rooter 只读取项目登记目录。", error_code="project_root_mismatch")
        if route and route[1].is_dir():
            return
        raise CliError("本安装没有可用的 Rooter 工位。", error_code=error_code)
    if home not in set(project.get("homes") or []):
        raise CliError(
            f"员工号/Home {label} 映射到未登记 Home {home}；不能当普通未绑定目标。",
            error_code=error_code,
            details={"staff_number": label, "agent_id": home, "project_id": project_id},
        )


def _cross_project_target_lookup(
    registry: ProjectRegistry,
    target_agent_id: str,
) -> Callable[[str], dict[str, Any]] | None:
    """Find the target in its own project without reading either task file."""
    from paos_agent_activation import AgentActivationProblem
    try:
        home_ref = resolve_home_by_registry(
            target_agent_id, installation_file=str(registry.installation_path))
        project_id = str(home_ref.get("project_id") or "")
        project = registry.read(project_id)
    except (CliError, AgentActivationProblem, AttentionServiceProblem, HomeProblem):
        # Non-project ids (rooter-001 etc.) never enter the cross-project
        # branch: keep the invoked-project path unchanged instead of leaking.
        return None
    if not isinstance(project, dict):
        return None
    sessions = [i for i in (project.get("sessions") or []) if isinstance(i, dict)]
    if not any(str(i.get("id") or "") == target_agent_id for i in sessions):
        return None
    return lambda _pid: project

def _registered_rooter_home(
    installation_path: Path,
    *,
    home_id: str = "rooter-001",
) -> dict[str, Any]:
    try:
        descriptor = load_installation_descriptor(installation_path)
    except InstallationProblem as problem:
        raise CliError(
            str(problem),
            error_code=problem.code,
            details=problem.details,
        ) from None
    rooter_home = str(descriptor.get("rooter_home") or "").strip()
    if not descriptor.get("configured") or not rooter_home:
        raise CliError(
            "installation descriptor 未登记 Rooter Home。",
            error_code="rooter_home_not_registered",
            hint="先用 paos install configure --rooter-home <absolute-path> 登记。",
        )
    try:
        return attention_resolve_rooter_home(
            home_path=rooter_home,
            home_id=home_id,
        )
    except AttentionServiceProblem as problem:
        raise CliError(
            str(problem),
            error_code=problem.code,
            details=problem.details,
        ) from None


def _rooter_home_root(installation_path: Path) -> tuple[str, Path] | None:
    """Resolve the installation-registered Rooter Home as (home_id, real root).

    Returns None when the descriptor is unconfigured or has no rooter_home.
    Callers route wake/reminder by Home type instead of assuming a Project
    Session; this never fabricates a Rooter Home or its native-target store.
    """
    try:
        descriptor = load_installation_descriptor(installation_path)
    except InstallationProblem:
        return None
    if not descriptor.get("configured"):
        return None
    rooter_home = str(descriptor.get("rooter_home") or "").strip()
    if not rooter_home:
        return None
    root = Path(posix_windows_drive_locator(rooter_home)).expanduser()
    return ("rooter-001", root)


def _registry_authoritative_or_none(explicit_installation_file: str | Path | None = None) -> Callable[[str], dict[str, Any]] | None:
    """安装配置缺席（无描述文件）时返回 None：显式走既有桌面同 Project 合同。
    配置存在 → 返回 registry resolver；登记失败如实传播（不静默降级）。
    路径解析全部沿 paos_installation 既有服务工具，不在 CLI 里自建第二份
    安装/registry 目录判断。"""
    installation_path = resolve_installation_path(explicit_installation_file)
    if not installation_path.is_file():
        return None
    return lambda agent_id: resolve_home_by_registry(
        agent_id, installation_file=str(installation_path)
    )


def _canonical_identity_and_aliases(
    identity: str, installation_path: Path | None = None,
) -> tuple[str, set[str]]:
    """Return the current Home and the explicit old-source aliases for reads."""
    token = str(identity or "").strip()
    aliases = {token}
    try:
        ref = resolve_home_by_registry(
            token, installation_file=str(installation_path or "") or None)
    except (AttentionServiceProblem, HomeProblem) as problem:
        raise CliError(str(problem), error_code=problem.code,
                       details=problem.details) from problem
    canonical = str(ref["home_id"])
    aliases.add(canonical)
    # An exact old Home or Rooter input already carries its read alias. Only an
    # S input needs the reverse old-Home aliases for historical Mail metadata;
    # this keeps existing installations without an optional number config
    # working, while a present-but-broken config still raises.
    if token.upper().startswith("S") and token[1:].isdigit() and canonical == token:
        try:
            numbers = load_numbers(resolve_numbers_path(
                None, installation_path or Path(__file__).parent))
        except NumbersProblem as problem:
            if problem.code not in {
                "agent_numbers_not_configured", "agent_numbers_registry_missing",
            }:
                raise CliError(f"员工号登记不可用：{problem}",
                               error_code=problem.code,
                               details=problem.details) from problem
        else:
            aliases.update(key for key, value in numbers.items() if value == canonical)
    return canonical, aliases
