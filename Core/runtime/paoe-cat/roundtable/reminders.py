"""Ask PAOE to wake each selected reader at the original CAT message.

The local PAOE CLI owns delivery and native wake policy. CAT never polls
a recipient, retries a native request or copies discussion text.

Every command carries the global ``--json`` flag, so the CLI prints one JSON
document instead of prose. Success is parsed directly; a failure is read from
that JSON as ``error_code`` plus ``error``, and the exit code is kept. No
heuristic scan for the first ``{`` is used to recover a failure.

The reported outcome carries the CLI's own machine fields, never a reason
inferred from a sentence. When the CLI succeeds but the native target does not
accept the injection (``ok=true, accepted=false``), the outcome keeps the
native ``state`` (``native_rejected``, ``not_configured``, ...) and
``error_type``, plus a machine ``error_code`` and the exit code when present. A
field the CLI did not report stays absent: a busy rejection is never guessed
from the free-form ``error`` text, and that text is never the record.
"""
from __future__ import annotations

import json
import subprocess

from roundtable.errors import IdentityResolutionError
from roundtable.identity import NO_WINDOW, legacy_project_of, resolve_identity

# A home id encodes its owning context in the prefix before the first dash:
# ``3002-s035`` belongs to project ``3002``; ``rooter-001`` has no project.
# This is only a fallback when the optional PAOS identity resolver is absent.
ROOTER_PREFIX = "rooter"

# Reminder states reported to the caller.
STATE_REMINDED = "reminded"
STATE_MANUAL_REQUIRED = "manual_required"
STATE_NOT_CONFIGURED = "not_configured"
STATE_FAILED = "failed"
# A command that did not return in time is unconfirmed, not a proven failure.
STATE_UNCONFIRMED = "unconfirmed"

DEFAULT_TIMEOUT_SECONDS = 20


class PaosCliReminders:
    """Send one reminder per recipient through the installed PAOS CLI."""

    def __init__(self, cli_path: str | None, message_locator=None, identity_resolver=None) -> None:
        self.cli_path = (cli_path or "").strip()
        # message_locator(room_id, message_id) -> absolute GET URL of the message.
        self._message_locator = message_locator
        # Optional read-only identity port.  None keeps the old prefix rule and
        # the independent CAT's original behaviour.
        self._identity_resolver = identity_resolver

    # -- configuration -------------------------------------------------------

    @property
    def configured(self) -> bool:
        """A configured path is passed as one executable, including spaces."""
        return bool(self.cli_path)

    # -- public API ----------------------------------------------------------

    def notify(self, room_id: str, message: dict, recipients: list[str]) -> list[dict]:
        """Return one outcome per recipient. Never raises."""
        if not self.configured:
            return [
                {"home_id": home_id, "state": STATE_NOT_CONFIGURED, "message": "PAOS CLI is not configured"}
                for home_id in recipients
            ]

        locator = self._locator(room_id, message["id"])
        source_id = f"{room_id}:{message['id']}"

        outcomes: list[dict] = []
        seen: set[str] = set()
        for home_id in recipients:
            try:
                identity = resolve_identity(self._identity_resolver, home_id)
            except IdentityResolutionError as error:
                outcomes.append({
                    "home_id": home_id,
                    "state": STATE_FAILED,
                    "code": error.code,
                    "message": "identity resolver failed; message remains saved",
                    "locator": locator,
                })
                continue
            target_home = identity["home_id"]
            if target_home in seen:
                continue
            seen.add(target_home)
            outcomes.append(self._notify_one(identity, locator, source_id, message["seq"]))
        return outcomes

    # -- internals -----------------------------------------------------------

    def _notify_one(self, identity: dict, locator: str, source_id: str, seq: int) -> dict:
        target_home = identity["home_id"]
        project_id = identity.get("project_id")
        if project_id is None and "project_id" not in identity:
            project_id = legacy_project_of(target_home)
        home_kind = identity.get("home_kind", "")
        is_rooter = home_kind == "rooter"

        if project_id is None and not is_rooter:
            # An S number whose Project is unknown must not be made a Rooter.
            return {
                "home_id": target_home,
                "state": STATE_MANUAL_REQUIRED,
                "code": "identity_project_unavailable",
                "message": "canonical identity has no Project and is not Rooter; no reminder route",
                "locator": locator,
                "home_kind": home_kind,
            }

        # Rooter has an installation Home, not a synthetic Project.
        recipient = (identity.get("legacy_home_id") or "rooter-001") if is_rooter else target_home
        # Only the address crosses this boundary. PAOE can wait for idle
        # without creating a second inbox copy of the conversation.
        request = [self.cli_path, "--json", "agent", "pointer", "--to", recipient,
                   "--source-id", source_id, "--seq", str(seq)]
        return _outcome(target_home, self._run(request), locator=locator)

    def _run(self, argv: list[str]) -> dict:
        """Run one CLI command and return a structured outcome.

        Never returns a silent failure: the caller always learns whether the
        command ran, what it said, and what exit code it produced.
        """
        try:
            completed = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=DEFAULT_TIMEOUT_SECONDS,
                check=False,
                creationflags=NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            return {"state": "timeout", "message": f"command did not return within {DEFAULT_TIMEOUT_SECONDS}s"}
        except (OSError, subprocess.SubprocessError) as error:
            return {"state": "launch_failed", "message": f"command could not run: {error}"}

        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        parsed_stdout = _parse_json(stdout)

        if completed.returncode != 0:
            # With --json the CLI prints one failure JSON on stderr and exits
            # non-zero. Keep its code, its message and the exit status.
            failure = _parse_json(stderr) or _parse_json(stdout) or {}
            message = _error_message(failure) or (stderr or stdout or "command failed")[:500]
            return {
                "state": "nonzero_exit",
                "returncode": completed.returncode,
                "code": _error_code(failure),
                "message": message,
            }

        if parsed_stdout is None:
            return {
                "state": "unparsed",
                "returncode": completed.returncode,
                "message": (stdout or stderr or "command returned no JSON")[:500],
            }

        if parsed_stdout.get("ok") is False:
            return {
                "state": "rejected",
                "returncode": completed.returncode,
                "code": _error_code(parsed_stdout),
                "message": _error_message(parsed_stdout) or "command rejected the request",
            }

        return {"state": "ok", "returncode": completed.returncode, "payload": parsed_stdout}

    def _locator(self, room_id: str, message_id: str) -> str:
        if self._message_locator is not None:
            return self._message_locator(room_id, message_id)
        return f"/api/rooms/{room_id}/messages/{message_id}"


