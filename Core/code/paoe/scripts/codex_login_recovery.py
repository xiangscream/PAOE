"""One opt-in maintenance batch per Windows login, after a real Owner prompt.

The receiver Hook must return before Desktop handles new calls. Its detached
worker inherits only the initiating Owner's identity, never any prompt text.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

from codex_login_check import inspect_owner
from paos_activity import child_environment
from paos_installation import effective_data_root, load_installation_descriptor, resolve_installation_path
from paos_local_writer import edit_file
from wakeup_native.codex_app_tools import CodexDesktop
from wakeup_native.codex_transport import current_pipe, desktop_scope

OFFLINE = {"process_not_running", "process_identity_mismatch", "runtime_file_missing"}
MESSAGE = ("PAOE 登录维护。仅核本人原会话接收器。若已就绪，仅回复就绪。"
           "若本人工位未暂停且进程确已退出，在本人原 Desktop 执行一次 paos wake prepare-current 并核状态。"
           "不重发旧信，不处理其他业务，不改绑定、模型或 STOP，不转发。")
ERRORS = (OSError, EOFError, ValueError, KeyError, TypeError, RuntimeError)


def login_key():
    import winreg
    key = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
        boot, kind = winreg.QueryValueEx(handle, "BootId")
    sid = subprocess.check_output(
        [str(Path(os.environ["SystemRoot"]) / "System32/whoami.exe"), "/logonid"],
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=3,
    ).decode("ascii").strip()
    if kind != winreg.REG_DWORD or not re.fullmatch(r"S-1-5-5-\d+-\d+", sid):
        raise ValueError("Windows login identity unavailable")
    return f"{boot}-{sid}"


def folder(descriptor):
    return effective_data_root(descriptor) / "runtime-injection/codex-desktop"


def record(stream, owner, state, **fields):
    stream.write(json.dumps(dict(owner=owner, state=state, **fields)) + "\n")
    stream.flush()


def verified(descriptor, owner, expected):
    return (inspect_owner(descriptor, owner, expected) == "prepared"
            and os.environ["CODEX_APP_TOOLS_PIPE_PATH"] == current_pipe(
                folder(descriptor) / "transport.json", desktop_scope(os.environ)))


def launch_once(owner, session):
    """Never make the interactive Hook wait for a Desktop tool call."""
    try:
        path = resolve_installation_path()
        descriptor = load_installation_descriptor(path)
        root = folder(descriptor)
        policy = root / "recovery.json"
        if not policy.is_file():
            return
        key = login_key()
        journal = root / f"recovery-{key}.jsonl"
        if journal.exists():
            return
        roster = json.loads(policy.read_bytes())
        if not isinstance(roster, dict):
            raise ValueError("Invalid recovery roster")
        expected = roster.get(owner)
        if not expected or expected["session"] != session or not verified(descriptor, owner, expected):
            return
        # Serialize just the launch. A failed CreateProcess cannot have sent
        # anything. Once it returns, even a lost worker is never replayed.
        with edit_file(journal):
            if journal.exists():
                return
            with journal.open("x", encoding="utf-8") as stream:
                record(stream, owner, "reserved")
            try:
                subprocess.Popen(
                    [sys.executable, "-B", "-X", "utf8", __file__, owner, key],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_BREAKAWAY_FROM_JOB,
                    env=dict(child_environment('codex'), CODEX_THREAD_ID=session, PAOS_INSTALLATION_FILE=str(path)),
                )
            except OSError:
                journal.unlink()
                raise
    except ERRORS + (subprocess.SubprocessError,) as exc:
        print(f"login_recovery_not_started: {type(exc).__name__}", file=sys.stderr)


def recover(descriptor, owner, stream):
    policy = folder(descriptor) / "recovery.json"
    original = policy.read_bytes()
    roster = json.loads(original)
    if roster[owner]["session"] != os.environ.get("CODEX_THREAD_ID"):
        record(stream, owner, "caller_changed")
        return
    for seat, pinned in roster.items():
        if seat == owner:
            continue
        phase = "not_submitted"
        try:
            state = inspect_owner(descriptor, seat, pinned)
            if state not in OFFLINE:
                record(stream, seat, state)
                continue
            if not verified(descriptor, owner, roster[owner]) or policy.read_bytes() != original:
                record(stream, owner, "caller_or_policy_changed")
                return
            thread = pinned["session"]
            client, status = CodexDesktop().locate(thread)
            if status not in {"idle", "notLoaded"}:
                record(stream, seat, "not_idle")
                continue
            # Coordinate with the same-seat prepare lock only for the final
            # check. Holding it across wake would block the target's Hook.
            with edit_file(Path(pinned["runtime"])):
                if policy.read_bytes() != original or not verified(descriptor, owner, roster[owner]):
                    record(stream, owner, "caller_or_policy_changed")
                    return
                state = inspect_owner(descriptor, seat, pinned)
                if state not in OFFLINE:
                    record(stream, seat, state)
                    continue
                request = uuid4().hex
                record(stream, seat, "reserved_before_submit", request_id=request)
            if Path(pinned["stop"]).exists() or Path(roster[owner]["stop"]).exists():
                record(stream, seat, "stopped")
                continue
            phase = "uncertain"
            client.wake(thread, MESSAGE, request_id=request)
            record(stream, seat, "submitted", request_id=request)
        except ERRORS as exc:
            record(stream, seat, phase, error=type(exc).__name__)
    record(stream, owner, "batch_finished")


if __name__ == "__main__":
    caller, key = sys.argv[1:]
    installation = load_installation_descriptor(resolve_installation_path())
    if key != login_key():
        raise SystemExit("Windows login changed")
    journal = folder(installation) / f"recovery-{key}.jsonl"
    with edit_file(journal):
        rows = journal.read_text(encoding="utf-8").splitlines()
        if len(rows) != 1 or json.loads(rows[0]) != dict(owner=caller, state="reserved"):
            raise SystemExit("No pending launch")
        with journal.open("a", encoding="utf-8") as stream:
            record(stream, caller, "started")
    with journal.open("a", encoding="utf-8") as stream:
        try:
            recover(installation, caller, stream)
        except ERRORS as exc:
            record(stream, caller, "interrupted", error=type(exc).__name__)
            raise SystemExit(1)
