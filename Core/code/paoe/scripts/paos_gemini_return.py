"""Route a Gemini Home's completed block back to its immutable Mail sender.

The file supplies only a request id. Both endpoints and the path must still
match the accepted submission. The normal delivery ledger owns duplicate
file events, process restarts and uncertain native effects.
"""

import re
from datetime import UTC, datetime
from pathlib import Path

from paos_attention_service import AttentionServiceProblem, read_project_mail_input
from paos_contact import WorkstationProblem, load_native_targets
from paos_content import changes_db
from paos_registry import ProjectRegistry
from paos_wake_delivery import (
    deliver,
    location_prompt,
    read_deliveries,
    read_reminder,
    target_for_home,
)

BLOCK = re.compile(r"^PAOE 回交 [^\s\n][^\n]*\n\^gd-([0-9a-f]{32})$", re.MULTILINE)
START = re.compile(r"^PAOE 已接单\n\^gd-start-([0-9a-f]{32})$", re.MULTILINE)
WAIT_FOR_RECEIPT = object()


def _record_start(data, row, observed_at):
    """Attach the first observed acknowledgement only to this submitted request.

    This is not a user input, a read/handle or an outgoing reminder. Do not
    infer a start timestamp from the final result when edits coalesce.
    """
    if row.get("assignment_ack_at"):
        return
    with changes_db(data, notify=False) as db:
        db.execute(
            """UPDATE delivery_ledger SET receipt=json_set(receipt,'$.assignment_ack_at',?)
               WHERE home=? AND request_id=? AND reminder_key=?
               AND json_extract(receipt,'$.state')='submitted'
               AND json_extract(receipt,'$.assignment_ack_at') IS NULL""",
            (observed_at, row["agent_id"], row["request_id"], row["reminder_key"]),
        )


def _reply(runner, home, rid, targets, *, observed_at, finished):
    owner = home["home_id"]
    receiver = targets.get(owner, {})
    if (
        receiver.get("runtime") != "gemini-desktop"
        or receiver.get("owner") != owner
        or receiver.get("project_id") != home["project_id"]
        or runner._is_paused(owner)
        or Path(receiver["stop_file"]).exists()
    ):
        return
    rows = read_deliveries(runner.data, owner, request_id=rid)
    if not rows:
        return
    row = rows[0]
    if (
        row.get("runtime") != "gemini-desktop"
        or row["session_id"] != receiver["session_id"]
        or not row["reminder_key"].startswith("mail:")
    ):
        return
    # Gemini can finish writing before send returns the trusted reply address.
    # Both the first receipt and a later confirmation signal the same observer.
    reply = row.get("reply_route")
    if not reply:
        if row.get("reason") in {"reserved_before_submit", "confirmed_by_request_lookup"}:
            return WAIT_FOR_RECEIPT
        return
    if row["state"] == "uncertain":
        return WAIT_FOR_RECEIPT
    if row["state"] != "submitted":
        return
    sender = reply["home"]
    marker = "gd-" + rid
    key = "location:" + marker
    if sender not in runner.homes or runner._is_paused(sender) or read_reminder(runner.data, sender, key):
        return
    caller = target_for_home(targets, sender, runner.installation)
    todo = Path(home["home_path"]) / "TODO.md"
    if (
        not caller
        or (caller.get("runtime"), caller.get("session_id")) != (reply["runtime"], reply["session"])
        or any(caller.get(key) != reply.get(key) for key in ("base_url", "api_version"))
        or todo != Path(reply["todo"])
        or todo.is_symlink()
        or (caller.get("stop_file") and Path(caller["stop_file"]).exists())
    ):
        return

    project = ProjectRegistry(runner.installation).read(home["project_id"])
    mid = row["reminder_key"][5:]
    src = read_project_mail_input(
        root=Path(project["root_path"]), project=project, agent_id=owner, message_id=mid
    )
    meta = src["mail"]["metadata"]
    if (
        meta.get("sender_kind"),
        meta.get("sender_id"),
        meta.get("recipient_agent_id"),
        meta.get("message_id"),
        meta.get("audience"),
    ) != ("agent", sender, owner, mid, "targeted"):
        return
    if observed_at:
        _record_start(runner.data, row, observed_at)
    if not finished:
        return
    location = str(todo) + "#^" + marker
    # Use the exact Contact just checked. A second lookup could pick up a rebind.
    return deliver(runner.data, sender, key, caller, location_prompt(location), location=location)


def process_returns(runner, pending):
    """Consume changed Homes. Retain only unresolved originals between events."""
    # An independent start snapshot can precede both the return block and
    # native acceptance. Keep that observation local to the subscriber until
    # the original submission and both Contacts can be verified.
    if not hasattr(runner, "_gemini_starts"):
        runner._gemini_starts = {}
    for owner in tuple(pending):
        pending.discard(owner)
        earlier = runner._gemini_starts.pop(owner, {})
        pinned = runner.docs.get(owner, {}).get("pinned", "")
        if "^gd-" not in pinned:
            continue
        home = runner.homes[owner]
        try:
            targets = (
                load_native_targets(Path(home["home_path"]), installation_path=runner.installation) or {}
            )
        except WorkstationProblem as exc:
            runner.emit({"home": owner, "status": "gemini_return_unavailable", "error": str(exc)})
            continue
        finished = dict.fromkeys(BLOCK.findall(pinned))
        starts = dict.fromkeys(START.findall(pinned))
        for rid in finished | starts:
            observed_at = earlier.get(rid)
            if not observed_at and rid not in finished:
                observed_at = datetime.now(UTC).isoformat()
            try:
                row = _reply(runner, home, rid, targets, observed_at=observed_at, finished=rid in finished)
            except (OSError, ValueError, WorkstationProblem, AttentionServiceProblem) as exc:
                runner.emit({"home": owner, "status": "gemini_return_unavailable", "error": str(exc)})
                continue
            if row is WAIT_FOR_RECEIPT:
                pending.add(owner)
                if observed_at:
                    runner._gemini_starts.setdefault(owner, {})[rid] = observed_at
            elif row and not row["replayed"]:
                yield row
