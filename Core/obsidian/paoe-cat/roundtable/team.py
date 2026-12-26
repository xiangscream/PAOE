"""Structured roles and approvals attached to one goal's existing CAT room."""

from __future__ import annotations

import hashlib
import json
import re

from roundtable import model
from roundtable.errors import ConflictError, ValidationError


def stable_id(prefix, *parts):
    content = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return prefix + hashlib.sha256(content).hexdigest()[:30]


def role_values(value):
    if not isinstance(value, dict):
        raise ValidationError("role must contain duty, arrangement and deliverables")
    return {key: model.clean_body(value.get(key)) for key in ("duty", "arrangement", "deliverables")}


class TeamRooms:
    """Apply the registered Human's releases and the goal reviewer's verified decision."""

    def __init__(self, service, reader=None):
        self.service = service
        self.reader = reader

    def proof(self, receipt_id, action):
        receipt_id = model.validate_message_id(receipt_id)
        if self.reader is None:
            raise ConflictError(
                "registered action reader is not configured", code="human_action_unavailable"
            )
        proof = self.reader(receipt_id)
        if (
            not isinstance(proof, dict)
            or proof.get("id") != receipt_id
            or proof.get("action") != action
            or not isinstance(proof.get("subject"), dict)
        ):
            raise ConflictError(
                "registered action does not match this operation", code="human_action_mismatch"
            )
        return proof["subject"]

    @staticmethod
    def state(room):
        team = room.get("team_plan")
        if team is None:
            raise ConflictError(
                "ordinary shared room has no governed team plan", code="not_dedicated_room"
            )
        return team

    def open(self, receipt_id):
        plan = self.proof(receipt_id, "open-plan")
        srv = self.service
        owner = srv._identity_for_write(model.validate_home_id(plan.get("owner")))["home_id"]
        project = model.validate_home_id(plan["project"]) if plan.get("project") else ""
        task = model.validate_message_id(plan.get("task"))
        members = plan.get("members")
        if not isinstance(members, list) or not members:
            raise ValidationError("plan requires its approved roster")
        roster = list(
            dict.fromkeys(
                srv._identity_for_write(model.validate_home_id(m))["home_id"] for m in members
            )
        )
        if owner not in roster or "human" in roster:
            raise ValidationError("include the owner and only employee seats in the roster")
        room_id = stable_id("room-", project, owner, task)
        title = model.clean_title(plan.get("title"))
        context = model.clean_task_context(
            {
                "project_id": project,
                "index_path": plan["path"],
                "goal": title,
                "source_ref": task,
                "human_request_ref": receipt_id,
            }
        )
        policy = model.validate_close_policy(plan.get("close_policy", "owner"))
        srv.store.ensure_root()
        with srv.locks.get(room_id):
            if srv.store.has_room(room_id):
                room = srv.store.read_room(room_id)
                team = self.state(room)
                if receipt_id in team["human_actions"] and team["plan_receipt"] != receipt_id:
                    return {
                        "room_id": room_id,
                        "team": team,
                        "invitation": {"replayed": True, "dispatch": "none"},
                    }
                if room["status"] == "closed":
                    if team["plan_receipt"] == receipt_id:
                        return {
                            "room_id": room_id,
                            "team": team,
                            "invitation": {"replayed": True, "dispatch": "none"},
                        }
                    raise ConflictError("the accepted goal is already closed", code="room_closed")
                if team["plan_receipt"] != receipt_id:
                    old = team["plan"]
                    previous = set(old["members"])
                    affected = set(roster) - previous
                    if old.get("content_version") != plan.get("content_version"):
                        affected.update(plan.get("affected_members", roster))
                    for member in room["members"]:
                        if member["home_id"] != "human" and member["home_id"] not in roster:
                            member["state"] = model.SEAT_LEFT
                    for staff in roster:
                        seat = next((m for m in room["members"] if m["home_id"] == staff), None)
                        if seat is None:
                            room["members"].append(srv._new_member(staff, staff))
                        elif staff not in previous:
                            seat["state"] = model.SEAT_PARTICIPANT
                    team["roles"] = {
                        k: {**role, "approved": role["approved"] and k not in affected}
                        for k, role in team["roles"].items()
                        if k in roster
                    }
                    team["revision"] += 1
                    team.update(plan=plan, plan_receipt=receipt_id)
                    team["human_actions"][receipt_id] = "open-plan"
                    room.update(title=title, task_context=context, close_policy=policy)
                    srv.store.write_room(room)
                    srv.locks.signal(room_id).changed()
            else:
                room = srv.store.new_room_document(
                    room_id,
                    title,
                    created_by=owner,
                    owner_id=owner,
                    close_policy=policy,
                    task_context=context,
                )
                room["team_plan"] = {
                    "plan": plan,
                    "plan_receipt": receipt_id,
                    "roles": {},
                    "revision": 0,
                    "roles_receipt": "",
                    "human_actions": {receipt_id: "open-plan"},
                    "accepted": None,
                }
                room["members"] = [srv._new_member(m, m) for m in ["human", *roster]]
                srv.store.write_room(room)
                srv.locks.signal(room_id).changed()
        # A plan update can retain approved seats. Never ask them to fill
        # their cards again. Replay the original targets if already posted.
        message_id = stable_id("plan-", receipt_id)
        roles = room["team_plan"]["roles"]
        recipients = [m for m in roster if m != owner and not roles.get(m, {}).get("approved")]
        prior = next((m for m in room["messages"] if m["id"] == message_id), None)
        if prior:
            recipients = prior["target_ids"]
        if not recipients and not prior:
            return {"room_id": room_id, "team": self.read(room_id),
                    "invitation": {"dispatch": "none", "target_ids": []}}
        invitation = srv.post_message(
            room_id,
            {
                "sender_id": owner,
                "message_id": message_id,
                "body": f"团队计划已通过。请在「{title}」填写本人职责、安排和交付物。",
                "target_ids": recipients,
                "notify": bool(recipients),
            },
        )
        return {"room_id": room_id, "team": self.read(room_id), "invitation": invitation}

    def read(self, room_id):
        srv = self.service
        with srv.locks.get(model.validate_room_id(room_id)):
            room = srv.store.read_room(room_id)
            return dict(self.state(room))

    def propose(self, room_id, home, payload):
        srv = self.service
        room_id = model.validate_room_id(room_id)
        home = srv._identity_for_write(model.validate_home_id(home))["home_id"]
        actor = srv._identity_for_write(model.validate_home_id(payload.get("actor_id")))["home_id"]
        values = role_values(payload.get("role"))
        if home != actor:
            raise ConflictError("a member proposes only their own role", code="role_owner_mismatch")
        with srv.locks.get(room_id):
            room = srv.store.read_room(room_id)
            team = self.state(room)
            if room["status"] != "open" or home not in team["plan"]["members"]:
                raise ConflictError(
                    "member or room is not active in this approved plan", code="role_not_in_plan"
                )
            old = team["roles"].get(home, {})
            if old.get("role") == values:
                return old
            if payload.get("expected_revision") != old.get("revision", 0):
                raise ConflictError("read the latest role before saving", code="role_version_conflict")
            team["revision"] += 1
            draft = {
                "home": home,
                "revision": old.get("revision", 0) + 1,
                "role": values,
                "approved": False,
            }
            team["roles"][home] = draft
            srv.store.write_room(room)
            srv.locks.signal(room_id).changed()
            return draft

    def apply_human(self, room_id, action, receipt_id):
        srv = self.service
        room_id = model.validate_room_id(room_id)
        if action not in {"approve-roles", "save-role", "accept-goal"}:
            raise ValidationError("unknown Human team action")
        receipt_id = model.validate_message_id(receipt_id)
        with srv.locks.get(room_id):
            room = srv.store.read_room(room_id)
            team = self.state(room)
            if team["human_actions"].get(receipt_id) == action:
                return {"team": team, "replayed": True, "dispatch": "none"}
            if room["status"] != "open":
                raise ConflictError("room is closed", code="room_closed")
            subject = self.proof(receipt_id, action)
            if subject.get("room") != room_id:
                raise ConflictError("Human action belongs to another room", code="human_action_mismatch")
            recipients = []
            if action == "save-role":
                home = model.validate_home_id(subject.get("home"))
                if home not in team["plan"]["members"]:
                    raise ConflictError("employee is outside this plan", code="role_not_in_plan")
                old = team["roles"].get(home, {})
                if subject.get("expected_revision") != old.get("revision", 0):
                    raise ConflictError("role changed before save", code="role_version_conflict")
                team["revision"] += 1
                team["roles"][home] = {
                    "home": home,
                    "revision": old.get("revision", 0) + 1,
                    "role": role_values(subject.get("role")),
                    "approved": bool(team["roles_receipt"]),
                }
                recipients = [home]
                body = f"Human 更新了你在「{room['title']}」的角色卡，请在继续本房任务前查看最新安排。"
            elif action == "approve-roles":
                if subject.get("expected_revision") != team["revision"]:
                    raise ConflictError(
                        "the reviewed role set has changed", code="role_version_conflict"
                    )
                if set(team["roles"]) != set(team["plan"]["members"]):
                    raise ConflictError(
                        "one or more proposed roles are missing", code="roles_incomplete"
                    )
                for role in team["roles"].values():
                    role["approved"] = True
                team["roles_receipt"] = receipt_id
                recipients = list(team["plan"]["members"])
                body = f"Human 已通过「{room['title']}」的角色安排。请接入本人任务。"
            else:
                if room["close_policy"] != "human_confirm":
                    raise ConflictError(
                        "this goal names its owner as reviewer", code="goal_reviewer_mismatch"
                    )
                scope = (room["owner_id"], team["plan"]["version"], team["revision"], team["roles_receipt"])
                if tuple(subject.get(k) for k in ("owner", "version", "revision", "roles_receipt")) != scope:
                    raise ConflictError("the accepted plan or roles changed", code="goal_not_ready")
                self._accept(room, subject)
                body = ""
            team["human_actions"][receipt_id] = action
            message = None
            if recipients:
                message = {
                    "id": stable_id("decision-", receipt_id),
                    "seq": room["next_seq"],
                    "sender_id": "human",
                    "body": body,
                    "created_at": model.now_iso(),
                    "reply_to": "",
                    "target_ids": recipients,
                    "recipients": recipients,
                    "invite": False,
                }
                room["messages"].append(message)
                room["next_seq"] += 1
            srv.store.write_room(room)
            srv.locks.signal(room_id).changed()
        dispatch = (
            srv._start_dispatch(
                room_id,
                message,
                recipients,
                True,
            )[0]
            if message
            else "none"
        )
        return {"team": team, "replayed": False, "dispatch": dispatch}

    @staticmethod
    def _accept(room, payload):
        team = room["team_plan"]
        if (
            not team["roles_receipt"]
            or any(not role["approved"] for role in team["roles"].values())
            or payload.get("task") != team["plan"]["task"]
        ):
            raise ConflictError("goal or approved roles do not match", code="goal_not_ready")
        last_human = max((m["seq"] for m in room["messages"] if m["sender_id"] == "human"), default=0)
        read_to = payload.get("read_to")
        if type(read_to) is not int or read_to < last_human or read_to > room["next_seq"] - 1:
            raise ConflictError("read current Human input before acceptance", code="human_input_unread")
        for key in ("artifact", "basis", "remaining"):
            model.clean_body(payload.get(key))
        versions = payload.get("versions")
        if not isinstance(versions, dict) or not all(
            isinstance(versions.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", versions[key])
            for key in ("artifact", "basis")
        ):
            raise ValidationError("acceptance requires versions of both reviewed files")
        team["accepted"] = {
            k: payload[k] for k in ("task", "artifact", "basis", "remaining", "read_to", "versions")
        }
        if payload.get("carried"):
            team["accepted"]["carried"] = payload["carried"]
        room["status"] = "closed"
        room["closed_at"] = model.now_iso()

    def accept_owner(self, room_id, payload):
        receipt = payload.get("receipt_id")
        if (
            set(payload) != {"receipt_id"}
            or not isinstance(receipt, str)
            or not receipt.startswith("oa-")
        ):
            raise ConflictError(
                "use the owner's verified task acceptance", code="owner_acceptance_required"
            )
        srv = self.service
        with srv.locks.get(model.validate_room_id(room_id)):
            room = srv.store.read_room(room_id)
            team = self.state(room)
            if room["close_policy"] != "owner":
                raise ConflictError(
                    "the goal's acceptance owner is required", code="goal_reviewer_mismatch"
                )
            if team.get("owner_acceptance") == receipt:
                return {"team": team, "replayed": True}
            # This reader only checks the local Home, files and handoffs. It does not call CAT.
            subject = self.proof(receipt, "owner-accept")
            if (
                subject.get("room"),
                subject.get("owner"),
                subject.get("version"),
                subject.get("revision"),
                subject.get("roles_receipt"),
            ) != (
                room_id,
                room["owner_id"],
                team["plan"]["version"],
                team["revision"],
                team["roles_receipt"],
            ):
                raise ConflictError(
                    "acceptance does not match the current team", code="owner_acceptance_mismatch"
                )
            evidence = subject["acceptance"]
            if team["accepted"] is not None:
                if team["accepted"] == evidence:
                    return {"team": team, "replayed": True}
                raise ConflictError(
                    "goal already accepted against different evidence", code="goal_already_accepted"
                )
            self._accept(room, evidence)
            team["owner_acceptance"] = receipt
            srv.store.write_room(room)
            srv.locks.signal(room_id).changed()
            return {"team": team, "replayed": False}
