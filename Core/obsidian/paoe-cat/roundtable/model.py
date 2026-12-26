"""Roundtable value contracts: identifiers, records and JSON projections.

The sidecar keeps one JSON document per room on disk. This module defines what
those documents hold and how they project to the public HTTP shape, so the
store, service and server all agree on one vocabulary.
"""
from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone

# Identifiers travel in URLs, JSON keys and on-disk file names. Keep them to a
# cross-platform safe set: letters, digits, underscore and hyphen. This avoids
# Windows alternate-data-stream colons and every other platform-invalid
# character, so one identifier is valid everywhere.
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

# A member home is a real PAOS home id (project agent or rooter). Home ids use
# a dash to separate the project number from the seat number.
HOME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

ROOTER_HOME = "rooter-001"

ROOM_STATUS_OPEN = "open"
ROOM_STATUS_PENDING_CLOSE = "pending_close"
ROOM_STATUS_CLOSED = "closed"
ROOM_STATUSES = (ROOM_STATUS_OPEN, ROOM_STATUS_PENDING_CLOSE, ROOM_STATUS_CLOSED)

PRESENCE_ONLINE = "online"
PRESENCE_OFFLINE = "offline"
PRESENCE_UNKNOWN = "unknown"
PRESENCE_STATES = (PRESENCE_ONLINE, PRESENCE_OFFLINE, PRESENCE_UNKNOWN)
PRESENCE_DEFAULT = PRESENCE_UNKNOWN

CLOSE_POLICY_HUMAN = "human_confirm"
CLOSE_POLICY_OWNER = "owner"
CLOSE_POLICIES = (CLOSE_POLICY_HUMAN, CLOSE_POLICY_OWNER)
CLOSE_DEFAULT = CLOSE_POLICY_OWNER

TASK_CONTEXT_FIELDS = frozenset({
    "goal", "source_ref", "human_request_ref", "project_id", "index_path",
})
TASK_CONTEXT_TEXT_FIELDS = ("goal", "source_ref", "human_request_ref", "index_path")
MAX_CONTEXT_CHARS = 1000

# Seat participation. A seat is one home's standing in one room. The state is
# about the seat, not about the person and not about the game being played in
# the room:
#
# * ``participant`` — the default. The seat is reminded on new messages and may
#   post.
# * ``observer`` — a paused seat. It keeps reading history but is never reminded
#   and may not post.
# * ``left`` — the seat has departed. Its past messages and identity stay; it is
#   never reminded and may not post.
#
# A room document written before this field existed has no ``state`` on its
# members; those seats are read as ``participant``, so old rooms keep their
# original behaviour.
SEAT_PARTICIPANT = "participant"
SEAT_OBSERVER = "observer"
SEAT_LEFT = "left"
SEAT_STATES = (SEAT_PARTICIPANT, SEAT_OBSERVER, SEAT_LEFT)

# Message bodies are free text. Bound them so one post cannot exhaust disk.
MAX_BODY_CHARS = 20000
MAX_TITLE_CHARS = 200


