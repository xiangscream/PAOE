"""Roundtable business rules.

The service owns every rule the HTTP contract promises:

* a room exists without a Project or Work;
* a member is a real home id and holds one seat per room;
* a seat has a participation state: a participant can be reminded and may post, an
  observer is paused (readable, not reminded, may not post), and a departed
  seat keeps its history without being reminded or posting;
* an Agent's public message is quiet by default; a Human's message reminds all
  task participants unless targets are selected; reminders and invitations are
  sent only after the message is persisted;
* a message id is idempotent inside its room; the same id with different
  content is rejected, and the same id with the same content is answered from
  the stored message whatever the sender's seat state has since become;
* a closed room is readable but not writable.

Persistence happens through :class:`roundtable.store.RoomStore`. Reminders are
delegated to a separate reminder port so this module stays testable without a
PAOS installation.

Persistence and reminder are two separate outcomes. ``post_message`` returns as
soon as the message is durable and reports the reminder work as *requested but
not yet settled*; it never waits for native injection. A reminder is delivered
to each recipient at most once per message, on a small worker, and a reminder
outcome is never presented as business consumption.
"""
from __future__ import annotations

import logging
import threading
import uuid

from roundtable import model
from roundtable.errors import ConflictError, IdentityNotRegistered, NotFoundError, ValidationError
from roundtable.identity import legacy_project_of, resolve_identity
from roundtable.store import RoomStore
from roundtable.team import TeamRooms

STATUS_OPEN = model.ROOM_STATUS_OPEN
STATUS_PENDING_CLOSE = model.ROOM_STATUS_PENDING_CLOSE
STATUS_CLOSED = model.ROOM_STATUS_CLOSED

# Reminder delivery is reported separately from persistence.
DISPATCH_QUEUED = "queued"
DISPATCH_COALESCED = "coalesced"
DISPATCH_NONE = "none"
# No reminder work happened because the caller turned it off, as opposed to
# being queued. "not_configured" is a third, separate reason.
DISPATCH_SKIPPED = "skipped"
DISPATCH_NOT_CONFIGURED = "not_configured"

logger = logging.getLogger("roundtable.service")


