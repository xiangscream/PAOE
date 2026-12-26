"""Passive, exact-self reminder endpoint owned by a Codex Desktop thread.

Start inside the target's own Desktop environment. No caller/pipe arguments,
tool proxy, thread selector, model override, consumer, or automatic resend.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import hmac
import json
import ntpath
import os
import re
import secrets
import sys
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError

from wakeup_native.codex_app_tools import DesktopPipeClient
from paos_event_server import ReceiverServer
from paos_contact import _codex_receiver_view
from runtime_injection import _native_lock, _request
from wakeup_native.diagnostics import exception_fields, transport_fields
from wakeup_native.process_identity import process_snapshot, stop_windows_instance, valid_identity
from wakeup_native.codex_transport import TRANSPORT_ENV, desktop_scope, current_pipe


class ReceiverError(RuntimeError):
    def __init__(self, code, detail, status=409, *, diagnostic=None):
        super().__init__(detail)
        self.code = code
        self.status = status
        self.diagnostic = transport_fields(diagnostic)


def _native_status(value):
    if value is None:
        return "not_returned"
    if isinstance(value, str) and value in {"active", "idle", "notLoaded", "systemError"}:
        return value
    return "unrecognized"


def desktop_connection_identity(pipe):
    """Compare captured Windows pipe locators without publishing the locator."""
    return "sha256:" + hashlib.sha256(ntpath.normcase(pipe).encode("utf-8")).hexdigest()


class SelfReminder:
    def __init__(self, client, session_id, stop_file, process_identity=None, desktop_connection_id=None,
                 transport_file=None, transport_scope=None):
        self.client = client
        self.session_id = session_id
        self.stop_file = Path(stop_file)
        self.process_identity = process_identity
        self.desktop_connection_id = desktop_connection_id
        self.transport_file = transport_file
        self.transport_scope = transport_scope

    def status(self):
        """Return only the authenticated target's own session/instance proof."""
        result = {"session_id": self.session_id, "pid": os.getpid(),
                  "process_identity": self.process_identity}
        if self.desktop_connection_id is not None:
            result["desktop_connection_id"] = self.desktop_connection_id
        if self.transport_file is not None:
            result["application_transport"] = True
            result["application_transport_file"] = str(self.transport_file)
            result["application_transport_scope"] = self.transport_scope
        return result

    @classmethod
    def from_desktop(cls, stop_file, *, environment=None):
        environment = os.environ if environment is None else environment
        session = environment.get("CODEX_THREAD_ID", "").strip()
        pipe = environment.get("CODEX_APP_TOOLS_PIPE_PATH", "").strip()
        if not session or not pipe:
            raise ReceiverError("codex_caller_unavailable", "Start from the target's own Codex Desktop environment", 503)
        transport_file = environment.get(TRANSPORT_ENV)
        return cls(DesktopPipeClient(pipe, session), session, stop_file,
                   desktop_connection_id=desktop_connection_identity(pipe), transport_file=transport_file,
                   transport_scope=desktop_scope(environment) if transport_file else None)

    def send(self, payload, *, observe=None, request_id=None):
        """Validate exact self-thread + STOP *before* native submission.

        The passive receiver cannot select a different thread or become a
        general Desktop API proxy. A success is acceptance, not completion.
        """
        if not isinstance(payload, dict) or set(payload) != {"session_id", "message"}:
            raise ReceiverError("invalid_request", "Only session_id and message are accepted", 400)
        if payload["session_id"] != self.session_id:
            raise ReceiverError("target_not_granted", "This receiver can remind only its own thread", 403)
        if not isinstance(payload["message"], str) or not payload["message"].strip():
            raise ReceiverError("invalid_request", "message must be nonempty text", 400)
        if self.stop_file.exists():
            raise ReceiverError("native_stopped", "Explicit STOP prevents native injection")
        if self.transport_file is not None:
            try:
                pipe = current_pipe(self.transport_file, self.transport_scope)
            except (OSError, ValueError) as exc:
                raise ReceiverError("desktop_transport_unavailable", "Own application transport is unavailable", 503,
                                    diagnostic={"phase": "status_read", "operation": "application_transport",
                                                **exception_fields(exc)}) from exc
            if pipe != self.client.pipe_path:
                self.client = DesktopPipeClient(pipe, self.session_id)
                self.desktop_connection_id = desktop_connection_identity(pipe)
        if observe:
            observe("status_read_started")
        try:
            status = self.client.thread_status(self.session_id)
        except (OSError, EOFError, RuntimeError) as exc:
            raise ReceiverError("native_unreachable", f"Own Desktop status is unavailable ({type(exc).__name__})", 503,
                                diagnostic={"phase": "status_read", **exception_fields(exc)}) from exc
        if observe:
            observe("status_read_returned", native_status=_native_status(status))
        if not isinstance(status, str) or status not in {"active", "idle", "notLoaded"}:
            raise ReceiverError("native_unavailable", f"Target is not wakeable: {status}", 503,
                                diagnostic={"phase": "status_read", "native_status": _native_status(status)})
        if self.stop_file.exists():
            raise ReceiverError("native_stopped", "Explicit STOP prevents native injection")
        if observe:
            observe("native_submit_started")
        try:
            options = {"request_id": request_id} if request_id is not None else {}
            self.client.wake(self.session_id, payload["message"], **options)
        except (OSError, EOFError, RuntimeError, json.JSONDecodeError, UnicodeError) as exc:
            # Sending may already have reached Desktop. Never retry it here.
            raise ReceiverError("delivery_not_confirmed", f"Own Desktop send receipt is unavailable ({type(exc).__name__}); do not resend", 502,
                                diagnostic={"phase": "native_submit", **exception_fields(exc)}) from exc
        if observe:
            observe("native_result_returned")
        return {"accepted": True, "session_id": self.session_id, "completed": False,
                "process_identity": self.process_identity,
                "native_status_before_submit": status}


