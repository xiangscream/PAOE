"""End-to-end tests for the bundled DSH wake receiver (`adapters/dsh-wake`).

Scope note (host simulation vs live DSH):
- Runs the real `Core/code/paoe/adapters/dsh-wake/index.js` inside a real Node.js
  child process and drives it with PAOE's real `runtime_injection.inject()`
  (`_dsh` transport).
- The DSH `sessionController` is a minimal in-process stub (host simulation),
  not a live DeepSeek Harness daemon or live LLM session.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "Core" / "code" / "paoe" / "scripts"
ADAPTER_INDEX = REPO_ROOT / "Core" / "code" / "paoe" / "adapters" / "dsh-wake" / "index.js"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import paos_contact  # noqa: E402
import runtime_injection  # noqa: E402


def _find_node() -> str | None:
    """Locate Node.js from NODE_BIN, PATH, or a standard DSH install."""
    explicit = os.environ.get("NODE_BIN")
    if explicit and Path(explicit).is_file():
        return explicit
    found = shutil.which("node")
    if found:
        return found
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        dsh_dir = Path(local_app_data) / "Programs" / "DeepSeekHarness"
        if dsh_dir.is_dir():
            for candidate in sorted(dsh_dir.glob("node-*/node.exe"), reverse=True):
                if candidate.is_file():
                    return str(candidate)
    return None


NODE_BIN = _find_node()


HARNESS_RUNNER_JS = r"""
import { pathToFileURL } from 'node:url'
import { createInterface } from 'node:readline'

const adapterPath = process.argv[1]
const port = Number(process.argv[2])
const allowedSessions = new Set(JSON.parse(process.argv[3]))
const busySessions = new Set(JSON.parse(process.argv[4]))
const hostOverride = process.argv[5] || '127.0.0.1'
const extraConfig = JSON.parse(process.argv[6] || '{}')

const mod = await import(pathToFileURL(adapterPath).href)
const calls = []
const controller = {
  async prompt(req) {
    calls.push({ sessionId: req.sessionId, requestId: req.requestId, mode: req.mode, text: req.content?.[0]?.text ?? '' })
    if (!allowedSessions.has(req.sessionId)) {
      throw Object.assign(new Error(`session not found: ${req.sessionId}`), { code: 'session/not-found' })
    }
    if (busySessions.has(req.sessionId)) {
      throw Object.assign(new Error(`session busy: ${req.sessionId}`), { code: 'session/agent-busy' })
    }
    return { accepted: true }
  }
}

let dispose = null
const ctx = {
  get(key) {
    return key === 'sessionController' ? controller : undefined
  },
  effect(fn) {
    dispose = fn()
  }
}

mod.apply(ctx, { host: hostOverride, port, ...extraConfig })

