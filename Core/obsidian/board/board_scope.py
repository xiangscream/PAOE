"""Resolve the vault against the installed registry, never a name or a UI-supplied ID."""
import json
import sys
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

INSTALL = Path.home() / ".paos" / "installation.json"
SCRIPTS = Path(json.loads(INSTALL.read_text("utf-8-sig"))["source_root"]) / "scripts"
sys.path.insert(0, str(SCRIPTS))

from paos_agent_numbers import load_numbers, resolve_numbers_path
from paos_installation import effective_data_root, load_installation_descriptor
from paos_registry import ProjectRegistry
from paos_workstation import posix_windows_drive_locator

ROOT = "rooter-001"
SUFFIXES = {".md", ".html", ".htm", ".png", ".jpg", ".jpeg", ".webp", ".pdf", ".txt"}


def resolve(vault):
    root = Path(vault).resolve(strict=True)
    config = load_installation_descriptor(INSTALL)
    directory = effective_data_root(config) / "project-registry" / "projects"
    projects = ProjectRegistry(INSTALL)
    matches = []
    for file in directory.glob("*.json"):
        if not file.stem.isdigit():
            continue
        record = projects.read(file.stem)
        if Path(posix_windows_drive_locator(record["root_path"])).expanduser().resolve() == root:
            matches.append(record)
    if len(matches) != 1:
        raise ValueError("当前库没有唯一的项目登记")
    return matches[0], root, config


def staff_map(record, config):
    numbers = load_numbers(resolve_numbers_path(None, INSTALL, config))
    staff = {home: numbers.get(home, home) for home in record["homes"]}
    if len(set(staff.values())) != len(staff):
        raise ValueError("工位编号冲突")
    return staff, numbers


def item(root, relative):
    """Only real project documents. Never follow aliases into another vault."""
    if not relative or any(c in relative for c in '\\:\0') or any(
            part in ('', '.', '..') or part.startswith('.') for part in relative.split('/')):
        raise ValueError("原件路径不属于当前库")
    path = root / relative
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError("原件路径经过重定向")
    return path


def link(ref, root, *, present=False):
    if not ref:
        return ""
    if present and ref.startswith("https://"):
        url = urlsplit(ref)
        return ref if url.hostname and not url.username and not url.password else ""
    name, _, anchor = ref.partition("#")
    if present:
        name = unquote(name).replace('\\','/')
        anchor = unquote(anchor)
    # Older stage records can carry an absolute path inside this same Works tree.
    if not present and Path(name).is_absolute():
        try:
            name = Path(name).relative_to(root).as_posix()
        except ValueError:
            return ""
    if not name.startswith("Works/"):
        return ""
    try:
        path = item(root, name)
    except ValueError:
        return ""
    if path.suffix.lower() not in SUFFIXES or not path.is_file():
        return ""
    return path.as_uri() + ("#" + quote(anchor) if anchor else "")
