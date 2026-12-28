"""Inspect the reviewed Codex roster once. No launch, message or grant changes."""
import argparse
import json
import os
from pathlib import Path

from codex_receiver_session_start import registered_target
from paos_attention_service import AttentionServiceProblem
from paos_contact import _codex_receiver_view
from paos_directory import read_directory
from paos_home import HomeProblem
from paos_installation import effective_data_root, load_installation_descriptor, resolve_installation_path
from wakeup_native.codex_transport import current_pipe, desktop_scope


def inspect_owner(descriptor, owner, expected):
    """A roster entry pins an existing Contact. Changes require a new review."""
    home, target = registered_target(expected["session"], descriptor)
    if (home["home_id"] != owner or home["project_id"] != expected["project"]
            or target["stop_file"] != expected["stop"]
            or target["extension"]["receiver_runtime_file"] != expected["runtime"]):
        return "binding_changed"
    if Path(target["stop_file"]).exists():
        return "stopped"
    if home["project_root"]:
        team = read_directory(Path(home["project_root"]) / "TEAM.md", {owner}, None)
        row = team.get(owner)
        if (not row or not row["harness"].startswith("Codex")
                or row["status"].startswith(("已交接", "暂停", "退役", "已退役", "备用", "未启用", "已停用"))
                or "人工联系" in row["status"]):
            return "membership_changed"
    return _codex_receiver_view(target)["state"]


def check(descriptor, roster):
    """Only an existing, verified Desktop publication counts as app readiness."""
    path = effective_data_root(descriptor) / "runtime-injection/codex-desktop/transport.json"
    try:
        current_pipe(path, desktop_scope(os.environ))
        desktop = "verified"
    except (OSError, ValueError) as exc:
        desktop = "unavailable:" + type(exc).__name__
    results = {}
    for owner, expected in roster.items():
        try:
            results[owner] = inspect_owner(descriptor, owner, expected)
        except (OSError, ValueError, KeyError, TypeError, AttentionServiceProblem, HomeProblem) as exc:
            results[owner] = "unverified:" + type(exc).__name__
    return {"desktop": desktop, "receivers": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roster", type=Path, required=True)
    parser.add_argument("--installation-file")
    args = parser.parse_args()
    descriptor = load_installation_descriptor(resolve_installation_path(args.installation_file))
    roster = json.loads(args.roster.read_bytes())
    result = check(descriptor, roster)
    print(json.dumps(result))
    raise SystemExit(0 if roster and result["desktop"] == "verified"
                     and all(state == "prepared" for state in result["receivers"].values()) else 1)