def now_iso() -> str:
    """Return the current UTC time as a second-resolution ISO-8601 string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def validate_room_id(value: object) -> str:
    return _validate_id(value, field="room id")


def validate_message_id(value: object) -> str:
    return _validate_id(value, field="message id")


def validate_sender_id(value: object) -> str:
    """A sender is a home id that must already hold a seat."""
    if not isinstance(value, str) or not HOME_PATTERN.match(value):
        raise _invalid("sender_id must be a safe ASCII home identifier")
    return value


def validate_home_id(value: object) -> str:
    if not isinstance(value, str) or not HOME_PATTERN.match(value):
        raise _invalid("home_id must be a safe ASCII home identifier")
    return value


def validate_seat_state(value: object) -> str:
    """Accept one of the known seat states, and nothing else.

    A caller that sends an unknown state is told so rather than being silently
    given a default, because a mistyped state would otherwise look applied.
    """
    if value not in SEAT_STATES:
        allowed = ", ".join(SEAT_STATES)
        raise _invalid(f"seat state must be one of: {allowed}")
    return value


# Distinguishes "the field was never written" from "the field holds a value
# that is not a known state". Only the former is an old room.
_SEAT_STATE_UNSET = object()


def seat_state(member: dict) -> str:
    """Return a member's seat state, defaulting only an *absent* field.

    Rooms written before seat states existed carry no ``state`` key at all.
    Those seats keep their original behaviour, so an absent field reads as
    ``participant``.

    A field that is present but is not a known state is a damaged room, not an
    unstated default. It is reported through the same validator that guards
    writes instead of being read back as ``participant``: guessing would
    silently re-enable reminders on a seat that may have been deliberately
    paused, which is the very outcome the state exists to prevent.
    """
    value = member.get("state", _SEAT_STATE_UNSET)
    if value is _SEAT_STATE_UNSET:
        return SEAT_PARTICIPANT
    return validate_seat_state(value)


def is_participant(member: dict) -> bool:
    """Whether this seat both receives reminders and may post."""
    return seat_state(member) == SEAT_PARTICIPANT


def validate_presence(value: object) -> str:
    if value not in PRESENCE_STATES:
        raise _invalid("presence must be online, offline or unknown")
    return str(value)


def member_presence(member: dict) -> str:
    value = member.get("presence", PRESENCE_DEFAULT)
    return validate_presence(value)


def member_read_seq(member: dict) -> int:
    value = member.get("last_read_seq", 0)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise _invalid("last_read_seq must be a non-negative integer")
    return value


def validate_close_policy(value: object) -> str:
    if value not in CLOSE_POLICIES:
        raise _invalid("close_policy must be human_confirm or owner")
    return str(value)


def patch_task_context(existing: dict, value: object) -> dict:
    """Patch only supplied task-context fields; validate before returning."""
    if value is None:
        return dict(existing or {})
    if not isinstance(value, dict):
        raise _invalid("task_context must be an object")
    unknown = set(value) - TASK_CONTEXT_FIELDS
    if unknown:
        raise _invalid("task_context contains unsupported fields")
    result = {**dict(existing or {})}
    for key in TASK_CONTEXT_TEXT_FIELDS:
        if key not in value:
            continue
        raw = value.get(key, "")
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            raise _invalid(f"task_context.{key} must be a string")
        text = raw.strip()
        if len(text) > MAX_CONTEXT_CHARS:
            raise _invalid(f"task_context.{key} is too long")
        result[key] = text
    if "project_id" in value:
        project_id = value.get("project_id", "")
        if project_id is None:
            project_id = ""
        if not isinstance(project_id, str):
            raise _invalid("task_context.project_id must be a string")
        result["project_id"] = project_id.strip()
    return result


def clean_task_context(value: object) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise _invalid("task_context must be an object")
    unknown = set(value) - TASK_CONTEXT_FIELDS
    if unknown:
        raise _invalid("task_context contains unsupported fields")
    result: dict[str, str] = {}
    for key in TASK_CONTEXT_TEXT_FIELDS:
        raw = value.get(key, "")
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            raise _invalid(f"task_context.{key} must be a string")
        text = raw.strip()
        if len(text) > MAX_CONTEXT_CHARS:
            raise _invalid(f"task_context.{key} is too long")
        result[key] = text
    project_id = value.get("project_id", "")
    if project_id is None:
        project_id = ""
    if not isinstance(project_id, str):
        raise _invalid("task_context.project_id must be a string")
    result["project_id"] = project_id.strip()
    return result


def _validate_id(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.match(value):
        raise _invalid(f"{field} must be 1-128 safe ASCII characters")
    return value


def _invalid(message: str):
    # Imported lazily so this module stays importable from the store without a
    # cycle through errors.
    from roundtable.errors import ValidationError

    return ValidationError(message)


def clean_title(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise _invalid("title must be a string")
    title = value.strip()
    if len(title) > MAX_TITLE_CHARS:
        raise _invalid(f"title must be at most {MAX_TITLE_CHARS} characters")
    return title


def clean_body(value: object) -> str:
    if not isinstance(value, str):
        raise _invalid("body must be a string")
    if not value.strip():
        raise _invalid("body must not be empty")
    if len(value) > MAX_BODY_CHARS:
        raise _invalid(f"body must be at most {MAX_BODY_CHARS} characters")
    return value


def member_view(member: dict) -> dict:
    return {
        "home_id": member["home_id"],
        "label": member.get("label", ""),
        "joined_at": member.get("joined_at", ""),
        # Always present, so a roster reader can see the participation state
        # even for a seat written before the field existed.
        "state": seat_state(member),
        "presence": member_presence(member),
        "last_read_seq": member_read_seq(member),
        "presence_updated_at": member.get("presence_updated_at", ""),
    }


def message_view(message: dict) -> dict:
    result = {
        "id": message["id"],
        "seq": message["seq"],
        "sender_id": message["sender_id"],
        "body": message["body"],
        "reply_to": message.get("reply_to", ""),
        "created_at": message.get("created_at", ""),
    }
    if "target_ids" in message:
        result["target_ids"] = list(message["target_ids"])
        if len(message["target_ids"]) == 1:
            result["target_id"] = message["target_ids"][0]
        result["invite"] = bool(message.get("invite", False))
    elif "target_id" in message:
        result.update(target_id=message["target_id"], invite=message["invite"])
    if "recipients" in message:
        result["recipients"] = list(message["recipients"])
    return result


def room_view(room: dict) -> dict:
    last_seq = max((m.get("seq", 0) for m in room.get("messages", [])), default=0)
    return {
        "id": room["id"],
        "title": room.get("title", ""),
        "status": room.get("status", ROOM_STATUS_OPEN),
        "created_at": room.get("created_at", ""),
        "closed_at": room.get("closed_at", ""),
        "created_by": room.get("created_by", ""),
        "owner_id": room.get("owner_id", ""),
        "close_policy": room.get("close_policy", CLOSE_DEFAULT),
        "task_context": dict(room.get("task_context") or {}),
        "has_team_plan": "team_plan" in room,
        "last_seq": last_seq,
        "members": [member_view(m) for m in room.get("members", [])],
        "messages": [message_view(m) for m in room.get("messages", [])],
    }


def room_summary(room: dict) -> dict:
    """List projection: enough to choose a room, without the message bodies."""
    last_seq = max((m.get("seq", 0) for m in room.get("messages", [])), default=0)
    return {
        "id": room["id"],
        "title": room.get("title", ""),
        "status": room.get("status", ROOM_STATUS_OPEN),
        "member_count": len(room.get("members", [])),
        "message_count": len(room.get("messages", [])),
        "created_at": room.get("created_at", ""),
        "created_by": room.get("created_by", ""),
        "owner_id": room.get("owner_id", ""),
        "close_policy": room.get("close_policy", CLOSE_DEFAULT),
        "task_context": dict(room.get("task_context") or {}),
        "last_seq": last_seq,
    }


class RoomSignal:
    """A live change signal sharing the room's existing write lock."""

    def __init__(self):
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.version = 0

    def changed(self):
        self.version += 1
        self.condition.notify_all()


class RoomLockPool:
    """One re-entrant lock per room.

    Rooms are independent files, so a global lock would serialize unrelated
    writes. The pool hands out a stable lock per room id and never reclaims it;
    the room count on one machine is small and bounded.
    """

    def __init__(self) -> None:
        self._signals: dict[str, RoomSignal] = {}
        self._guard = threading.Lock()

    def get(self, room_id: str) -> threading.RLock:
        return self.signal(room_id).lock

    def signal(self, room_id: str) -> RoomSignal:
        with self._guard:
            signal = self._signals.get(room_id)
            if signal is None:
                signal = RoomSignal()
                self._signals[room_id] = signal
            return signal


def utc_plus(seconds: int) -> str:
    """Return a future UTC timestamp; used only by tests and tooling."""
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")