def _outcome(home_id: str, result: dict, *, default_message: str = "", locator: str = "") -> dict:
    """Map one CLI result to the reported reminder state."""
    state = result.get("state", "")
    outcome: dict = {"home_id": home_id}
    if locator:
        outcome["locator"] = locator

    if state == "ok":
        payload = result.get("payload") or {}
        # The native machine state the CLI reported for this injection
        # (``accepted``, ``native_rejected``, ``not_configured``, ...). It is a
        # structured field, not a free-form sentence.
        native_state = payload.get("state", "")
        outcome["injection_state"] = native_state
        if native_state == "not_submitted" and payload.get("reason") == "source_read":
            return {**outcome, "state": "already_read", "message": "read in CAT"}
        if native_state == "deferred":
            return {**outcome, "state": "deferred", "message": "waiting for sleep"}
        if native_state == "uncertain":
            return {**outcome, "state": STATE_UNCONFIRMED, "message": "submission unknown"}
        if bool(payload.get("accepted")):
            outcome["state"] = STATE_REMINDED
            outcome["message"] = "reminder accepted for injection"
        else:
            # The CLI accepted the command (``ok=true``) but the native target
            # did not accept the injection: busy, offline or an explicit native
            # rejection. This is a reminder outcome, separate from the fact that
            # the message is saved. Carry the CLI's own machine fields through —
            # its native ``state``, ``error_type`` and, where present, a machine
            # ``error_code`` — rather than inferring a reason from the free-text
            # sentence. A missing field stays missing; it is not guessed.
            outcome["state"] = STATE_FAILED
            outcome["error_type"] = payload.get("error_type", "")
            if payload.get("error_code"):
                outcome["code"] = payload["error_code"]
            if result.get("returncode") is not None:
                outcome["returncode"] = result["returncode"]
            outcome["message"] = _error_message(payload) or payload.get("error") or "reminder was not accepted"
        return outcome

    if state == "timeout":
        outcome["state"] = STATE_UNCONFIRMED
        outcome["message"] = result.get("message", "command did not return in time")
        return outcome

    outcome["state"] = STATE_FAILED
    if result.get("code"):
        outcome["code"] = result["code"]
    if result.get("returncode") is not None:
        outcome["returncode"] = result["returncode"]
    outcome["message"] = result.get("message") or default_message or "reminder failed"
    return outcome


def _error_code(payload: dict) -> str:
    """Read the machine code of a CLI failure.

    With ``--json`` the CLI prints a flat error document whose machine field is
    ``error_code`` and whose human field is ``error``. Prefer ``error_code``;
    never return the human message as a code. A nested ``error`` object (some
    subcommands) still yields its own ``code``.
    """
    error = payload.get("error")
    if isinstance(error, dict):
        return error.get("code", "")
    flat = payload.get("error_code")
    if isinstance(flat, str) and flat:
        return flat
    return ""


def _error_message(payload: dict) -> str:
    error = payload.get("error")
    if isinstance(error, dict):
        return error.get("message", "") or ""
    if isinstance(error, str):
        return error
    message = payload.get("message")
    return message if isinstance(message, str) else ""


def _parse_json(text: str):
    """Parse one JSON document. No heuristic recovery from mixed prose."""
    candidate = (text or "").strip()
    if not candidate:
        return None
    try:
        value = json.loads(candidate)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _project_of(home_id: str) -> str | None:
    """Legacy fallback: only a numeric project prefix encodes a Project."""
    return legacy_project_of(home_id)
