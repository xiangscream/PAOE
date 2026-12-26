"""Prepare the current Windows App conversation and verify its local receiver."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

sys.dont_write_bytecode = True
# Embedded Python does not add the script directory to sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from wake_entry import context


def register(root, agent, session, scripts):
    """Create one dedicated Sidecar project, rejecting conflicting files before activation."""
    if str(UUID(session)) != session or not (root / "antigravity/conversations" / (session + ".db")).is_file():
        raise ValueError("请提供本机 Antigravity App 原会话 ID")
    key = "paoe-wake-" + agent.lower()
    folder = root / "config/sidecars" / key
    runtime = root / "antigravity/sidecar_data" / key / "data/wake-receiver.json"
    stop = folder / "STOP"
    script = scripts / "wakeup_native/antigravity_sidecar.py"
    if stop.exists() or not script.is_file():
        raise ValueError("请检查 STOP 与安装脚本")
    cfg = root / "config/config.json"
    original = cfg.read_bytes()
    settings = json.loads(original)
    sidecars = settings.setdefault("sidecars", {})
    current = sidecars.get(key)
    if current is not None and current.get("enabled") is not True:
        raise ValueError("已有停用记录，请本人确认")
    projects = root / "config/projects"
    existing = [f for f in projects.glob("*.json")
                if (json.loads(f.read_bytes()).get("sidecar") or {}).get("sidecarId") == key]
    if len(existing) > 1:
        raise ValueError("同一 Sidecar 存在多个项目登记")
    if current:
        project_id = str(UUID(current["projectId"]))
    elif existing:
        project_id = str(UUID(existing[0].stem))
    else:
        project_id = str(uuid4())
    if existing and existing[0].stem != project_id:
        raise ValueError("宿主项目与配置不一致")
    project = root / "config/projects" / (project_id + ".json")
    target = folder / "contact-target.json"
    files = {
        folder / "sidecar.json": {
            "display_name": "PAOE wake " + agent, "command": Path(sys.executable).as_posix(),
            "args": [script.as_posix(), "--conversation", session, "--stop-file", stop.as_posix()],
            "restart_policy": "on-failure"},
        target: {"runtime_file": runtime.as_posix(), "stop_file": stop.as_posix()},
        project: {"id": project_id, "name": key, "projectResources": {},
                  "permissionGrants": {"permissionGrants": {}, "v2Migrated": True},
                  "sidecar": {"sidecarId": key}},
    }
    for path, data in files.items():
        if path.exists() and json.loads(path.read_bytes()) != data:
            raise ValueError(f"现有文件不匹配，请核对 {path}")
    for path, data in files.items():
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf8") as out:
                json.dump(data, out, ensure_ascii=False, indent=2)
    if not current:
        sidecars[key] = {"enabled": True, "projectId": project_id, "schemaVersion": 1}
        with NamedTemporaryFile("w", encoding="utf8", dir=cfg.parent, delete=False) as out:
            temp = Path(out.name)
            json.dump(settings, out, ensure_ascii=False, indent=2)
        try:
            if cfg.read_bytes() != original:
                raise ValueError("App 配置发生变化，请核对后再试")
            temp.replace(cfg)
        finally:
            temp.unlink(missing_ok=True)
    return target, runtime


def verify(runtime, session):
    data = json.loads(runtime.read_bytes())
    from runtime_transports.base import origin
    endpoint = urlsplit(origin(data["endpoint"]))
    if (data["targets"] != [session] or not data.get("token") or endpoint.scheme != "http"
            or endpoint.hostname != "127.0.0.1" or not endpoint.port):
        raise ValueError("接收器目标或本机地址错误")
    with socket.create_connection(("127.0.0.1", endpoint.port), timeout=2):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-file", default=os.environ.get("PAOS_INSTALLATION_FILE"))
    parser.add_argument("--home", help="从主体共享入口接入已登记的员工号")
    parser.add_argument("--session-id", required=True)
    args = parser.parse_args()
    install, _, scripts, home, ref = context(args.installation_file, home_id=args.home)
    from paos_contact import load_native_targets
    agent = ref["home_id"]
    from paos_wake_delivery import target_for_home
    root = Path.home() / ".gemini"
    key = "paoe-wake-" + agent.lower()
    stop = root / "config/sidecars" / key / "STOP"
    grant = root / "antigravity/sidecar_data" / key / "data/wake-receiver.json"

    def binding(targets):
        old = target_for_home(targets, agent, install)
        if any(t.get("runtime") == "antigravity" and t.get("session_id") == args.session_id
               and t is not old for t in targets.values()):
            raise ValueError("原会话已归属另一工位")
        if old and (old["runtime"] != "antigravity" or old["session_id"] != args.session_id
                    or Path(old.get("stop_file") or "") != stop
                    or Path(old.get("runtime_file") or "") != grant):
            raise ValueError("已有绑定不匹配，请按原工位核对")
        return old

    def read_targets():
        return load_native_targets(scripts.parent, installation_path=install) or {}

    old = binding(read_targets())
    target, runtime = register(root, agent, args.session_id, scripts)
    deadline = time.monotonic() + 15
    while not runtime.exists() and time.monotonic() < deadline:
        time.sleep(0.25)
    verify(runtime, args.session_id)
    from paos_wakeup import bind_wakeup
    settings = root / "config/config.json"

    def check_enabled():
        entry = json.loads(settings.read_bytes())["sidecars"][key]
        project = root / "config/projects" / (str(UUID(entry["projectId"])) + ".json")
        if (entry["enabled"] is not True or stop.exists()
                or json.loads(project.read_bytes())["sidecar"]["sidecarId"] != key):
            raise ValueError("Sidecar 已暂停或宿主项目已变更")

    def before_bind(targets):
        if binding(targets) != old:
            raise ValueError("等待期间绑定发生变化")
        check_enabled()

    if not old:
        bind_wakeup(root=Path(ref["project_root"]), project_id=ref["project_id"], agent_id=agent,
                    runtime_id="", native_session_id=args.session_id, driver_name="antigravity",
                    driver_config={"runtime_file": grant.as_posix(), "stop_file": stop.as_posix()},
                    installation_path=install, before_bind=before_bind)
    if not binding(read_targets()):
        raise ValueError("未读到有效绑定")
    check_enabled()
    verify(runtime, args.session_id)
    if args.home is not None:
        # The plugin client parses a single JSON response. Listening is not a read receipt.
        print(json.dumps({"ok": True, "home": agent, "listening": True}))
    else:
        print("接收器已监听。待同事发一封验收信，本人实读并回告标记。")


if __name__ == "__main__":
    main()