def make_server(reminder, token, lifecycle=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # No HTTP access log containing caller content or credentials.

        def do_POST(self):
            self.request_id = None
            self.started_at = time.monotonic()
            if self.path != "/send":
                self.reply(404, {"error": "unknown_endpoint"})
                return
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
                self.reply(401, {"error": "authorization_required"})
                return
            supplied_id = self.headers.get("X-PAOS-Request-ID")
            # Missing IDs get a local correlation ID; they never grant access.
            self.request_id = supplied_id if supplied_id is not None else uuid.uuid4().hex
            if transport_fields({"request_id": self.request_id}).get("request_id") != self.request_id:
                self.request_id = None
                self.reply(400, {"error": "invalid_request", "retry": False})
                return
            self.observe("request_received")
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                result = reminder.send(payload, observe=self.observe, request_id=supplied_id)
            except ValueError as exc:
                self.observe("request_rejected", error_code="invalid_request", **exception_fields(exc))
                self.reply(400, {"error": "invalid_request", "retry": False})
                return
            except ReceiverError as exc:
                self.observe("native_result_unknown" if exc.code == "delivery_not_confirmed" else "request_rejected",
                             error_code=exc.code, **exc.diagnostic)
                self.reply(exc.status, {"error": exc.code, "retry": False,
                                        "diagnostic": {"request_id": self.request_id, **exc.diagnostic}})
                return
            self.reply(200, {**result, "request_id": self.request_id})

        def do_GET(self):
            self.request_id = None
            self.started_at = time.monotonic()
            if self.path != "/status":
                self.reply(404, {"error": "unknown_endpoint"})
                return
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
                self.reply(401, {"error": "authorization_required"})
                return
            self.reply(200, reminder.status())

        def observe(self, event, **fields):
            if lifecycle is None or self.request_id is None:
                return
            row = {"request_id": self.request_id,
                   "elapsed_ms": round((time.monotonic() - self.started_at) * 1000), **fields}
            try:
                record_lifecycle(lifecycle, event, **row)
            except OSError as exc:
                # Observability failure cannot change delivery or replay a send.
                print(json.dumps({"event": "request_log_failed", "request_id": self.request_id,
                                  **exception_fields(exc)}), file=sys.stderr, flush=True)

        def reply(self, status, body):
            data = json.dumps(body).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError as exc:
                self.observe("http_reply_failed", phase="http_reply", http_status=status, **exception_fields(exc))
                return  # The peer is gone. Record the failure; never send again.
            self.observe("http_reply_returned", http_status=status)

    # Single request execution at a time, including the native status/send pair.
    return ReceiverServer(("127.0.0.1", 0), Handler)


READY_EVENT = "PAOE_CODEX_START_EVENT"


@contextmanager
def startup_event(name: str):
    """One Windows event for one cold launch, gone when both ends close.

    A child that arrives after the Hook has left can independently create
    and release this event. No marker file or subscription is needed.
    """
    from paos_content_watch_win32 import api
    import ctypes as c

    kernel = api()
    handle = kernel.CreateEventW(None, True, False, name)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        yield handle
    finally:
        kernel.CloseHandle(handle)


def serve(runtime_file, stop_file):
    runtime_file = Path(runtime_file)
    runtime_file.parent.mkdir(parents=True, exist_ok=True)
    lifecycle_file = runtime_file.with_name(runtime_file.name + ".lifecycle.jsonl")
    fd = os.open(lifecycle_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as lifecycle:
        record_lifecycle(lifecycle, "starting", parent_pid=os.getppid(), python=sys.executable)
        returned = False
        try:
            serve_owned_runtime(runtime_file, stop_file, lifecycle)
            returned = True
        finally:
            error = None if returned else sys.exc_info()[1]
            record_lifecycle(lifecycle, "exit", outcome="exception" if error else "normal_return",
                             exception_type=type(error).__name__ if error else None,
                             error_code=error.code if isinstance(error, ReceiverError) else None)


def record_lifecycle(stream, event, **fields):
    # Fixed operational fields only: never exception text, payload, token or pipe.
    row = {"at": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(), "event": event, **fields}
    stream.write(json.dumps(row) + "\n")
    stream.flush()


def serve_owned_runtime(runtime_file, stop_file, lifecycle):
    reminder = SelfReminder.from_desktop(stop_file)
    if reminder.stop_file.exists():
        raise ReceiverError("native_stopped", "Original STOP prevents receiver prepare; leave the grant unchanged")
    target = {"runtime": "codex", "session_id": reminder.session_id, "stop_file": str(reminder.stop_file),
              "extension": {"receiver_runtime_file": str(runtime_file)}}
    # Share the existing Windows/Linux native lock with senders and preparers.
    with _native_lock(target):
        if runtime_file.exists():
            view = _codex_receiver_view(target)
            if view.get("reason") == "legacy_identity_unverified":
                migrate_legacy_runtime(runtime_file, reminder, lifecycle)
                return  # Keep the authenticated original receiver, not this launcher PID.
            if view["state"] not in {"process_not_running", "process_identity_mismatch"}:
                raise ReceiverError("receiver_not_rotatable", "Existing grant is live, unknown or not this thread; keep it unchanged")
            archive = runtime_file.with_name(f"{runtime_file.name}.stale-{view['pid']}-{time.time_ns()}.json")
            runtime_file.rename(archive)
            record_lifecycle(lifecycle, "stale_archived", old_pid=view["pid"], archive=str(archive))
        server, runtime = publish_owned_runtime(runtime_file, reminder, lifecycle)
    try:
        record_lifecycle(lifecycle, "ready", session_id=reminder.session_id, endpoint=runtime["endpoint"])
        # Only signal once the registration has been published and unlocked.
        # The receiving owner still verifies the original /status endpoint.
        if name := os.environ.pop(READY_EVENT, ""):
            from paos_content_watch_win32 import set_event
            with startup_event(name) as handle:
                set_event(handle)
        server.serve_forever()
    finally:
        server.server_close()
        runtime_file.unlink()


def publish_owned_runtime(runtime_file, reminder, lifecycle=None):
    process = process_snapshot(os.getpid())
    if process["alive"] is not True or not valid_identity(process.get("identity")):
        raise ReceiverError("process_identity_unavailable", "Own OS process instance is not verified", 503)
    reminder.process_identity = process["identity"]
    token = secrets.token_urlsafe(32)
    server = make_server(reminder, token, lifecycle)
    runtime = {"schema": "paos-codex-self-reminder/v1", "pid": os.getpid(),
               "process_identity": process["identity"],
               "receiver_behavior": "native_followup",
               "endpoint": f"http://127.0.0.1:{server.server_port}",
               "session_id": reminder.session_id, "token": token}
    if reminder.transport_file is not None:
        runtime["application_transport"] = True
    try:
        # Exclusive creation prevents a second launcher replacing a live grant.
        fd = os.open(runtime_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError:
        server.server_close()
        raise
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(runtime, stream)
    except OSError:
        server.server_close()
        runtime_file.unlink()
        raise
    return server, runtime


def verified_owned_runtime(runtime_file, reminder):
    """Verify the exact Owner, invocation, instance and authenticated rejection.

    The existing endpoint checks self and rejects an empty message before any
    Desktop read/send. A reachable port or an unauthenticated 400 is insufficient.
    """
    original = runtime_file.read_bytes()
    old = json.loads(original)
    process = process_snapshot(old["pid"], str(runtime_file), str(reminder.stop_file))
    if process["alive"] is not True or process.get("invocation_matches") is not True or not valid_identity(process.get("identity")):
        raise ReceiverError("legacy_receiver_unverified", "Legacy receiver invocation is not verified", 503)
    if "process_identity" in old and old["process_identity"] != process["identity"]:
        raise ReceiverError("receiver_identity_mismatch", "Registered process instance changed; keep registration", 503)
    try:
        _request({"timeout_seconds": 2}, old["endpoint"], "POST", "/send",
                 {"session_id": reminder.session_id, "message": ""}, token=old["token"])
    except HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
            verified = exc.code == 400 and isinstance(body, dict) and body.get("error") == "invalid_request"
        except (ValueError, OSError):
            verified = False
    except (URLError, OSError, ValueError):
        verified = False
    else:
        verified = False
    final = process_snapshot(old["pid"], str(runtime_file), str(reminder.stop_file))
    if (not verified or final != process or runtime_file.read_bytes() != original
            or reminder.stop_file.exists()):
        raise ReceiverError("legacy_receiver_unverified", "Legacy authenticated identity changed or is unavailable; keep registration", 503)
    return original, old, process


def reusable_owned_runtime(runtime_file, stop_file, *, environment=None, expected_pid=None):
    """Reuse a verified current connection, or retire a verified old connection.

    PID readiness is not Desktop connection readiness. Only a real Owner
    environment supplies the current connection identity. Preparation must not
    call back into the Desktop that is waiting for this hook; normal sends
    check native thread readiness separately.
    """
    reminder = SelfReminder.from_desktop(stop_file, environment=environment)
    target = {"runtime": "codex", "session_id": reminder.session_id, "stop_file": str(reminder.stop_file),
              "extension": {"receiver_runtime_file": str(runtime_file)}}
    with _native_lock(target):
        if reminder.stop_file.exists():
            raise ReceiverError("native_stopped", "Original STOP prevents receiver prepare")
        view = _codex_receiver_view(target)
        # During automatic startup, observe only the new child. Never retire a receiver here.
        if expected_pid is not None and view.get("pid") != expected_pid:
            return None
        if (view["state"] in {"process_not_running", "process_identity_mismatch", "runtime_file_missing"}
                or view.get("reason") == "legacy_identity_unverified"):
            return None
        if view.get("prepared") is not True:
            raise ReceiverError("receiver_connection_unknown", "Own receiver instance is unverified; keep registration", 503)
        original = runtime_file.read_bytes()
        old = json.loads(original)
        try:
            status, code = _request({"timeout_seconds": 2}, old["endpoint"], "GET", "/status", token=old["token"])
            if (code != 200 or not isinstance(status, dict)
                    or status.get("session_id") != reminder.session_id or status.get("pid") != old["pid"]
                    or status.get("process_identity") != old["process_identity"]):
                raise ReceiverError("receiver_connection_unknown", "Receiver identity response does not match registration", 503)
            connection = status.get("desktop_connection_id")
            if not isinstance(connection, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", connection):
                raise ReceiverError("receiver_connection_unknown", "Receiver lacks connection identity; Owner must load accepted code with --update-current", 503)
        except (OSError, EOFError, RuntimeError, ValueError, UnicodeError, HTTPException) as exc:
            if isinstance(exc, ReceiverError):
                raise
            raise ReceiverError("receiver_connection_unknown", f"Own connection proof unavailable ({type(exc).__name__}); keep registration", 503) from exc
        if reminder.stop_file.exists():
            raise ReceiverError("native_stopped", "Original STOP prevents receiver prepare")
        if runtime_file.read_bytes() != original:
            raise ReceiverError("receiver_connection_unknown", "Receiver registration changed; keep it unchanged", 503)
        if reminder.transport_file is not None:
            shared = status.get("application_transport")
            if shared is not None and type(shared) is not bool:
                raise ReceiverError("receiver_connection_unknown", "Receiver capability is unverified", 503)
            if shared is True:
                if (status.get("application_transport_file") != str(reminder.transport_file)
                        or status.get("application_transport_scope") != reminder.transport_scope):
                    raise ReceiverError("receiver_connection_unknown", "Receiver application scope differs", 503)
                return old["pid"]  # Each new request selects the verified published connection.
            # A verified old receiver must load shared-transport behavior once.
        elif hmac.compare_digest(connection, reminder.desktop_connection_id):
            return old["pid"]
        if expected_pid is not None:
            raise ReceiverError("receiver_connection_unknown", "New receiver lacks the expected connection", 503)
        verified, _, process = verified_owned_runtime(runtime_file, reminder)
        if verified != original:
            raise ReceiverError("receiver_connection_unknown", "Receiver registration changed before retirement", 503)
        stop_windows_instance(old["pid"], process["identity"])
        return None  # Normal prepare archives the exact retired grant and starts with the current environment.


def retire_owned_runtime(runtime_file, stop_file):
    """Explicit Windows Owner update; normal SessionStart never calls this."""
    reminder = SelfReminder.from_desktop(stop_file)
    target = {"runtime": "codex", "session_id": reminder.session_id, "stop_file": str(reminder.stop_file),
              "extension": {"receiver_runtime_file": str(runtime_file)}}
    with _native_lock(target):
        if reminder.stop_file.exists():
            raise ReceiverError("native_stopped", "Original STOP prevents receiver update")
        view = _codex_receiver_view(target)
        if view["state"] in {"process_not_running", "process_identity_mismatch"} or view["reason"] == "runtime_file_missing":
            return  # Normal prepare handles an absent or positively stale registration.
        if view["prepared"] is not True and view["reason"] != "legacy_identity_unverified":
            raise ReceiverError("receiver_update_unverified", "Own receiver instance is unknown or foreign; keep registration", 503)
        _, old, process = verified_owned_runtime(runtime_file, reminder)
        stop_windows_instance(old["pid"], process["identity"])
        # Keep the exact old registration; normal prepare archives it after exit.


def migrate_legacy_runtime(runtime_file, reminder, lifecycle):
    original, old, process = verified_owned_runtime(runtime_file, reminder)
    archive = runtime_file.with_name(f"{runtime_file.name}.legacy-{old['pid']}-{time.time_ns()}.json")
    with os.fdopen(os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(original)
    updated = {**old, "process_identity": process["identity"]}
    temp = runtime_file.with_name(f"{runtime_file.name}.identity-{time.time_ns()}.tmp")
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as stream:
            json.dump(updated, stream)
        os.replace(temp, runtime_file)
    finally:
        temp.unlink(missing_ok=True)
    record_lifecycle(lifecycle, "identity_migrated", old_pid=old["pid"], archive=str(archive))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-file", required=True)
    parser.add_argument("--stop-file", required=True)
    args = parser.parse_args()
    serve(args.runtime_file, args.stop_file)


if __name__ == "__main__":
    main()