const rl = createInterface({ input: process.stdin })
rl.on('line', (line) => {
  const cmd = line.trim()
  if (cmd === 'calls') {
    process.stdout.write(`CALLS:${JSON.stringify(calls)}\n`)
  } else if (cmd === 'unload') {
    if (typeof dispose === 'function') dispose()
    process.stdout.write('UNLOADED\n')
  } else if (cmd === 'exit') {
    process.exit(0)
  }
})
"""


class DshWakeHostProcess:
    """Manage a simulated DSH host running the real bundled wake receiver."""

    def __init__(self, dsh_home: Path, *, port: int = 0, allowed: list[str] | None = None,
                 busy: list[str] | None = None, host: str = "127.0.0.1",
                 extra_config: dict | None = None):
        self.dsh_home = dsh_home
        self.port = port
        self.allowed = allowed or []
        self.busy = busy or []
        self.host = host
        self.extra_config = extra_config or {}
        self.proc: subprocess.Popen[str] | None = None
        self.receiver_file = dsh_home / "wake-receiver" / "receiver.json"

    def start(self) -> dict:
        assert NODE_BIN is not None
        env = {**os.environ, "DSH_HOME": str(self.dsh_home)}
        self.proc = subprocess.Popen(
            [
                NODE_BIN, "--input-type=module", "-e", HARNESS_RUNNER_JS,
                str(ADAPTER_INDEX), str(self.port),
                json.dumps(self.allowed), json.dumps(self.busy), self.host,
                json.dumps(self.extra_config),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                stderr = self.proc.stderr.read() if self.proc.stderr else ""
                raise RuntimeError(f"receiver exited early ({self.proc.returncode}): {stderr}")
            if self.receiver_file.is_file():
                try:
                    data = json.loads(self.receiver_file.read_text(encoding="utf-8"))
                    if data.get("schema") == "dsh-wake-receiver/v1" and data.get("port"):
                        return data
                except (OSError, ValueError):
                    pass
            time.sleep(0.05)
        raise TimeoutError(f"receiver.json not published at {self.receiver_file}")

    def calls(self) -> list[dict]:
        assert self.proc and self.proc.stdin and self.proc.stdout
        self.proc.stdin.write("calls\n")
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("receiver closed stdout before returning calls")
            if line.startswith("CALLS:"):
                return json.loads(line[len("CALLS:"):])

    def unload(self) -> None:
        assert self.proc and self.proc.stdin and self.proc.stdout
        self.proc.stdin.write("unload\n")
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line or line.strip() == "UNLOADED":
                break

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.poll() is None and self.proc.stdin:
                self.proc.stdin.write("exit\n")
                self.proc.stdin.flush()
                self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait(timeout=5)
        finally:
            for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self.proc = None


@unittest.skipUnless(NODE_BIN, "requires Node.js (PATH, NODE_BIN, or DeepSeekHarness bundled node)")
class DshWakeReceiverTests(unittest.TestCase):
    def _target(self, receiver_file: Path, session_id: str, stop_file: Path,
                *, mode: str = "queue") -> dict:
        return {
            "runtime": "dsh",
            "session_id": session_id,
            "receiver_file": str(receiver_file),
            "mode": mode,
            "stop_file": str(stop_file),
            "lock_file": str(stop_file.parent / "wake.lock"),
        }

    def test_chinese_space_path_auth_stop_and_duplicate_request_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "中文 路径 测试"
            dsh_home = base / "dsh 主目录"
            stop_file = base / "工作区 停止" / "STOP"
            stop_file.parent.mkdir(parents=True, exist_ok=True)

            host = DshWakeHostProcess(dsh_home, port=0, allowed=["sess-alpha"])
            try:
                record = host.start()
                self.assertEqual(record["host"], "127.0.0.1")
                self.assertTrue(Path(record["secretFile"]).is_file())
                secret = Path(record["secretFile"]).read_text(encoding="utf-8").strip()
                self.assertGreaterEqual(len(secret), 32)

                # Unauthorized request must be rejected with 401.
                with self.assertRaises(HTTPError) as unauth:
                    urlopen(Request(f"{record['url']}/health", method="GET"), timeout=5)
                self.assertEqual(unauth.exception.code, 401)
                unauth.exception.close()

                # Browser Origin header must be refused with 403 even with valid secret.
                origin_req = Request(
                    f"{record['url']}/health",
                    headers={"Authorization": f"Bearer {secret}", "Origin": "https://example.com"},
                    method="GET",
                )
                with self.assertRaises(HTTPError) as origin_err:
                    urlopen(origin_req, timeout=5)
                self.assertEqual(origin_err.exception.code, 403)
                origin_err.exception.close()

                # Authorized health check succeeds.
                health_req = Request(
                    f"{record['url']}/health",
                    headers={"Authorization": f"Bearer {secret}"},
                    method="GET",
                )
                with urlopen(health_req, timeout=5) as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["ok"])
                self.assertTrue(health["service"])

                # STOP file must block wake on the PAOE caller side before HTTP admission.
                stop_file.write_text("STOP\n", encoding="utf-8")
                target = self._target(host.receiver_file, "sess-alpha", stop_file)
                with self.assertRaises(runtime_injection.InjectionError) as stopped:
                    runtime_injection.inject(target, "不应送出", request_id="a" * 32)
                self.assertEqual(stopped.exception.state, "native_stopped")
                self.assertEqual(host.calls(), [])
                stop_file.unlink()

                # Duplicate same-requestId reminders: both return accepted, controller invoked ONCE.
                req_id = "1234567890abcdef1234567890abcdef"
                first = runtime_injection.inject(target, "请读原件继续", request_id=req_id)
                second = runtime_injection.inject(target, "请读原件继续", request_id=req_id)
                self.assertTrue(first["accepted"])
                self.assertTrue(second["accepted"])
                self.assertEqual(first["request_id"], req_id)
                self.assertEqual(second["request_id"], req_id)
                self.assertEqual(first["native_disposition"], "queue")
                self.assertEqual(len(host.calls()), 1)
                self.assertEqual(host.calls()[0]["text"], "请读原件继续")
            finally:
                host.close()

    def test_unbound_session_and_port_reclamation_on_unload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "中文 端口 回收"
            dsh_home = base / "dsh home"
            stop_file = base / "STOP"

            host = DshWakeHostProcess(dsh_home, port=0, allowed=["sess-bound"])
            try:
                record = host.start()
                bound_port = int(record["port"])
                self.assertGreater(bound_port, 0)

                # Unbound session returns 404 session/not-found -> binding_lost, and is NOT cached.
                unbound_target = self._target(host.receiver_file, "sess-missing", stop_file)
                req_id = "fedcba0987654321fedcba0987654321"
                for expected_calls in (1, 2):
                    with self.assertRaises(runtime_injection.InjectionError) as missing:
                        runtime_injection.inject(unbound_target, "未绑定测试", request_id=req_id)
                    self.assertEqual(missing.exception.code, "dsh_session_not_found")
                    self.assertEqual(missing.exception.state, "binding_lost")
                    self.assertEqual(len(host.calls()), expected_calls)

                # Clean unload removes receiver.json and reclaims the listening port promptly.
                host.unload()
                self.assertFalse(host.receiver_file.exists())

                with self.assertRaises(runtime_injection.InjectionError) as offline:
                    runtime_injection.inject(unbound_target, "卸载后测试", request_id="b" * 32)
                self.assertEqual(offline.exception.state, "receiver_offline")

                # Verify the exact port can be rebound immediately.
                rebound = False
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    try:
                        sock.bind(("127.0.0.1", bound_port))
                        rebound = True
                        break
                    except OSError:
                        time.sleep(0.05)
                    finally:
                        sock.close()
                self.assertTrue(rebound, f"port {bound_port} was not reclaimed after unload")
            finally:
                host.close()

            # A second receiver instance can also rebind the exact reclaimed port cleanly.
            host2 = DshWakeHostProcess(dsh_home, port=bound_port, allowed=["sess-bound"])
            try:
                record2 = host2.start()
                self.assertEqual(record2["port"], bound_port)
                ok_target = self._target(host2.receiver_file, "sess-bound", stop_file, mode="steer")
                receipt = runtime_injection.inject(ok_target, "复用同端口", request_id="c" * 32)
                self.assertTrue(receipt["accepted"])
                self.assertEqual(receipt["native_disposition"], "steer")
            finally:
                host2.close()

    def test_non_loopback_host_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dsh_home = Path(tmp) / "dsh-nonloopback"
            host = DshWakeHostProcess(dsh_home, port=0, allowed=[], host="0.0.0.0")
            try:
                with self.assertRaises(RuntimeError) as ctx:
                    host.start()
                self.assertIn("loopback 127.0.0.1", str(ctx.exception))
            finally:
                host.close()

    def test_idle_zero_writes_and_contact_view_live_pid_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "空闲 零写入 测试"
            dsh_home = base / "dsh home"
            stop_file = base / "STOP"

            # Even if a legacy config passes heartbeatMs=50, receiver writes once and stays silent.
            host = DshWakeHostProcess(
                dsh_home, port=0, allowed=["sess-idle"], extra_config={"heartbeatMs": 50}
            )
            try:
                record = host.start()
                self.assertEqual(record["liveness"], "pid-and-health")
                self.assertEqual(record["heartbeatAt"], record["startedAt"])
                before_stat = host.receiver_file.stat()
                before_bytes = host.receiver_file.read_bytes()

                time.sleep(0.25)
                after_stat = host.receiver_file.stat()
                after_bytes = host.receiver_file.read_bytes()
                self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)
                self.assertEqual(after_bytes, before_bytes)

                # On-demand /health still reports live status without touching receiver.json.
                secret = Path(record["secretFile"]).read_text(encoding="utf-8").strip()
                health_req = Request(
                    f"{record['url']}/health",
                    headers={"Authorization": f"Bearer {secret}"},
                    method="GET",
                )
                with urlopen(health_req, timeout=5) as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["ok"])
                self.assertEqual(host.receiver_file.stat().st_mtime_ns, before_stat.st_mtime_ns)

                # Backdate heartbeatAt by >1h while PID is alive: _dsh_receiver_view stays prepared.
                aged = {**record, "heartbeatAt": "2020-01-01T00:00:00.000Z"}
                host.receiver_file.write_text(json.dumps(aged), encoding="utf-8")
                target = self._target(host.receiver_file, "sess-idle", stop_file)
                view = paos_contact._dsh_receiver_view(target)
                self.assertTrue(view["prepared"])
                self.assertEqual(view["state"], "receiver_record_present")
                self.assertTrue(view["pid_alive"])

                # Legacy record without PID and >90s heartbeatAt still flags stale.
                no_pid = {k: v for k, v in aged.items() if k != "pid"}
                host.receiver_file.write_text(json.dumps(no_pid), encoding="utf-8")
                stale_view = paos_contact._dsh_receiver_view(target)
                self.assertFalse(stale_view["prepared"])
                self.assertEqual(stale_view["state"], "receiver_record_stale")
                self.assertEqual(stale_view["reason"], "heartbeat_stale")

                # Restore live PID record so clean unload removes receiver.json.
                host.receiver_file.write_text(json.dumps(record), encoding="utf-8")
            finally:
                host.close()

    def test_idempotency_cache_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "bounded-cache"
            dsh_home = base / "dsh home"
            stop_file = base / "STOP"
            host = DshWakeHostProcess(
                dsh_home, port=0, allowed=["sess-cap"],
                extra_config={"maxIdempotencyEntries": 2},
            )
            try:
                host.start()
                target = self._target(host.receiver_file, "sess-cap", stop_file)
                r1, r2, r3 = "1" * 32, "2" * 32, "3" * 32
                runtime_injection.inject(target, "m1", request_id=r1)
                runtime_injection.inject(target, "m2", request_id=r2)
                runtime_injection.inject(target, "m3", request_id=r3)
                # Cache cap is 2: r2 and r3 remain deduplicated, r1 was evicted.
                runtime_injection.inject(target, "m2-dup", request_id=r2)
                runtime_injection.inject(target, "m3-dup", request_id=r3)
                self.assertEqual(len(host.calls()), 3)
                runtime_injection.inject(target, "m1-after-evict", request_id=r1)
                self.assertEqual(len(host.calls()), 4)
            finally:
                host.close()


if __name__ == "__main__":
    unittest.main()
