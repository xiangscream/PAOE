"""从安装登记找到唯一工位，供开工、收件和归档共用。

查地址只看登记。具体的读写命令负责解释任务内容。
项目员工从项目登记取路径，Rooter 从安装登记取路径。不能把最近一次
协作的项目当作 Rooter 的家，也不能让破损的待办挡住修复入口。
本层不发信、不唤醒、不改登记。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from paos_agent_numbers import load_numbers
from paos_home import (
    HomeProblem, agent_project_id,
    project_agent_home, rooter_home,
)
from paos_installation import load_installation_descriptor, resolve_installation_path
from paos_installation import posix_windows_drive_locator


class AttentionServiceProblem(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def _map_problem(problem: Exception) -> AttentionServiceProblem:
    code = getattr(problem, "code", "attention_service_error")
    details = getattr(problem, "details", {})
    return AttentionServiceProblem(str(code), str(problem), dict(details or {}))


def _runtime_root(value: str | Path) -> Path:
    return Path(posix_windows_drive_locator(str(value))).expanduser()


def _registry_projects_root(descriptor: dict[str, Any]) -> Path:
    from paos_installation import InstallationProblem, effective_data_root

    try:
        data_root = effective_data_root(descriptor)
    except InstallationProblem as problem:
        raise AttentionServiceProblem(
            problem.code,
            str(problem),
            problem.details,
        ) from problem
    # 真实 ProjectStore 合同：projects_dir = <registry root>/projects，
    # 即 <data_root>/project-registry/projects/<pid>.json。
    root = _runtime_root(data_root) / "project-registry" / "projects"
    if not root.is_dir():
        raise AttentionServiceProblem(
            "attention_projects_registry_missing",
            "登记数据根下没有 Project registry；不创建空 Store。",
            {"path": str(root)},
        )
    return root


def resolve_home_by_registry(agent_id: str, *, installation_file: str | None = None) -> dict[str, Any]:
    """按安装 registry 解析跨 Project 的精确 Home（`<pid>-sxxx` 约定）。

    员工：所属 Project 的 registry JSON → project_agent_home（不改被调 Project）；
    rooter-001：安装描述的 Rooter Home。不猜目录后缀；无精确登记 Home 即报错。
    installation_file：与 CLI `--installation-file` 同一入口的服务参数（env 缺席）。"""
    try:
        descriptor = load_installation_descriptor(
            resolve_installation_path(installation_file)
        )
    except Exception as problem:
        raise AttentionServiceProblem(
            "attention_registry_unavailable",
            f"安装 registry 不可用，无法按登记路由 {agent_id}：{problem}",
        ) from problem
    if agent_id == "rooter-001":
        rooter_path = str(descriptor.get("rooter_home") or "").strip()
        if not rooter_path:
            raise AttentionServiceProblem(
                "attention_recipient_home_not_registered",
                "安装描述未登记 Rooter Home。",
                {"recipient": agent_id},
            )
        return rooter_home(home_path=rooter_path, home_id="rooter-001")
    if not agent_id:
        raise AttentionServiceProblem(
            "attention_recipient_home_not_registered",
            "接收者为空，拒绝按目录后缀猜。",
            {"recipient": agent_id},
        )
    try:
        from paos_registry import ProjectRegistry
        installation_path = resolve_installation_path(installation_file)
        registry = ProjectRegistry(installation_path)
    except AttentionServiceProblem:
        raise
    except Exception as problem:
        raise AttentionServiceProblem(
            "attention_registry_unavailable",
            f"安装 registry 不可用，无法按登记路由 {agent_id}：{problem}",
        ) from problem

    # Scan the real current homes first. The same installation-wide number
    # registry is only used to bridge the one historical Home to its S alias;
    # the S registry itself is not a second Project membership table.
    records = [
        registry.read_record(path.stem)
        for path in sorted(_registry_projects_root(descriptor).glob("*.json"))
    ]
    for record in records:
        if agent_id in (record.get("homes") or []):
            return project_agent_home(
                project=registry.read(str(record["id"])), agent_id=agent_id)

    numbers: dict[str, str] | None = None
    try:
        from paos_agent_numbers import NumbersProblem, resolve_numbers_path
        numbers = load_numbers(resolve_numbers_path(None, installation_path, descriptor))
    except NumbersProblem as problem:
        if problem.code != "agent_numbers_not_configured":
            raise AttentionServiceProblem(
                "attention_agent_numbers_invalid",
                f"员工号登记不可用，无法解析历史 Home {agent_id}：{problem}",
                {"recipient": agent_id, "code": problem.code, **problem.details},
            ) from problem
        numbers = None
    except Exception as problem:
        raise AttentionServiceProblem(
            "attention_agent_numbers_invalid",
            f"员工号登记不可用，无法解析历史 Home {agent_id}：{problem}",
            {"recipient": agent_id},
        ) from problem

    if numbers is not None:
        # Pre-migration: the old Home is still the only registered location;
        # an S lookup through the one number registry must return that Home.
        # Post-migration: the old source id resolves to the registered S Home.
        mapped = str(numbers.get(agent_id) or "").strip()
        if mapped:
            for record in records:
                if mapped in (record.get("homes") or []):
                    return project_agent_home(
                        project=registry.read(str(record["id"])), agent_id=mapped)
        if str(agent_id).upper().startswith("S") and str(agent_id)[1:].isdigit():
            if any(
                str(value).upper() == str(agent_id).upper() and key == "rooter-001"
                for key, value in numbers.items()
            ):
                rooter_path = str(descriptor.get("rooter_home") or "").strip()
                if not rooter_path:
                    raise AttentionServiceProblem(
                        "attention_recipient_home_not_registered",
                        "安装描述未登记 Rooter Home。",
                        {"recipient": agent_id},
                    )
                return rooter_home(home_path=rooter_path, home_id="rooter-001")
            candidates = [
                key for key, value in numbers.items()
                if str(value).upper() == str(agent_id).upper()
                and any(key in (record.get("homes") or []) for record in records)
            ]
            if len(candidates) == 1:
                old_home = candidates[0]
                for record in records:
                    if old_home in (record.get("homes") or []):
                        return project_agent_home(
                            project=registry.read(str(record["id"])),
                            agent_id=old_home)
            if len(candidates) > 1:
                raise AttentionServiceProblem(
                    "attention_recipient_home_ambiguous",
                    f"员工号 {agent_id} 在迁移前登记中对应多个 Home，拒绝猜：{candidates}",
                    {"recipient": agent_id, "matches": candidates},
                )

    # Last explicit compatibility path for an old project-style Home that is
    # registered under its own Project but not present in the scan above.
    if "-" in agent_id:
        try:
            from paos_registry import RegistryProblem
            project = registry.read(agent_project_id(agent_id))
            return project_agent_home(project=project, agent_id=agent_id)
        except (HomeProblem, RegistryProblem):
            pass
    raise AttentionServiceProblem(
        "attention_recipient_home_not_registered",
        f"接收者 {agent_id} 不是本安装登记的当前 Home，拒绝按目录后缀猜。",
        {"recipient": agent_id},
    )


def resolve_project_home(
    *,
    project: dict[str, Any],
    agent_id: str,
    root_override: str = "",
    require_existing: bool = True,
) -> dict[str, Any]:
    """按项目登记定位工位。"""
    try:
        return project_agent_home(
            project=project,
            agent_id=agent_id,
            root_override=root_override,
            require_existing=require_existing,
        )
    except HomeProblem as problem:
        raise _map_problem(problem) from problem


def resolve_rooter_home(
    *,
    home_path: str | Path,
    home_id: str = "rooter-001",
    require_existing: bool = True,
) -> dict[str, Any]:
    try:
        return rooter_home(
            home_path=home_path,
            home_id=home_id,
            require_existing=require_existing,
        )
    except HomeProblem as problem:
        raise _map_problem(problem) from problem
