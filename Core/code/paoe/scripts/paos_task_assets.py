"""Find task-owned working files without an index or any writes."""
from pathlib import Path
import os
import re
import stat

from paos_agents_common import project_roots
from paos_installation import effective_data_root, load_installation_descriptor

CODE = re.compile(r"S[0-9]{3}-T[0-9]+")
# Only the documented flat tags field is in scope, not arbitrary YAML or prose.
TAG = re.compile(r"""(?:^|,)\s*(['"]?)(S[0-9]{3}-T[0-9]+)\1\s*(?=,|$)""")


def _tagged(path, code):
    """Read the opening Markdown block. Require a closing delimiter."""
    found = in_list = False
    with path.open(encoding="utf-8-sig") as stream:
        if stream.readline().rstrip() != "---":
            return False
        for line in stream:
            if line.rstrip() == "---":
                return found
            line = re.split(r"\s+#", line, maxsplit=1)[0].rstrip()
            if not line or line.lstrip().startswith("#"):
                continue
            if line.startswith("tags:"):
                value = line[5:].strip()
                in_list = not value
                if value.startswith("[") and value.endswith("]"):
                    value = value[1:-1]
                found = any(m[2] == code for m in TAG.finditer(value))
            elif in_list and line.lstrip().startswith("- "):
                item = TAG.fullmatch(line.lstrip()[2:])
                if item and item[2] == code:
                    found = True
            else:
                in_list = False
    return False


def _linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _raise(error):
    raise error


def assets(installation, args):
    """List paths only. Never follow links or inspect the installation's data store."""
    if not CODE.fullmatch(args.code):
        raise ValueError("请用工号和任务号，例如 S009-T3")
    config = load_installation_descriptor(installation)
    data = effective_data_root(config).resolve()
    if args.root:
        roots = [Path(args.root).resolve()]
    else:
        projects, errors = project_roots(installation, config, [args.project] if args.project else ())
        if errors:
            raise ValueError(f"{errors[0].path}：{errors[0].reason}")
        roots = projects.values()
    name = re.compile(rf"(?:[0-9]{{8}}_)?{args.code}_.+")
    paths = set()
    for root in roots:
        if root.is_relative_to(data) or not root.is_dir():
            raise ValueError(f"请选择可读的业务目录：{root}")
        for here, dirs, files in os.walk(root, onerror=_raise):
            folder = Path(here)
            dirs[:] = [d for d in dirs if not d.startswith(".")
                       and d not in {"node_modules", "__pycache__"}
                       and folder / d != data and not _linked(folder / d)]
            for filename in files:
                path = folder / filename
                md = path.suffix.lower() == ".md"
                if not md and not name.fullmatch(filename):
                    continue
                if _linked(path):
                    continue
                if not md or _tagged(path, args.code):
                    paths.add(path.as_posix())
    return {"ok": True, "code": args.code, "count": len(paths), "paths": sorted(paths)}
