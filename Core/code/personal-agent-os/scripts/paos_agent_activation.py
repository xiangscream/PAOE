"""Verify durable Mail or CAT input before invoking the shared reminder entry."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Iterable

from paos_mail import MailProblem, dispatch_status
from paos_contact import load_native_targets
from paos_wakeup import DEFAULT_WAKE_PROMPT
from paos_wake_delivery import deliver, delivery_data, target_for_home


AGENT_ACTIVATION_SCHEMA = "paos-agent-activation/v1"
AGENT_ACTIVATION_BATCH_SCHEMA = "paos-agent-activation-batch/v1"
SUPPORTED_SOURCE_KINDS = {"mail", "cat", "system"}


class AgentActivationProblem(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def _clean_id(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise AgentActivationProblem(
            "agent_activation_id_missing",
            f"{label} 不能为空。",
            {"label": label},
        )
    return text


def stable_activation_attempt_id(
    *,
    project_id: str,
    agent_id: str,
    source_kind: str,
    source_id: str,
) -> str:
    """Derive one stable Wake attempt identity for one Agent + source fact.

    Harness/runtime/binding is intentionally absent. If an activation was
    already attempted under an older binding, a later binding mismatch fails
    closed in B2a rather than silently producing a second model turn.
    """
    project_id = _clean_id(project_id, "project_id")
    agent_id = _clean_id(agent_id, "agent_id")
    source_kind = _clean_id(source_kind, "source_kind")
    source_id = _clean_id(source_id, "source_id")
    if source_kind not in SUPPORTED_SOURCE_KINDS:
        raise AgentActivationProblem(
            "agent_activation_source_kind_invalid",
            "不支持的 Agent activation source kind。",
            {"source_kind": source_kind},
        )
    digest = hashlib.sha256(
        "\0".join(
            [project_id, agent_id, source_kind, source_id]
        ).encode("utf-8")
    ).hexdigest()[:32]
    return f"agent-{source_kind}-{digest}"


def send_pointer(installation: Path, recipient: str, source: str, created_at: str, body: str) -> dict:
    """Send one immutable room locator to a registered Home, including Rooter.

    Private room text stays in CAT. Replay uses the original message time and
    the same mailbox key, even when another Project now hosts the sender.
    """
    from datetime import datetime
    from paos_attention_service import resolve_home_by_registry, _deliver_external_mail_copy
    from paos_external_contact import external_message_id
    from paos_wake_delivery import remind_mail, read_reminder

    datetime.fromisoformat(created_at)
    home = resolve_home_by_registry(recipient, installation_file=str(installation))
    who = home["home_id"]
    mid = external_message_id("cat", home, _clean_id(source, "source_id"))
    root = Path(home["home_path"])
    title = "CAT 房间消息"
    result = _deliver_external_mail_copy(
        home_ref=home, project={"id": home.get("project_id")}, message_id=mid,
        envelope=dict(created_at=created_at, sender_kind="system", sender_id="CAT",
                      subject=title, body=body, audience="targeted"),
        request_activation=False, activation_request_id="")
    if result["mail_state"] == "delivered":
        wake = remind_mail(root, installation_path=installation, agent_id=who,
                           message_id=mid, sender_id="CAT", subject=title)
    else:
        previous = read_reminder(delivery_data(root, installation), who, "mail:" + mid)
        wake = {**(previous or {"state": result["mail_state"], "accepted": None}), "replayed": True}
    return {"message_id": mid, "mail_state": result["mail_state"], **wake}


def dismiss_cat_pointers(installation: Path, recipient: str, room: str, ids: list[str]) -> int:
    """A CAT pointer only asks the reader to visit one message, never to accept work.

    The address and room/message key match send_pointer. Staff mail with a
    similar title, other rooms and any task attached later remain untouched.
    """
    from paos_attention_service import (handle_input, mark_input_read, read_source_status,
                                        resolve_home_by_registry)
    from paos_external_contact import external_message_id
    from paos_mail import parse_mail_frontmatter
    import paos_inbox as inbox

    home = resolve_home_by_registry(recipient, installation_file=str(installation))
    count = 0
    for ident in ids:
        source = f"{room}:{ident}"
        mid = external_message_id("cat", home, source)
        path = Path(home["home_path"]) / "mailbox" / (mid + ".md")
        if not inbox.exists(path):
            continue  # Quiet messages and already cleared pointers have no envelope.
        meta = parse_mail_frontmatter(inbox.text(path))
        if (meta.get("sender_kind"), meta.get("sender_id")) != ("system", "CAT"):
            continue
        info = read_source_status(home_ref=home, source_kind="mail", source_ref=mid,
                                  installation_file=str(installation))
        notice = info.get("notice")
        if not notice or notice["state"] == "handled" or notice.get("claimed"):
            continue
        key = notice["notice_id"]
        mark_input_read(home_ref=home, notice_id=key)
        handle_input(home_ref=home, notice_id=key, resolution="已读房内原文",
                     action_ref="cat-read:" + source)
        count += 1
    return count


def activate_agent(
    *,
    root: Path,
    project_id: str,
    agent_id: str,
    source_kind: str,
    source_id: str,
    wake_prompt: str = DEFAULT_WAKE_PROMPT,
    attempt_id: str = "",
    source_verified: bool = False,
    installation_path: str | Path | None = None,
) -> dict[str, Any]:
    """Request continuation for one stable Agent identity.

    This surface intentionally does not expose runtime_id, native session id,
    driver name, or harness-specific details.
    """
    root = Path(root)
    project_id = _clean_id(project_id, "project_id")
    agent_id = _clean_id(agent_id, "agent_id")
    source_kind = _clean_id(source_kind, "source_kind")
    source_id = _clean_id(source_id, "source_id")
    if source_kind not in SUPPORTED_SOURCE_KINDS:
        raise AgentActivationProblem(
            "agent_activation_source_kind_invalid",
            "不支持的 Agent activation source kind。",
            {"source_kind": source_kind},
        )
    if source_kind in {"mail", "cat"} and not source_verified:
        raise AgentActivationProblem(
            "agent_activation_source_unverified",
            "Durable communication source 尚未验证；拒绝先唤醒后补事实。",
            {
                "source_kind": source_kind,
                "source_id": source_id,
                "agent_id": agent_id,
            },
        )

    targets = load_native_targets(root, installation_path=installation_path) or {}
    target = target_for_home(targets, agent_id, installation_path)
    if target and str(target.get("project_id") or "") not in {"", project_id}:
        raise AgentActivationProblem(
            "native_target_project_mismatch",
            "Contact native target 属其他 Project；拒绝跨 Project 注入。",
        )
    key = f"{source_kind}:{source_id}"
    result = deliver(delivery_data(root, installation_path), agent_id, key, target,
                     str(wake_prompt or DEFAULT_WAKE_PROMPT), source_refs=(key,))
    return {
        **result,
        "schema": AGENT_ACTIVATION_SCHEMA,
        "project_id": project_id,
        "source_kind": source_kind,
        "source_id": source_id,
        "source_verified": bool(source_verified),
        "target_configured": bool(target),
        "wake_requested": result["accepted"] is True and not result["replayed"],
    }


def _selected_frozen_recipients(
    *,
    frozen_recipients: list[str],
    requested_agents: Iterable[str] | None,
) -> list[str]:
    requested = []
    for value in requested_agents or []:
        agent_id = str(value or "").strip()
        if agent_id and agent_id not in requested:
            requested.append(agent_id)
    if not requested:
        return list(frozen_recipients)

    unknown = [
        agent_id
        for agent_id in requested
        if agent_id not in frozen_recipients
    ]
    if unknown:
        raise AgentActivationProblem(
            "agent_activation_recipient_not_in_source",
            "指定 Agent 不属于该 durable source 的冻结 recipient 集合。",
            {
                "unknown_agents": unknown,
                "frozen_recipients": frozen_recipients,
            },
        )

    # Preserve the source's frozen ordering rather than caller ordering.
    requested_set = set(requested)
    return [
        agent_id
        for agent_id in frozen_recipients
        if agent_id in requested_set
    ]


def activate_mail_dispatch(
    *,
    root: Path,
    project_id: str,
    message_id: str,
    agents: Iterable[str] | None = None,
    installation_path: str | Path | None = None,
    wake_prompt: str = "检查 Workstation mailbox，并从当前工位继续。",
) -> dict[str, Any]:
    """Activate frozen recipients of one already-persisted Workstation Mail.

    Mail delivery is verified first. A recipient is never woken when its
    immutable mailbox copy is missing, unreadable or conflicted.
    """
    root = Path(root)
    project_id = _clean_id(project_id, "project_id")
    message_id = _clean_id(message_id, "message_id")

    try:
        mail = dispatch_status(
            root, message_id, installation_path=installation_path,
            project_id=project_id)
    except MailProblem as problem:
        raise AgentActivationProblem(
            problem.code,
            str(problem),
            problem.details,
        ) from problem

    source_project = str(mail.get("project_id") or "")
    if source_project != project_id:
        raise AgentActivationProblem(
            "agent_activation_source_project_mismatch",
            "Workstation Mail dispatch 不属于当前 Project。",
            {
                "requested_project_id": project_id,
                "source_project_id": source_project,
                "message_id": message_id,
            },
        )

    frozen_recipients = [
        str(value)
        for value in (mail.get("recipients") or [])
        if str(value or "").strip()
    ]
    selected = _selected_frozen_recipients(
        frozen_recipients=frozen_recipients,
        requested_agents=agents,
    )
    delivery_by_agent = {
        str(item.get("recipient_agent_id") or ""): str(
            item.get("state") or "unknown"
        )
        for item in (mail.get("deliveries") or [])
        if isinstance(item, dict)
    }

    activations: list[dict[str, Any]] = []
    for agent_id in selected:
        delivery_state = delivery_by_agent.get(agent_id, "missing")
        if delivery_state != "delivered":
            activations.append(
                {
                    "schema": AGENT_ACTIVATION_SCHEMA,
                    "project_id": project_id,
                    "agent_id": agent_id,
                    "source_kind": "mail",
                    "source_id": message_id,
                    "attempt_id": stable_activation_attempt_id(
                        project_id=project_id,
                        agent_id=agent_id,
                        source_kind="mail",
                        source_id=message_id,
                    ),
                    "source_verified": False,
                    "mail_delivery_state": delivery_state,
                    "binding_present": None,
                    "wake_requested": False,
                    "state": "blocked_source_not_delivered",
                    "replayed": False,
                    "detail": (
                        "Durable Workstation Mail 尚未完整交付给该 Agent；"
                        "拒绝先唤醒后补消息。"
                    ),
                }
            )
            continue

        item = activate_agent(
            root=root,
            project_id=project_id,
            agent_id=agent_id,
            source_kind="mail",
            source_id=message_id,
            wake_prompt=wake_prompt,
            source_verified=True,
            installation_path=installation_path,
        )
        item["mail_delivery_state"] = delivery_state
        activations.append(item)

    counts: dict[str, int] = {}
    for item in activations:
        state = str(item.get("state") or "unknown")
        counts[state] = counts.get(state, 0) + 1

    return {
        "schema": AGENT_ACTIVATION_BATCH_SCHEMA,
        "project_id": project_id,
        "source_kind": "mail",
        "source_id": message_id,
        "audience": mail.get("audience"),
        "frozen_recipients": frozen_recipients,
        "selected_agents": selected,
        "mail_delivery": {
            "schema": mail.get("schema"),
            "subject": mail.get("subject"),
            "deliveries": mail.get("deliveries") or [],
        },
        "activations": activations,
        "counts": counts,
        "meta": {
            "agent_first": True,
            "runtime_harness_hidden": True,
            "new_orchestration_truth_source": False,
            "mail_delivery_and_wake_state_remain_separate": True,
        },
    }
