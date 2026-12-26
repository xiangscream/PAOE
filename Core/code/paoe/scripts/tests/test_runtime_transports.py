"""Transport split boundaries: Dot relay and public wrapper compatibility."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import runtime_injection as injection
from runtime_transports import base


DOT_ADAPTER = """import json, sys
from pathlib import Path
payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
calls = Path(__file__).with_name("calls.jsonl")
with calls.open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(payload, ensure_ascii=False) + "\\n")
if payload.get("message") == "BRIDGE_REJECT":
    print("bridge rejected fixture", file=sys.stderr)
    raise SystemExit(2)
print(json.dumps({"accepted": True, "bridge_phase": "queued"}, ensure_ascii=False))
"""


class TransportSplitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        adapter = self.root / "paoe-dot" / "wake.py"
        adapter.parent.mkdir(parents=True)
        adapter.write_text(DOT_ADAPTER, encoding="utf-8")
        self.calls = adapter.with_name("calls.jsonl")
        self.target = {"runtime": "dot", "session_id": "cloud-session", "reminder_key": "mail:cloud-1"}
        home = patch("runtime_transports.dot.adapter_path", return_value=adapter)
        home.start()
        self.addCleanup(home.stop)

    def rows(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text(encoding="utf-8").splitlines()]

    def test_dot_cloud_bridge_relay_forwards_once_and_returns_receipt(self):
        request_id = "a" * 32
        result = injection.inject(self.target, "云桥原话\n中文", request_id=request_id)
        self.assertTrue(result["accepted"])
        self.assertEqual((result["runtime"], result["session_id"], result["request_id"]),
                         ("dot", "cloud-session", request_id))
        self.assertEqual(result["bridge_phase"], "queued")
        self.assertEqual(self.rows(), [{
            "recipient": "cloud-session", "key": "mail:cloud-1",
            "message": "云桥原话\n中文", "request_id": request_id,
        }])

    def test_dot_stop_prevents_adapter_process(self):
        stop = self.root / "STOP"
        stop.touch()
        target = {**self.target, "stop_file": str(stop)}
        with self.assertRaises(injection.InjectionError) as raised:
            injection.inject(target, "should not leave")
        self.assertEqual(raised.exception.code, "native_stopped")
        self.assertEqual(self.rows(), [])

    def test_dot_bridge_failure_is_a_definite_no_send_result_without_retry(self):
        with self.assertRaises(injection.InjectionError) as raised:
            injection.inject(self.target, "BRIDGE_REJECT")
        self.assertIn("bridge rejected fixture", str(raised.exception))
        self.assertEqual(len(self.rows()), 1)
        self.assertFalse(raised.exception.details()["retry"])

    def test_public_error_types_and_transport_hooks_keep_one_contract(self):
        self.assertIs(injection.InjectionError, base.InjectionError)
        self.assertIs(injection.InjectionUncertain, base.InjectionUncertain)
        self.assertTrue(issubclass(injection.InjectionUncertain, injection.InjectionError))
        for name in ("inject", "confirm_submission", "_windows_native", "_request", "_native_lock", "main"):
            self.assertTrue(callable(getattr(injection, name)), name)
        for removed in ("_codex", "_opencode", "_antigravity", "_dsh", "_dot", "_check_stop",
                        "_codex_extension_send", "_opencode_preflight_error", "_opencode_v2_connection",
                        "_dsh_config", "_extension_reminder"):
            self.assertFalse(hasattr(injection, removed), removed)


if __name__ == "__main__":
    unittest.main()
