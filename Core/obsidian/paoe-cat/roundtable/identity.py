"""Optional PAOS identity adapter for the independent roundtable sidecar.

The sidecar must not carry a second employee registry.  When it is pointed at
an installed PAOS CLI, it may ask that CLI to resolve a legacy home id or a
canonical ``Sxxx`` id to the one current employee.  An absent CLI keeps the raw
home behaviour; once configured, a timeout, malformed answer, non-zero exit or
invalid identity is a failure that blocks that identity write.  It never
silently falls back to the raw string.

Expected CLI shape (the minimum read-only contract CAT needs)::

    paos --json agent resolve <home-id>

    {"ok": true,
     "home_id": "3002-s036",       # physical/current Home
     "staff_number": "S052",       # canonical employee id used by CAT
     "project_id": "3002",
     "home_kind": "project_agent",
     "legacy_home_id": "3002-s036"} # exact old-seat alias

Rooter: ``home_id=rooter-001``, ``staff_number=S035``, ``project_id=null``,
``home_kind=rooter``.  ``human`` is a CAT built-in participant and is never
sent here.  CAT reads only these fields; it does not copy AGENT-NUMBERS and
does not invent a Project from an S number.
"""
from __future__ import annotations

import json
import subprocess
from typing import Protocol

from roundtable import model
from roundtable.errors import IdentityNotRegistered, IdentityResolutionError, ValidationError

# Plugin service runs without a console on Windows; keep child CLI calls hidden.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ROOTER_HOME = "rooter-001"
ROOTER_PREFIX = "rooter"

DEFAULT_TIMEOUT_SECONDS = 5


class IdentityResolver(Protocol):
    """Resolve one home id to the current employee, or return None."""

    def resolve(self, home_id: str) -> dict | None: ...


class PaosCliIdentityResolver:
    """Call the installed PAOS CLI's read-only agent resolver.

    With no configured CLI it returns ``None`` so the independent CAT keeps its
    raw-home behaviour.  Once configured, resolution failures raise
    ``IdentityResolutionError``; an explicit not-registered code raises
    ``IdentityNotRegistered``.  A failure is not converted into a raw id.
    """

    def __init__(self, cli_path: str | None, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.cli_path = (cli_path or "").strip()
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.cli_path)

    def read_human_action(self, receipt_id):
        """Read an existing Core action. CAT cannot issue a Human or owner decision."""
        try:
            result = subprocess.run([self.cli_path, "--json", "team-plan", "receipt", receipt_id, "--verify"],
                                    capture_output=True, text=True, encoding="utf-8",
                                    timeout=self.timeout, check=False,
                                    creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError) as error:
            raise IdentityResolutionError("team action reader is unavailable") from error
        if result.returncode:
            try:
                detail = json.loads(result.stderr or result.stdout)
            except ValueError as error:
                raise IdentityResolutionError("team action reader returned an unreadable error") from error
            reason = detail.get("error") if isinstance(detail, dict) else None
            raise ValidationError(reason or "registered action receipt was not available", code="human_action_missing")
        try:
            return json.loads(result.stdout)["receipt"]
        except (ValueError, TypeError, KeyError) as error:
            raise IdentityResolutionError("team action reader returned invalid evidence") from error

    def resolve(self, home_id: str) -> dict | None:
        if not self.configured:
            return None
        try:
            completed = subprocess.run(
                [self.cli_path, "--json", "agent", "resolve", home_id],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                check=False,
                creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise IdentityResolutionError(f"identity resolver could not run: {error.__class__.__name__}") from error
        # PAOS writes JSON errors to stderr and success to stdout.
        output = (completed.stderr or completed.stdout) if completed.returncode else completed.stdout
        try:
            payload = json.loads(output)
        except ValueError as error:
            raise IdentityResolutionError("identity resolver returned invalid JSON") from error
        if not isinstance(payload, dict):
            raise IdentityResolutionError("identity resolver returned a non-object JSON value")
        error_obj = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        code = error_obj.get("code") or payload.get("error_code") or ""
        if code == "attention_recipient_home_not_registered":
            raise IdentityNotRegistered(
                "identity resolver reports this home is not registered",
                code=code,
            )
        if completed.returncode != 0 or payload.get("ok") is False:
            suffix = f" ({code})" if isinstance(code, str) and code else ""
            raise IdentityResolutionError(f"identity resolver failed{suffix}")
        # Exact top-level shape only; do not guess a data/result envelope.
        return _clean_identity(payload)


def resolve_identity(resolver: IdentityResolver | None, home_id: str) -> dict:
    """Return one identity dict; never raise for an unavailable resolver.

    The returned dict always has ``home_id``.  ``project_id`` and
    ``home_kind`` are present only when the resolver supplied them; callers
    must not infer a project from an S number.
    """
    raw = home_id if isinstance(home_id, str) else ""
    if resolver is not None:
        answer = resolver.resolve(raw)
        if answer is None:
            raise IdentityResolutionError("configured identity resolver returned no answer")
        cleaned = _clean_identity(answer) if isinstance(answer, dict) else None
        if cleaned is None:
            raise IdentityResolutionError("configured identity resolver returned an invalid identity")
        return cleaned
    result = {"home_id": raw}
    legacy_project = legacy_project_of(raw)
    if legacy_project is not None:
        result["project_id"] = legacy_project
    if raw == ROOTER_HOME or raw.startswith(ROOTER_PREFIX + "-"):
        result["home_kind"] = "rooter"
    return result


def legacy_project_of(home_id: str) -> str | None:
    """Old project-home convention, kept only as a fallback.

    Project ids are numeric (``2001``, ``3002``); an ``Sxxx`` canonical id has
    no project encoded in it and must never be parsed into one.
    """
    if not home_id or home_id == ROOTER_HOME or home_id.startswith(ROOTER_PREFIX + "-"):
        return None
    prefix = home_id.split("-", 1)[0]
    return prefix if prefix.isdigit() else None


def _clean_identity(value: dict | None) -> dict | None:
    if not isinstance(value, dict):
        return None
    try:
        physical = model.validate_home_id(value.get("home_id"))
        staff = model.validate_home_id(value.get("staff_number") or physical)
    except ValidationError:
        return None
    # CAT uses the employee's canonical staff number as its seat identity.
    # ``home_id`` from the final resolver is the physical/current home and is
    # retained only for traceability; the exact legacy alias is separate.
    result = {
        "home_id": staff,
        "staff_number": staff,
        "physical_home_id": physical,
    }
    project_id = value.get("project_id")
    if isinstance(project_id, str) and project_id.strip():
        result["project_id"] = project_id.strip()
    elif project_id is None:
        result["project_id"] = None
    home_kind = value.get("home_kind")
    if isinstance(home_kind, str) and home_kind.strip():
        result["home_kind"] = home_kind.strip()
    legacy = value.get("legacy_home_id")
    if isinstance(legacy, str) and legacy.strip():
        result["legacy_home_id"] = legacy.strip()
    return result
