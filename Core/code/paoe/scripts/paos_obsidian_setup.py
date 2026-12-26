"""复用本机 Obsidian。需要安装时只下载官方安装程序，不执行。

插件只更新 runtime.txt 列出的文件。用户草稿、布局、插件开关和受限模式
仍由原库负责。enabled 仅说明在启用清单内，是否已经载入要看 Obsidian。
插件包内同级已装的画板只读核对，不写文件或重建画板。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

PLUGIN_ID = "system-board"
METADATA_URL = "https://api.github.com/repos/obsidianmd/obsidian-releases/releases/latest"
OFFICIAL_DOWNLOAD_PREFIX = "/obsidianmd/obsidian-releases/releases/download/"
ALLOWED_REDIRECT_HOSTS = frozenset({
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
})
MAX_METADATA_BYTES = 2 * 1024 * 1024
DOWNLOAD_CHUNK = 64 * 1024
BACKUP_NAME = ".paoe-install-backup.json"
BACKUP_SCHEMA = "paoe-obsidian-plugin-backup/v2"
USER_AGENT = "PAOE-Obsidian-Setup/0.4"
ENABLE_HINT = (
    "System 画板尚未在 Obsidian 中启用。请在 Obsidian 官方界面开启："
    "设置 → 第三方插件（社区插件）→ 已安装插件 → System 画板；"
    "如受限模式开启，请在该界面按提示由用户开启。"
)


def _env_dirs(key: str) -> list[Path]:
    value = os.environ.get(key, "")
    return [Path(part.strip().strip('"')) for part in value.split(os.pathsep) if part.strip().strip('"')]


def _folders(base: Path) -> list[Path]:
    folders = [base / "Obsidian", base / "Programs" / "Obsidian", base / "Programs" / "obsidian"]
    for parent in (base / "Obsidian", base / "Programs" / "Obsidian"):
        try:
            folders.extend(sorted((p for p in parent.glob("app-*") if p.is_dir()), reverse=True))
        except OSError:
            continue
    return folders


def _find(folders: list[Path], source: str) -> dict[str, Any] | None:
    for name in ("Obsidian.exe", "Obsidian.com"):
        for folder in folders:
            candidate = folder / name
            if candidate.is_file():
                return {"found": True, "path": str(candidate), "source": source}
    return None


def detect() -> dict[str, Any]:
    """Find an installed Obsidian without launching or changing it.

    Priority: PATH, Windows Program Files, then the current user's LocalAppData.
    Obsidian.exe is preferred over the console Obsidian.com wrapper.
    """
    hit = _find(_env_dirs("PATH"), "PATH")
    if hit:
        return hit
    program = [folder for key in ("ProgramFiles", "ProgramFiles(x86)") for base in _env_dirs(key)
               for folder in _folders(base)]
    hit = _find(program, "ProgramFiles")
    if hit:
        return hit
    local = [folder for base in _env_dirs("LOCALAPPDATA") for folder in _folders(base)]
    hit = _find(local, "LocalAppData")
    if hit:
        return hit
    return {"found": False, "path": None, "source": None}


class _OfficialRedirect(urllib.request.HTTPRedirectHandler):
    """Follow only HTTPS redirects on GitHub's official release hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if (parsed.scheme != "https" or parsed.hostname not in ALLOWED_REDIRECT_HOSTS
                or parsed.port not in (None, 443) or parsed.username or parsed.password):
            raise ValueError("官方分发源跳转到非限定地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_official(request: urllib.request.Request, timeout: float):
    return urllib.request.build_opener(_OfficialRedirect()).open(request, timeout=timeout)


def _official_release() -> dict[str, Any]:
    """Read version, Windows asset name, official URL and size from official metadata."""
    request = urllib.request.Request(METADATA_URL, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
    })
    try:
        with _open_official(request, timeout=30) as response:
            raw = response.read(MAX_METADATA_BYTES + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise OSError("无法读取 Obsidian 官方版本元数据") from exc
    if len(raw) > MAX_METADATA_BYTES:
        raise ValueError("Obsidian 官方版本元数据过大")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Obsidian 官方版本元数据无法解析") from exc
    if not isinstance(data, dict):
        raise ValueError("Obsidian 官方版本元数据格式不符")
    if data.get("draft") or data.get("prerelease"):
        raise ValueError("Obsidian 官方元数据不是正式发行版")
    tag = data.get("tag_name")
    match = re.fullmatch(r"v?(\d+\.\d+\.\d+)", tag) if isinstance(tag, str) else None
    if not match:
        raise ValueError("Obsidian 官方元数据版本号无法识别")
    version = match.group(1)
    asset_name = f"Obsidian-{version}.exe"
    assets = data.get("assets")
    matches = [item for item in assets if isinstance(item, dict) and item.get("name") == asset_name] \
        if isinstance(assets, list) else []
    if len(matches) != 1:
        raise ValueError("Obsidian 官方元数据缺少唯一的 Windows 安装包")
    asset = matches[0]
    url = asset.get("browser_download_url")
    parsed = urllib.parse.urlsplit(url) if isinstance(url, str) else None
    expected_path = f"{OFFICIAL_DOWNLOAD_PREFIX}v{version}/{asset_name}"
    if (parsed is None or parsed.scheme != "https" or parsed.hostname != "github.com"
            or parsed.port not in (None, 443) or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path != expected_path):
        raise ValueError("官方 Windows 下载链接不在限定范围或与版本不匹配")
    size = asset.get("size")
    if type(size) is not int or size <= 0:
        raise ValueError("Obsidian 官方元数据缺少有效的安装包大小")
    return {"version": version, "asset": asset_name, "url": url, "size": size}


def download(folder: Path) -> dict[str, Any]:
    """Fetch the official Windows Obsidian installer into an explicit folder.

    Version and filename come from the official metadata, never a hard-coded or
    invented version. The installer is saved only; it is never executed. A
    same-version file of the official size is reused unchanged.
    """
    folder = Path(folder)
    if folder.exists() and not folder.is_dir():
        raise ValueError("下载目标不是目录")
    release = _official_release()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / release["asset"]
    result = {
        "ok": True,
        "path": str(target.resolve()),
        "folder": str(folder.resolve()),
        "version": release["version"],
        "asset": release["asset"],
        "size": release["size"],
        "metadata_url": METADATA_URL,
        "asset_url": release["url"],
    }
    if target.is_file() and target.stat().st_size == release["size"]:
        return {**result, "downloaded": False, "reused": True}
    temporary = folder / f".{release['asset']}.{uuid.uuid4().hex}.part"
    total = 0
    try:
        request = urllib.request.Request(release["url"], headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/octet-stream",
        })
        try:
            with _open_official(request, timeout=120) as response, temporary.open("wb") as stream:
                while True:
                    chunk = response.read(DOWNLOAD_CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > release["size"]:
                        raise ValueError("下载内容超过官方元数据大小")
                    stream.write(chunk)
        except (urllib.error.URLError, OSError) as exc:
            raise OSError("下载 Obsidian 官方 Windows 安装包失败") from exc
        if total != release["size"]:
            raise ValueError("下载不完整，大小与官方元数据不符")
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
    return {**result, "downloaded": True, "reused": False}


def _runtime_files(source: Path) -> dict[str, bytes]:
    """Read the same 14-file list as the builder, never the whole vault."""
    try:
        names = (source / "runtime.txt").read_text("utf-8").splitlines()
        files = {name: (source / _safe_relative(name)).read_bytes() for name in names}
    except FileNotFoundError as error:
        raise ValueError(f"插件源缺少文件 {error.filename}") from error
    if "manifest.json" not in files or json.loads(files["manifest.json"]).get("id") != PLUGIN_ID:
        raise ValueError("请使用 System 画板的发行目录")
    return files

def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()


def _safe_relative(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("备份记录路径无效")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("备份记录路径越出目录")
    return path.as_posix()


def _restore_snapshot(vault: Path, backup: Path, manifest: dict[str, Any]) -> tuple[list[str], list[str]]:
    plugin_dir = (vault.resolve() / ".obsidian" / "plugins" / PLUGIN_ID).resolve()
    if Path(str(manifest.get("plugin_dir"))).resolve() != plugin_dir:
        raise ValueError("备份快照与目标库不匹配")
    restored: list[str] = []
    removed: list[str] = []
    for item in manifest.get("files", []):
        if not isinstance(item, dict):
            raise ValueError("备份快照文件项无效")
        relative = _safe_relative(item.get("path"))
        target = plugin_dir / relative
        if item.get("existed"):
            source = backup / relative
            if not source.is_file():
                raise ValueError("备份快照缺少旧文件：" + relative)
            _write_atomic(target, source.read_bytes())
            restored.append(relative)
        elif target.exists():
            if not target.is_file():
                raise ValueError("安装目标不是文件：" + relative)
            target.unlink()
            removed.append(relative)
    return restored, removed


def _enabled_in_settings(config_dir: Path) -> bool:
    """Read the existing Obsidian enabled-plugin list; never write it."""
    try:
        data = json.loads((config_dir / "community-plugins.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return False
    return isinstance(data, list) and PLUGIN_ID in data


def _placement_message(plugin_dir: Path) -> str:
    return (
        f"请把与 paoe-core 同包的 system-board 目录完整放到 {plugin_dir}，"
        "与 paoe-core 并列后再试；本命令只读核对，不重建或另复制画板。"
    )


def read_installed(vault: Path, plugin_dir: Path) -> dict[str, Any]:
    """Read a sibling installed board and its real enabled list state.

    The plugin distribution ships system-board next to paoe-core. This path is
    read-only: it validates that the sibling plugin exists and reports its
    manifest and Obsidian's enabled list without copying, rebuilding or
    changing any file. A missing or malformed sibling points to placing the
    complete system-board directory from the same package.
    """
    vault, plugin_dir = Path(vault), Path(plugin_dir)
    if not vault.is_dir():
        raise ValueError("System 库目录不存在")
    if not plugin_dir.is_dir():
        raise ValueError("未找到同级的 System 画板插件。" + _placement_message(plugin_dir.resolve()))
    manifest_path = plugin_dir / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(
            f"同级的 System 画板插件清单无法读取：{manifest_path.resolve()}。"
            + _placement_message(plugin_dir.resolve())
        ) from error
    if not isinstance(manifest, dict) or manifest.get("id") != PLUGIN_ID:
        raise ValueError(
            f"同级目录不是 System 画板插件：{plugin_dir.resolve()}。"
            + _placement_message(plugin_dir.resolve())
        )
    main = plugin_dir / "main.js"
    if not main.is_file() or main.stat().st_size <= 0:
        raise ValueError(
            f"同级的 System 画板插件缺少 main.js：{plugin_dir.resolve()}。"
            + _placement_message(plugin_dir.resolve())
        )
    resolved = plugin_dir.resolve()
    # The plugin may live under a custom settings directory. Read that list,
    # not a second copy in the default directory or the user's archived reviews.
    files = sorted(path.name for path in plugin_dir.iterdir() if path.is_file())
    enabled = _enabled_in_settings(plugin_dir.parent.parent)
    return {
        "ok": True,
        "action": "reused",
        "read_only": True,
        "vault": str(vault.resolve()),
        "source": str(resolved),
        "plugin_dir": str(resolved),
        "backup": None,
        "files": files,
        "changed_files": [],
        "placed": True,
        "enabled": enabled,
        "enable_hint": None if enabled else ENABLE_HINT,
        "manifest": manifest,
    }


def install(vault: Path, source: Path, backup: Path) -> dict[str, Any]:
    """Place the source RUNTIME files into one vault and snapshot old managed files.

    Only managed runtime files are written. Existing private files, layout,
    drafts, settings and the Obsidian enabled-plugin/restricted-mode configs
    are never changed. If the plugin is not already listed as enabled, the
    result includes ``enable_hint`` telling the user to enable it in the
    official Obsidian interface; this module does not activate plugins itself.
    """
    vault, source, backup = Path(vault), Path(source), Path(backup)
    if not vault.is_dir():
        raise ValueError("System 库目录不存在")
    if backup.exists() and not backup.is_dir():
        raise ValueError("备份路径不是目录")
    plugin_dir = vault / ".obsidian" / "plugins" / PLUGIN_ID
    destinations = (plugin_dir.resolve(), source.resolve())
    if any(backup.resolve().is_relative_to(d) or d.is_relative_to(backup.resolve()) for d in destinations):
        raise ValueError("备份目录不能覆盖插件源或安装目录")
    files = _runtime_files(source)
    for name in files:
        target = plugin_dir / name
        if target.exists() and not target.is_file():
            raise ValueError("安装目标位置被目录占用：" + name)
    changed_files = sorted(
        name for name, data in files.items()
        if not (plugin_dir / name).is_file() or (plugin_dir / name).read_bytes() != data
    )
    previous_existed = any((plugin_dir / name).is_file() for name in files)
    action = "reused" if not changed_files else ("updated" if previous_existed else "installed")
    if changed_files:
        backup.mkdir(parents=True, exist_ok=True)
        entries = []
        for name in sorted(files):
            target = plugin_dir / name
            existed = target.is_file()
            if existed:
                _write_atomic(backup / name, target.read_bytes())
            entries.append({"path": name, "existed": existed})
        manifest = {
            "schema": BACKUP_SCHEMA,
            "vault": str(vault.resolve()),
            "plugin_dir": str(plugin_dir.resolve()),
            "files": entries,
        }
        _write_atomic(backup / BACKUP_NAME, (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        try:
            for name in changed_files:
                _write_atomic(plugin_dir / name, files[name])
        except BaseException as error:
            try:
                _restore_snapshot(vault, backup, manifest)
            except BaseException as restore_error:
                raise RuntimeError("安装写入失败且自动还原失败：" + str(error)) from restore_error
            raise
    enabled = _enabled_in_settings(plugin_dir.parent.parent)
    return {
        "ok": True,
        "action": action,
        "vault": str(vault.resolve()),
        "source": str(source.resolve()),
        "plugin_dir": str(plugin_dir.resolve()),
        "backup": str(backup.resolve()),
        "files": sorted(files),
        "changed_files": changed_files,
        "placed": all((plugin_dir / name).is_file() and (plugin_dir / name).read_bytes() == data
                      for name, data in files.items()),
        "enabled": enabled,
        "enable_hint": None if enabled else ENABLE_HINT,
    }


def rollback(vault: Path, backup: Path) -> dict[str, Any]:
    """Restore managed runtime files recorded in the install snapshot only."""
    vault, backup = Path(vault), Path(backup)
    if not vault.is_dir():
        raise ValueError("System 库目录不存在")
    path = backup / BACKUP_NAME
    if not path.is_file():
        raise ValueError("备份目录缺少安装快照")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("备份快照清单无法解析") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != BACKUP_SCHEMA:
        raise ValueError("备份快照清单版本不符")
    restored, removed = _restore_snapshot(vault, backup, manifest)
    return {
        "ok": True,
        "action": "rolled_back",
        "vault": str(vault.resolve()),
        "backup": str(backup.resolve()),
        "restored_files": restored,
        "removed_files": removed,
    }
