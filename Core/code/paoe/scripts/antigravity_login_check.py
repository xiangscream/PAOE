"""One read-only Sidecar inventory per Windows login, after a bound PreInvocation."""
import json
import os
from pathlib import Path
import subprocess
import sys


def journal(data, key):
    return data / "runtime-injection/antigravity" / f"recovery-{key}.jsonl"


def launch_once(installation):
    if sys.platform != "win32":
        return
    from codex_login_recovery import login_key
    from paos_activity import child_environment
    from paos_installation import effective_data_root, load_installation_descriptor

    try:
        data = effective_data_root(load_installation_descriptor(installation))
        key = login_key()
        path = journal(data, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as stream:
                stream.write('{"state":"reserved"}\n')
        except FileExistsError:
            return
        try:
            subprocess.Popen(
                [sys.executable, "-B", "-X", "utf8", __file__, str(installation), key],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_BREAKAWAY_FROM_JOB,
                env=child_environment(),
            )
        except OSError:
            path.unlink()
            raise
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"sidecar_check_not_started: {type(exc).__name__}", file=sys.stderr)


def check(target, installation, settings):
    from paos_desktop_health import _probe, local_file

    stop = local_file(target["stop_file"])
    if stop.exists():
        return "stopped"
    if settings is None:
        return "config_unknown"
    config = settings.get(stop.parent.name)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return "disabled"
    if not local_file(target["runtime_file"]).is_file():
        return "runtime_missing"
    status, _ = _probe(target, installation)
    return "ready" if status == "reachable" else "sidecar_offline"


def inventory(installation, targets, stream):
    try:
        settings = json.loads((Path.home()/".gemini/config/config.json").read_bytes())["sidecars"]
    except (OSError, ValueError, KeyError, TypeError):
        settings = None
    for home, target in targets.items():
        if not isinstance(target, dict) or target.get("runtime") != "antigravity":
            continue
        try:
            state = check(target, installation, settings if isinstance(settings, dict) else None)
        except (OSError, ValueError, KeyError, TypeError):
            state = "config_unknown"
        stream.write(json.dumps(dict(home=home, state=state)) + "\n")
        stream.flush()


def snapshot(installation):
    """The login sample is historical. Never replace current transport status."""
    if sys.platform != "win32":
        return {}
    from codex_login_recovery import login_key
    from paos_installation import effective_data_root, load_installation_descriptor

    try:
        path = journal(effective_data_root(load_installation_descriptor(installation)), login_key())
        rows = map(json.loads, path.read_text(encoding="utf-8").splitlines())
        return {row["home"]: row["state"] for row in rows if "home" in row}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return {}


if __name__ == "__main__":
    from codex_login_recovery import login_key
    from paos_installation import effective_data_root, load_installation_descriptor
    from paos_contact import load_native_targets

    installation, key = Path(sys.argv[1]), sys.argv[2]
    if key != login_key():
        raise SystemExit("Windows login changed")
    data = effective_data_root(load_installation_descriptor(installation))
    with journal(data, key).open("a", encoding="utf-8") as stream:
        inventory(installation, load_native_targets(installation.parent, installation_path=installation) or {}, stream)
