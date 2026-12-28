"""Read and validate the machine's explicit PAOS installation descriptor.

The descriptor locates source, data and optional Rooter/number configuration;
it does not store Project goals or tasks. Paths are resolved through this
contract rather than guessed from the current working directory.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

# 显式 Windows 盘符绝对路径映射：仅在 POSIX/WSL 侧把带盘符的绝对路径
# 转成 `/mnt/<drive>/...`，映射后仍按真实存在性检查。不做模糊搜索、
# 按文件名猜测或静默忽略。
_DRIVE_PARTS = re.compile(r"^([A-Za-z]):[/\\](.*)$", re.DOTALL)
# wsl.localhost UNC：\\wsl.localhost\<distro>\... —— 仅当与本机 WSL_DISTRO_NAME
# 相同时明确映射到其后的 WSL 路径；不同 distro/其他 UNC 原样返回（真实失败）。
_WSL_UNC_RE = re.compile(
    r"^(?:\\\\wsl\.localhost\\|//wsl\.localhost/)([^\\/]+)[/\\](.*)$", re.IGNORECASE
)

def posix_windows_drive_locator(locator: str) -> str:
    """POSIX/WSL 下的显式路径映射：Windows 盘符 → /mnt/<drive>；
    wsl.localhost UNC 同 distro → 其后 WSL 路径；Windows 原生 UNC 原样；
    不同 distro/其他 UNC 原样返回（真实失败，不猜）。"""
    if os.name == "nt":
        return locator
    text = locator.strip()
    unc = _WSL_UNC_RE.match(text)
    if unc:
        distro = unc.group(1)
        if os.environ.get("WSL_DISTRO_NAME") == distro:
            rest = unc.group(2).replace("\\", "/")
            return "/" + rest
        return locator
    match = _DRIVE_PARTS.match(text)
    if not match:
        return locator
    drive = match.group(1).lower()
    rest = match.group(2).replace("\\", "/")
    rest = re.sub(r"/{2,}", "/", rest).lstrip("/")
    return f"/mnt/{drive}/{rest}"

INSTALLATION_SCHEMA = "paos-installation/v1"
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


class InstallationProblem(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


_request_profile = ContextVar("paos_request_profile", default=None)


@contextmanager
def selected_installation(path: Path):
    """Scope nested helpers to one HTTP request without mutating os.environ.

    The same Python process can host both a trial workspace and a read-only
    view. Old CLI callers outside this scope keep their explicit/env priority.
    """
    token = _request_profile.set(path)
    try:
        yield
    finally:
        _request_profile.reset(token)


def resolve_installation_path(explicit: str | None = None) -> Path:
    raw = explicit or _request_profile.get() or os.environ.get("PAOS_INSTALLATION_FILE")
    if not raw:
        return Path.home() / ".paos" / "installation.json"
    return Path(posix_windows_drive_locator(str(raw))).expanduser()


def resolve_library_roots_path(
    *,
    installation: dict[str, Any] | None = None,
    explicit: str | None = None,
) -> Path:
    if not explicit and (profile := _request_profile.get()):
        descriptor = installation or load_installation_descriptor(profile)
        explicit = descriptor.get("library_roots_config")
        if not explicit:
            raise InstallationProblem("library_roots_not_registered", "该工作区尚未登记方法库")
    raw = (
        explicit
        or os.environ.get("PAOS_LIBRARY_ROOTS_CONFIG")
        or (installation or {}).get("library_roots_config")
    )
    if not raw:
        return Path.home() / ".paos" / "library-roots.json"
    return Path(posix_windows_drive_locator(str(raw))).expanduser()


def _stable_path_locator(raw: Any, field: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise InstallationProblem(
            "installation_descriptor_invalid",
            f"installation descriptor 缺少非空 {field}。",
            {"field": field},
        )
    locator = raw.strip()
    is_absolute = Path(locator).is_absolute() or bool(_WINDOWS_DRIVE_RE.match(locator))
    is_unc = locator.startswith(("\\\\", "//"))
    if not (is_absolute or is_unc):
        raise InstallationProblem(
            "installation_descriptor_invalid",
            f"installation descriptor 的 {field} 必须是绝对路径。",
            {"field": field, "value": locator},
        )
    if _WINDOWS_DRIVE_RE.match(locator):
        return locator.replace("\\", "/")
    return locator


def _optional_stable_path_locator(raw: Any, field: str) -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return ""
    return _stable_path_locator(raw, field)


def load_installation_descriptor(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {
            "schema": INSTALLATION_SCHEMA,
            "configured": False,
            "path": str(path),
            "source_root": "",
            "data_root": "",
            "library_roots_config": "",
            "rooter_home": "",
        }
    if not path.is_file():
        raise InstallationProblem(
            "installation_descriptor_invalid",
            f"installation descriptor 路径不是文件：{path}",
            {"path": str(path)},
        )
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InstallationProblem(
            "installation_descriptor_invalid",
            f"installation descriptor 无法读取：{path}",
            {"path": str(path), "cause": str(exc)},
        ) from exc
    if not isinstance(value, dict) or value.get("schema") != INSTALLATION_SCHEMA:
        raise InstallationProblem(
            "installation_descriptor_invalid",
            f"installation descriptor schema 无效：{path}",
            {"path": str(path), "schema": value.get("schema") if isinstance(value, dict) else None},
        )
    if not str(value.get("data_root") or "").strip():
        raise InstallationProblem(
            "installation_data_root_missing",
            "安装描述缺 data_root；请显式执行 install configure --data-root。",
            {"path": str(path)},
        )
    return {
        "schema": INSTALLATION_SCHEMA,
        "configured": True,
        "path": str(path),
        "source_root": _stable_path_locator(value.get("source_root"), "source_root"),
        "system_root": _optional_stable_path_locator(value.get("system_root"), "system_root"),
        "experience_root": _optional_stable_path_locator(value.get("experience_root"),"experience_root"),
        "data_root": _stable_path_locator(value.get("data_root"), "data_root"),
        "library_roots_config": _stable_path_locator(
            value.get("library_roots_config"), "library_roots_config"
        ),
        "rooter_home": _optional_stable_path_locator(
            value.get("rooter_home"), "rooter_home"
        ),
        "agent_numbers_config": _optional_stable_path_locator(
            value.get("agent_numbers_config"), "agent_numbers_config"
        ),
    }


def effective_system_root(descriptor: dict[str, Any]) -> Path:
    """Locate the owner's System vault. Its guides and roster can outlive any release.

    For a combined portable installation the vault is the directory containing
    Core/code/paoe. A separate installation declares its vault once, independently
    of the versioned program and the data directory.
    """
    if value := descriptor.get("system_root"):
        return Path(posix_windows_drive_locator(value)).expanduser().resolve()
    source = Path(posix_windows_drive_locator(descriptor["source_root"])).expanduser()
    return source.resolve().parent.parent.parent

def effective_data_root(descriptor: dict[str, Any]) -> Path:
    """Return the registered data root; missing configuration is an explicit error."""
    if not descriptor.get("configured"):
        raise InstallationProblem(
            "installation_not_registered", "当前安装未登记，无法定位数据根。"
        )
    raw = str(descriptor.get("data_root") or "").strip()
    if not raw:
        raise InstallationProblem(
            "installation_data_root_missing",
            "安装描述缺 data_root；请显式执行 install configure --data-root。",
            {"path": descriptor.get("path")},
        )
    root = Path(posix_windows_drive_locator(raw)).expanduser()
    if not root.is_absolute():
        raise InstallationProblem(
            "installation_data_root_invalid", "data_root 不是绝对路径。", {"data_root": raw}
        )
    return root


def write_installation_descriptor(
    path: Path,
    *,
    source_root: str,
    library_roots_config: str,
    rooter_home: str | None = None,
    agent_numbers_config: str | None = None,
    data_root: str | None = None,
    system_root: str | None = None,
    experience_root: str | None = None,
) -> dict[str, Any]:
    path = Path(path)
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as error:
            raise InstallationProblem(
                "installation_descriptor_invalid",
                f"现有安装描述不可读，拒绝覆盖：{path}",
                {"path": str(path), "cause": type(error).__name__},
            ) from error
        if not isinstance(existing, dict):
            raise InstallationProblem(
                "installation_descriptor_invalid",
                f"现有安装描述不是对象，拒绝覆盖：{path}",
                {"path": str(path)},
            )
    preserved = existing.get("data_root") if isinstance(existing, dict) else ""
    if rooter_home is None:
        rooter_home = str((existing or {}).get("rooter_home") or "")
    if agent_numbers_config is None:
        agent_numbers_config = str((existing or {}).get("agent_numbers_config") or "")
    if data_root is None:
        data_root = str(preserved or "")
    elif not str(data_root).strip():
        raise InstallationProblem(
            "installation_data_root_invalid", "显式 data_root 不能为空。"
        )
    if not str(data_root).strip():
        raise InstallationProblem(
            "installation_data_root_missing",
            "新安装或旧安装补字段必须显式提供 --data-root。",
            {"path": str(path)},
        )
    payload = {
        "schema": INSTALLATION_SCHEMA,
        "source_root": _stable_path_locator(source_root, "source_root"),
        "data_root": _stable_path_locator(data_root, "data_root"),
        "library_roots_config": _stable_path_locator(
            library_roots_config, "library_roots_config"
        ),
        "rooter_home": _optional_stable_path_locator(
            rooter_home, "rooter_home"
        ),
        "agent_numbers_config": _optional_stable_path_locator(
            agent_numbers_config, "agent_numbers_config"
        ),
    }
    for field,value in (("system_root",system_root),("experience_root",experience_root)):
        locator = existing.get(field) if value is None else value
        if locator:
            payload[field] = _stable_path_locator(locator,field)
    temporary = path.with_name(f"{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise InstallationProblem(
            "installation_descriptor_write_failed",
            f"installation descriptor 写入失败：{path}",
            {"path": str(path), "cause": str(exc)},
        ) from exc
    return load_installation_descriptor(path)