class RoundtableService:
    """Apply room rules on top of the room store."""

    def __init__(self, store: RoomStore, reminders=None, identity_resolver=None,
                 human_action_reader=None) -> None:
        self.store = store
        self.locks = model.RoomLockPool()
        # In-flight reminder coalescing: one live thread per room+home.
        self._dispatch_guard = threading.Lock()
        self._inflight: dict[tuple[str, str], dict] = {}
        # Optional reminder port; None means reminders are not configured.
        self.reminders = reminders
        # Optional PAOS identity adapter.  None keeps the independent CAT's
        # original raw-home behaviour; it is not a second employee registry.
        self.identity_resolver = identity_resolver
        self.teams = TeamRooms(self, human_action_reader)

    # -- rooms ---------------------------------------------------------------

    def create_room(self, payload: dict | None) -> dict:
        payload = payload or {}
        if "team_plan" in payload or "plan_receipt" in payload:
            raise ValidationError("use the confirmed plan to open its room", code="plan_approval_required")
        title = model.clean_title(payload.get("title"))
        room_id = payload.get("id")
        if room_id is None:
            room_id = f"room-{uuid.uuid4().hex[:12]}"
        else:
            room_id = model.validate_room_id(room_id)
        created_by = payload.get("created_by", "")
        owner_id = payload.get("owner_id", "")
        if created_by:
            created_by = self._identity_for_write(model.validate_home_id(created_by))["home_id"]
        if owner_id:
            owner_id = self._identity_for_write(model.validate_home_id(owner_id))["home_id"]
        close_policy = payload.get("close_policy", model.CLOSE_DEFAULT)
        if close_policy == model.CLOSE_POLICY_HUMAN and not owner_id:
            raise ValidationError(
                "human_confirm task rooms require an explicit owner_id",
                code="owner_required")
        task_context = model.clean_task_context(payload.get("task_context"))
        self.store.ensure_root()
        with self.locks.get(room_id):
            if self.store.has_room(room_id):
                raise ConflictError(f"room already exists: {room_id}", code="room_exists")
            document = self.store.new_room_document(
                room_id, title, created_by=created_by, owner_id=owner_id,
                close_policy=close_policy, task_context=task_context)
            self.store.write_room(document)
            self.locks.signal(room_id).changed()
            return model.room_view(document)

    def list_rooms(self, home_id: str | None = None) -> list[dict]:
        rooms = self.store.list_rooms()
        if home_id is None:
            return [model.room_summary(room) for room in rooms]
        requested = model.validate_home_id(home_id)
        identity = self._identity_for_write(requested)
        canonical = identity["home_id"]
        legacy = identity.get("legacy_home_id")
        summaries: list[dict] = []
        for room in rooms:
            member = self._one_member(room, canonical, legacy)
            if member is None or model.seat_state(member) == model.SEAT_LEFT:
                continue
            last_seq = max((m.get("seq", 0) for m in room.get("messages", [])), default=0)
            summary = model.room_summary(room)
            summary.update({
                "presence": model.member_presence(member),
                "last_read_seq": model.member_read_seq(member),
                "unread_count": max(last_seq - model.member_read_seq(member), 0),
                "member_state": model.seat_state(member),
            })
            summaries.append(summary)
        return summaries

    def get_room(self, room_id: str) -> dict:
        room_id = model.validate_room_id(room_id)
        with self.locks.get(room_id):
            return model.room_view(self.store.read_room(room_id))

    def close_room(self, room_id: str, actor_id: str | None = None,
                   action: str | None = None, receipt_id: str | None = None) -> dict:
        room_id = model.validate_room_id(room_id)
        decision = self.teams.proof(receipt_id, "close-room") if receipt_id is not None else None
        if decision is not None and (actor_id is not None or action is not None):
            raise ValidationError("use the recorded decision without a second actor/action")
        if actor_id is not None:
            actor_id = self._identity_for_write(model.validate_home_id(actor_id))["home_id"]
        action = (action or ("confirm" if actor_id is None else "request")).strip()
        if action not in {"request", "confirm", "continue"}:
            raise ValidationError("close action must be request, confirm or continue")
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            policy = room.get("close_policy", model.CLOSE_DEFAULT)
            if "team_plan" in room:
                raise ConflictError("use the goal's acceptance action for this room", code="goal_acceptance_required")
            if decision is not None:
                if room.get("human_close_receipt") == receipt_id:
                    return model.room_view(room)
                subject = {"room": room_id, "owner": room.get("owner_id", ""),
                           "close_policy": room.get("close_policy", "human_confirm"),
                           "context": room.get("task_context") or {},
                           "last_human_seq": max((m["seq"] for m in room["messages"] if m["sender_id"] == "human"), default=0)}
                if subject != decision:
                    raise ConflictError("room or Human input changed since the decision", code="human_decision_mismatch")
                if room["status"] == STATUS_CLOSED:
                    raise ConflictError("room already closed by another action", code="room_closed")
                room["status"] = STATUS_CLOSED
                room["closed_at"] = model.now_iso()
                room["human_close_receipt"] = receipt_id
                self.store.write_room(room)
                self.locks.signal(room_id).changed()
                return model.room_view(room)
            owner_id = room.get("owner_id", "")
            if (actor_id is None and action == "confirm"
                    and policy == model.CLOSE_POLICY_HUMAN):
                raise ValidationError(
                    "task room close requires actor_id and action",
                    code="close_action_required")
            # No actor/action is the legacy close path used by old callers.
            if actor_id is None and action == "confirm":
                if room["status"] != STATUS_CLOSED:
                    room["status"] = STATUS_CLOSED
                    room["closed_at"] = model.now_iso()
            elif action == "continue":
                if actor_id not in {owner_id, "human"}:
                    raise ConflictError(
                        "only the owner or Human can continue this room",
                        code="close_not_allowed")
                if room["status"] == STATUS_CLOSED:
                    raise ConflictError("closed room cannot be continued", code="room_closed")
                room["status"] = STATUS_OPEN
                room["closed_at"] = ""
            elif action == "confirm":
                if actor_id not in {None, "human"}:
                    raise ConflictError("only Human can confirm a task-room close", code="close_not_allowed")
                if room["status"] != STATUS_CLOSED:
                    room["status"] = STATUS_CLOSED
                    room["closed_at"] = model.now_iso()
            else:  # request
                if policy == model.CLOSE_POLICY_HUMAN:
                    if actor_id not in {owner_id, "human"}:
                        raise ConflictError("only the owner or Human can request close", code="close_not_allowed")
                    if room["status"] != STATUS_CLOSED:
                        room["status"] = STATUS_PENDING_CLOSE
                else:
                    if actor_id not in {None, owner_id, "human"}:
                        raise ConflictError("only the owner or Human can close this room", code="close_not_allowed")
                    if room["status"] != STATUS_CLOSED:
                        room["status"] = STATUS_CLOSED
                        room["closed_at"] = model.now_iso()
            self.store.write_room(room)
            self.locks.signal(room_id).changed()
            return model.room_view(room)

    def update_context(self, room_id: str, payload: dict | None) -> dict:
        payload = payload or {}
        actor_id = self._identity_for_write(model.validate_home_id(payload.get("actor_id", "human")))["home_id"]
        room_id = model.validate_room_id(room_id)
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            if "team_plan" in room:
                raise ConflictError("the accepted plan owns this context", code="approved_plan_context")
            if actor_id not in {room.get("owner_id", ""), "human"}:
                raise ConflictError("only the owner or Human can update room context", code="context_not_allowed")
            next_owner = str(room.get("owner_id") or "")
            if "owner_id" in payload:
                candidate = model.validate_home_id(payload.get("owner_id"))
                identity = self._identity_for_write(candidate)
                next_owner = identity["home_id"]
            context = dict(room.get("task_context") or {})
            if "task_context" in payload:
                context = model.patch_task_context(
                    context, payload.get("task_context"))
            if next_owner != room.get("owner_id", "") or context != (room.get("task_context") or {}):
                room["owner_id"] = next_owner
                room["task_context"] = context
                self.store.write_room(room)
                self.locks.signal(room_id).changed()
            return model.room_view(room)

    # -- members -------------------------------------------------------------

    def add_member(self, room_id: str, payload: dict | None) -> dict:
        payload = payload or {}
        home_id = model.validate_home_id(payload.get("home_id"))
        label = payload.get("label")
        if label is not None and not isinstance(label, str):
            raise ValidationError("label must be a string")
        label = (label or "").strip()
        identity = self._identity_for_write(home_id)
        canonical = identity["home_id"]
        legacy = identity.get("legacy_home_id")
        room_id = model.validate_room_id(room_id)
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            if "team_plan" in room and canonical not in {"human", *room["team_plan"]["plan"]["members"]}:
                raise ConflictError("employee is outside this approved roster", code="role_not_in_plan")
            if room["status"] == STATUS_CLOSED:
                raise ConflictError("room is closed and cannot take new members", code="room_closed")
            existing = self._one_member(room, canonical, legacy)
            if existing is not None:
                # One seat per employee: joining with the canonical S id after
                # a legacy room was written must find the old seat, not append
                # a second one.  The seat's state, label and joined_at stay.
                changed = False
                if existing["home_id"] != canonical:
                    existing["home_id"] = canonical
                    changed = True
                if changed:
                    self.store.write_room(room)
                    self.locks.signal(room_id).changed()
                return model.member_view(existing)
            member = self._new_member(canonical, label)
            room["members"].append(member)
            self.store.write_room(room)
            self.locks.signal(room_id).changed()
            return model.member_view(member)

    def list_members(self, room_id: str) -> list[dict]:
        room_id = model.validate_room_id(room_id)
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            return [model.member_view(m) for m in room["members"]]

    def set_member_state(self, room_id: str, home_id: str, state: object) -> dict:
        """Set one seat's participation state and return its view.

        ``participant`` keeps the original behaviour: reminded and may post.
        ``observer`` pauses reminders while keeping the seat readable.
        ``left`` records a departure without erasing the seat's history. The
        change is explicit: joining again with the same id does not do it.

        A seat that does not exist is not silently created here; joining is the
        only way to take a seat. Rooms are not closed to participation changes:
        closing freezes messages, not a seat's standing.
        """
        state = model.validate_seat_state(state)
        home_id = model.validate_home_id(home_id)
        identity = self._identity_for_write(home_id)
        canonical = identity["home_id"]
        legacy = identity.get("legacy_home_id")
        room_id = model.validate_room_id(room_id)
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            member = self._one_member(room, canonical, legacy)
            if member is not None:
                changed = False
                if member["home_id"] != canonical:
                    member["home_id"] = canonical
                    changed = True
                if model.seat_state(member) != state:
                    member["state"] = state
                    changed = True
                if changed:
                    self.store.write_room(room)
                    self.locks.signal(room_id).changed()
                return model.member_view(member)
        raise NotFoundError(f"home is not seated in this room: {canonical}", code="member_not_seated")

    def set_member_progress(self, room_id: str, home_id: str,
                            presence: object = None,
                            last_read_seq: object = None) -> dict:
        home_id = model.validate_home_id(home_id)
        identity = self._identity_for_write(home_id)
        canonical = identity["home_id"]
        legacy = identity.get("legacy_home_id")
        room_id = model.validate_room_id(room_id)
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            member = self._one_member(room, canonical, legacy)
            if member is None:
                if canonical != "human":
                    raise NotFoundError(
                        f"home is not seated in this room: {canonical}",
                        code="member_not_seated")
                # Human is a built-in reader. Its first explicit progress is
                # the one writer that creates its seat; GET never does.
                member = self._new_member("human", "Human")
                room["members"].append(member)
                changed = True
            else:
                changed = False
            if presence is not None:
                next_presence = model.validate_presence(presence)
                if model.member_presence(member) != next_presence:
                    member["presence"] = next_presence
                    member["presence_updated_at"] = model.now_iso()
                    changed = True
            if last_read_seq is not None:
                if (not isinstance(last_read_seq, int)
                        or isinstance(last_read_seq, bool)
                        or last_read_seq < 0):
                    raise ValidationError(
                        "last_read_seq must be a non-negative integer",
                        code="invalid_cursor")
                last_seq = max((m.get("seq", 0) for m in room.get("messages", [])), default=0)
                if last_read_seq > last_seq:
                    raise ValidationError(
                        "last_read_seq cannot exceed current last_seq",
                        code="invalid_cursor")
                current = model.member_read_seq(member)
                if last_read_seq < current:
                    raise ValidationError(
                        "last_read_seq cannot move backwards", code="invalid_cursor")
                if last_read_seq != current:
                    member["last_read_seq"] = last_read_seq
                    changed = True
            if changed:
                self.store.write_room(room)
                self.locks.signal(room_id).changed()
            view = model.member_view(member)
            # Only report the mentions this member just passed. No inbox
            # lookup, delivery attempt or extra room state belongs here.
            if last_read_seq is not None and last_read_seq > current:
                # A slow CLI may still be sending the previous mention.
                # Drop only the pending positions this reader just passed.
                # PAOE owns any call already handed to its delivery queue.
                with self._dispatch_guard:
                    for reader in {canonical, legacy}:
                        work = self._inflight.get((room_id, reader))
                        if work:
                            work["pending"] = [m for m in work["pending"]
                                               if m["seq"] > last_read_seq]
                view["read_mentions"] = [
                    m["id"] for m in room["messages"]
                    if current < m["seq"] <= last_read_seq
                    and (canonical in m.get("recipients", ()) or legacy in m.get("recipients", ()))
                ]
            return view

    # -- messages ------------------------------------------------------------

    def room_events(self, room_id: str, after: object = None, *, heartbeat: float = 15):
        """Read JSON snapshots after writes; sleeping subscribers never poll disk.

        The version is only a process-local condition signal. Room JSON remains
        the fact source. A change between yielding and waiting is not lost.
        """
        room_id = model.validate_room_id(room_id)
        cursor = self._parse_after(after)
        signal = self.locks.signal(room_id)
        version = -1
        while True:
            with signal.condition:
                changed = signal.condition.wait_for(lambda: signal.version != version, timeout=heartbeat)
                if changed:
                    room = self.store.read_room(room_id)
                    messages = [model.message_view(m) for m in room["messages"] if m["seq"] > cursor]
                    if messages:
                        cursor = messages[-1]["seq"]
                    event = {"id": room["id"], "title": room["title"], "status": room["status"],
                             "members": [model.member_view(m) for m in room["members"]],
                             "messages": messages, "cursor": cursor}
                    version = signal.version
                else:
                    event = None
            # Network writes happen outside the room lock.
            yield event

    def list_messages(self, room_id: str, after: object = None) -> list[dict]:
        room_id = model.validate_room_id(room_id)
        cursor = self._parse_after(after)
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            return [
                model.message_view(message)
                for message in room["messages"]
                if message["seq"] > cursor
            ]

    def get_message(self, room_id: str, message_id: str) -> dict:
        room_id = model.validate_room_id(room_id)
        message_id = model.validate_message_id(message_id)
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            for message in room["messages"]:
                if message["id"] == message_id:
                    return model.message_view(message)
        raise NotFoundError(f"message not found: {message_id}", code="message_not_found")

    def _recipient_plan(self, room: dict, *, sender_raw: str, sender_id: str,
                        targets: list[dict], invite: bool, notify: bool,
                        allow_missing_invite: bool = False) -> dict:
        """One recipient calculation used by preview and durable send."""
        if not notify:
            return {"recipient_mode": "none", "recipients": [], "excluded": []}
        excluded: list[dict] = []
        if targets:
            recipients: list[str] = []
            for target in targets:
                canonical = target["home_id"]
                member = self._one_member(
                    room, canonical, target.get("legacy_home_id"))
                if member is None:
                    if not invite:
                        raise ValidationError(
                            "target has no seat; use an invitation",
                            code="target_not_seated")
                    if allow_missing_invite:
                        recipients.append(canonical)
                    continue
                if model.is_participant(member):
                    recipients.append(member["home_id"])
                else:
                    raise ConflictError(
                        "target's seat has paused reminders",
                        code="target_not_participating")
            return {"recipient_mode": "selected" if recipients else "none",
                    "recipients": recipients, "excluded": excluded}
        recipients = []
        for member in room["members"]:
            if member["home_id"] in {sender_raw, sender_id, "human"}:
                continue
            if model.is_participant(member):
                recipients.append(member["home_id"])
            elif model.seat_state(member) == model.SEAT_OBSERVER:
                excluded.append({"home_id": member["home_id"],
                                 "reason": "observer_not_in_task_group"})
            else:
                excluded.append({"home_id": member["home_id"],
                                 "reason": "left_not_in_task_group"})
        return {"recipient_mode": "all" if recipients else "none",
                "recipients": recipients, "excluded": excluded}

    def preview_message(self, room_id: str, payload: dict | None) -> dict:
        """Resolve recipients without writing a seat, message or reminder."""
        payload = payload or {}
        sender_raw = model.validate_sender_id(payload.get("sender_id"))
        sender_identity = self._identity_for_write(sender_raw)
        sender_id = sender_identity["home_id"]
        if payload.get("target_id") is not None and payload.get("target_ids") is not None:
            raise ValidationError("use target_id or target_ids, not both")
        raw_targets = payload.get("target_ids")
        if raw_targets is None and payload.get("target_id") is not None:
            raw_targets = [payload["target_id"]]
        if raw_targets is None:
            raw_targets = []
        if not isinstance(raw_targets, list):
            raise ValidationError("target_ids must be a list")
        targets: list[dict] = []
        seen: set[str] = set()
        for raw_target in raw_targets:
            target = self._identity_for_write(model.validate_home_id(raw_target))
            if target["home_id"] in {sender_id, "human"}:
                raise ValidationError("targets must name another Agent", code="reminder_target_invalid")
            if target["home_id"] not in seen:
                seen.add(target["home_id"])
                targets.append(target)
        invite = payload.get("invite", False)
        if not isinstance(invite, bool) or (invite and not targets):
            raise ValidationError("invite must be a boolean and requires target_ids when true")
        notify = payload.get("notify")
        if notify is None:
            notify = bool(targets) or sender_id == "human"
        if not isinstance(notify, bool):
            raise ValidationError("notify must be true or false")
        if targets and not notify:
            raise ValidationError("selected targets require notify=true")
        room_id = model.validate_room_id(room_id)
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            sender_seat = self._one_member(
                room, sender_id, sender_identity.get("legacy_home_id"))
            if sender_id != "human" and sender_seat is None:
                raise ValidationError(
                    "sender must already hold a seat in this room",
                    code="sender_not_seated")
            plan = self._recipient_plan(
                room, sender_raw=sender_raw, sender_id=sender_id,
                targets=targets, invite=invite, notify=notify,
                allow_missing_invite=True)
            return {**plan, "invite": invite}

    def post_message(self, room_id: str, payload: dict | None) -> dict:
        """Persist one public message and return without waiting for reminders.

        Returns the message view plus ``replayed``, ``accepted`` and
        ``dispatch``. The message is written to disk and the room lock is
        released before this call returns. Reminder work runs afterwards on a
        small worker, so a slow native injection can neither delay this
        response nor block reads of this room.

        ``accepted`` states only that the message is durable. ``dispatch``
        states whether reminder work was queued, skipped by the caller, found
        no other seat, or found no reminder port; it never claims the message
        was consumed. A reminder failure never removes a saved message.
        """
        payload = payload or {}
        message_id = model.validate_message_id(payload.get("message_id"))
        sender_raw = model.validate_sender_id(payload.get("sender_id"))
        sender_identity = self._identity_for_write(sender_raw)
        sender_id = sender_identity["home_id"]
        sender_legacy = sender_identity.get("legacy_home_id")
        body = model.clean_body(payload.get("body"))
        reply_to = payload.get("reply_to") or ""
        if reply_to:
            reply_to = model.validate_message_id(reply_to)
        if payload.get("target_id") is not None and payload.get("target_ids") is not None:
            raise ValidationError("use target_id or target_ids, not both")
        raw_targets = payload.get("target_ids")
        if raw_targets is None and payload.get("target_id") is not None:
            raw_targets = [payload["target_id"]]
        if raw_targets is None:
            raw_targets = []
        if not isinstance(raw_targets, list):
            raise ValidationError("target_ids must be a list")
        targets: list[dict] = []
        seen_targets: set[str] = set()
        for raw_target in raw_targets:
            target = self._identity_for_write(model.validate_home_id(raw_target))
            if target["home_id"] in {sender_id, "human"}:
                raise ValidationError("targets must name another Agent", code="reminder_target_invalid")
            if target["home_id"] not in seen_targets:
                seen_targets.add(target["home_id"])
                targets.append(target)
        target_ids = [target["home_id"] for target in targets]
        invite = payload.get("invite", False)
        if not isinstance(invite, bool) or (invite and not target_ids):
            raise ValidationError("invite must be a boolean and requires target_ids when true")
        notify = payload.get("notify")
        if notify is None:
            notify = bool(target_ids) or sender_id == "human"
        if not isinstance(notify, bool):
            raise ValidationError("notify must be true or false")
        if targets and not notify:
            raise ValidationError("selected targets require notify=true")

        room_id = model.validate_room_id(room_id)

        # Locked: validate against stored state and persist. No reminder runs
        # here.
        with self.locks.get(room_id):
            room = self.store.read_room(room_id)
            if room["status"] == STATUS_CLOSED:
                raise ConflictError("room is closed and cannot accept messages", code="room_closed")
            if "team_plan" in room and invite and not set(target_ids).issubset(room["team_plan"]["plan"]["members"]):
                raise ConflictError("invitation is outside the approved roster", code="role_not_in_plan")

            sender_seat = self._one_member(room, sender_id, sender_legacy)
            if sender_seat is None:
                raise ValidationError("sender must already hold a seat in this room", code="sender_not_seated")

            # Idempotency is answered before the seat's current standing. A
            # seat that was paused or departed after posting still gets the
            # original answer for the message it already stored: replaying an
            # existing id starts nothing, so it is not a new post and the seat
            # state has nothing to decide. Only a new post is governed by it.
            # The initiator is already resolved once; compare its raw/current/
            # legacy ids without a second CLI lookup for every member.
            existing = self._find_message(room, message_id)
            if existing is not None:
                acceptable_senders = {sender_raw, sender_id}
                if sender_legacy:
                    acceptable_senders.add(sender_legacy)
                existing_targets = existing.get("target_ids")
                if existing_targets is None:
                    existing_targets = ([existing["target_id"]]
                                        if existing.get("target_id") else [])
                if (
                    existing["sender_id"] not in acceptable_senders
                    or existing["body"] != body
                    or existing.get("reply_to", "") != reply_to
                    or list(existing_targets) != target_ids
                    or existing.get("invite", False) != invite
                ):
                    raise ConflictError(
                        f"message id already used with different content: {message_id}",
                        code="message_id_conflict",
                    )
                # Same id, same content: idempotent replay. The message is
                # already durable and its reminder already dispatched. This
                # response reports that state; it starts nothing new.
                return {
                    "message": model.message_view(existing),
                    "replayed": True,
                    "accepted": True,
                    "dispatch": DISPATCH_NONE,
                }

            if not model.is_participant(sender_seat):
                # A paused or departed seat is readable but not a speaking
                # seat. The reason is the seat's own state, not the request.
                raise ConflictError(
                    f"sender's seat is {model.seat_state(sender_seat)} and cannot post",
                    code="seat_not_participating",
                )

            if reply_to and self._find_message(room, reply_to) is None:
                raise ValidationError("reply_to must reference an existing message in this room", code="reply_target_missing")

            if target_ids and invite:
                for target in targets:
                    canonical_target = target["home_id"]
                    if self._one_member(
                            room, canonical_target, target.get("legacy_home_id")) is None:
                        room["members"].append(
                            self._new_member(canonical_target, canonical_target))
            plan = self._recipient_plan(
                room, sender_raw=sender_raw, sender_id=sender_id,
                targets=targets, invite=invite, notify=notify)

            # A legacy seat found through the optional resolver is upgraded to
            # its canonical id as part of this first new write.  Historical
            # messages keep their original sender_id; only the seat changes.
            sender_seat["home_id"] = sender_id

            message = {
                "id": message_id,
                "seq": room["next_seq"],
                "sender_id": sender_id,
                "body": body,
                "reply_to": reply_to,
                "created_at": model.now_iso(),
            }
            if target_ids:
                message.update(target_ids=target_ids, invite=invite)
                if len(target_ids) == 1:
                    message["target_id"] = target_ids[0]
            recipients = list(plan["recipients"])
            message["recipients"] = list(recipients)
            room["messages"].append(message)
            room["next_seq"] = room["next_seq"] + 1
            self.store.write_room(room)
            self.locks.signal(room_id).changed()

        # The message is durable and the lock is released. Queue reminders as a
        # separate outcome so this response returns at once.
        dispatch, dispatch_detail = self._start_dispatch(
            room_id, message, recipients, notify)

        return {
            "message": model.message_view(message),
            "replayed": False,
            "accepted": True,
            "dispatch": dispatch,
            "dispatch_detail": dispatch_detail,
        }

    # -- reminder dispatch ---------------------------------------------------

    def _start_dispatch(self, room_id: str, message: dict,
                        recipients: list[str], notify: bool) -> tuple[str, dict]:
        """Queue one reminder round or coalesce it into a live round.

        One live worker exists per room+home. A second message for a target
        already in flight is recorded as pending; when the current reminder
        settles, the pending unread range is sent once as a later coalesced
        prompt. No second service, queue file or retry loop is introduced.
        """
        if not notify:
            return DISPATCH_SKIPPED, {"mode": "skipped"}
        if not recipients:
            return DISPATCH_NONE, {"mode": "none"}
        if self.reminders is None:
            return DISPATCH_NOT_CONFIGURED, {"mode": "not_configured"}
        # The original lives in the room. Even the pending list needs only its address.
        message = {"id": message["id"], "seq": message["seq"]}
        queued: list[str] = []
        coalesced: dict[str, str] = {}
        with self._dispatch_guard:
            for home_id in recipients:
                key = (room_id, home_id)
                state = self._inflight.get(key)
                if state is None:
                    self._inflight[key] = {"current": message, "pending": []}
                    queued.append(home_id)
                else:
                    state["pending"].append(dict(message))
                    coalesced[home_id] = str(state["current"].get("id") or "")
        if queued:
            worker = threading.Thread(
                target=self._dispatch_reminders,
                args=(room_id, message, queued),
                name=f"roundtable-reminder-{room_id}-{message['id']}",
                daemon=True,
            )
            worker.start()
        detail = {
            "mode": "queued" if queued else "coalesced",
            "queued_targets": queued,
            "coalesced": coalesced,
        }
        return (DISPATCH_QUEUED if queued else DISPATCH_COALESCED), detail

    def _dispatch_reminders(self, room_id: str, message: dict,
                            recipients: list[str]) -> None:
        try:
            outcomes = self.reminders.notify(room_id, message, recipients)
            self._log_reminder_outcomes(room_id, message, outcomes)
        finally:
            self._advance_inflight(room_id, recipients)

    def _advance_inflight(self, room_id: str, recipients: list[str]) -> None:
        next_work: dict[str, dict] = {}
        with self._dispatch_guard:
            for home_id in recipients:
                key = (room_id, home_id)
                state = self._inflight.get(key)
                if state is None:
                    continue
                pending = state.get("pending") or []
                if pending:
                    latest = dict(pending[-1])
                    latest["coalesced_from"] = [
                        str(item.get("id") or "") for item in pending
                        if item.get("id")]
                    state["current"] = latest
                    state["pending"] = []
                    next_work[home_id] = latest
                else:
                    self._inflight.pop(key, None)
        for home_id, latest in next_work.items():
            worker = threading.Thread(
                target=self._dispatch_reminders,
                args=(room_id, latest, [home_id]),
                name=f"roundtable-reminder-{room_id}-{latest['id']}-{home_id}",
                daemon=True,
            )
            worker.start()

    def _log_reminder_outcomes(self, room_id: str, message: dict,
                               outcomes: list[dict] | None) -> None:
        for outcome in outcomes or []:
            home_id = outcome.get("home_id", "?")
            state = outcome.get("state", "?")
            code = outcome.get("code", "")
            returncode = outcome.get("returncode")
            if state in {"reminded", "deferred", "already_read"}:
                logger.info(
                    "roundtable reminder room=%s message=%s home=%s state=%s injection=%s",
                    room_id, message["id"], home_id, state,
                    outcome.get("injection_state", ""))
            else:
                logger.warning(
                    "roundtable reminder room=%s message=%s home=%s state=%s "
                    "native=%s error_type=%s code=%s returncode=%s",
                    room_id, message["id"], home_id, state,
                    outcome.get("injection_state", ""),
                    outcome.get("error_type", ""), code,
                    returncode if returncode is not None else "")

    # -- internals -----------------------------------------------------------

    def _identity_for_write(self, home_id: str) -> dict:
        """Resolve the initiator once, before taking the room lock.

        A configured resolver failure is an explicit error: falling back to the
        raw string could append a second seat beside a legacy one.  An
        explicitly unregistered *legacy* id is different: the old room remains
        usable, but an unregistered S id is not silently invented.
        """
        if home_id == "human":
            # Human is a CAT built-in participant, not a PAOS employee home.
            return {"home_id": "human", "home_kind": "human"}
        try:
            return resolve_identity(self.identity_resolver, home_id)
        except IdentityNotRegistered:
            if legacy_project_of(home_id) is not None or home_id.startswith("rooter-"):
                return {"home_id": home_id, "registered": False}
            raise

    @staticmethod
    def _new_member(home_id: str, label: str) -> dict:
        return {
            "home_id": home_id,
            "label": label,
            "joined_at": model.now_iso(),
            "state": model.SEAT_PARTICIPANT,
            "presence": model.PRESENCE_UNKNOWN,
            "last_read_seq": 0,
            "presence_updated_at": "",
        }

    @staticmethod
    def _members_for(room: dict, canonical_home_id: str, legacy_home_id: str | None) -> list[dict]:
        keys = {canonical_home_id}
        if legacy_home_id:
            keys.add(legacy_home_id)
        return [member for member in room["members"] if member.get("home_id") in keys]

    def _one_member(self, room: dict, canonical_home_id: str, legacy_home_id: str | None) -> dict | None:
        matches = self._members_for(room, canonical_home_id, legacy_home_id)
        if len(matches) > 1:
            raise ConflictError(
                "room contains both a legacy and canonical seat for this employee; refusing to guess a merge",
                code="duplicate_seat_identity",
            )
        return matches[0] if matches else None

    @staticmethod
    def _find_message(room: dict, message_id: str) -> dict | None:
        for message in room["messages"]:
            if message["id"] == message_id:
                return message
        return None

    @staticmethod
    def _parse_after(after: object) -> int:
        if after is None or after == "":
            return 0
        try:
            value = int(after)
        except (TypeError, ValueError) as error:
            raise ValidationError("after must be an integer sequence", code="invalid_cursor") from error
        if value < 0:
            raise ValidationError("after must not be negative", code="invalid_cursor")
        return value
