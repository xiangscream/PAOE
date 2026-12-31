"""Route a Gemini Home's completed block back to its immutable Mail sender.

The file supplies only a request id. Both endpoints and the path must still
match the accepted submission. The normal delivery ledger owns duplicate
file events, process restarts and uncertain native effects.
"""

import re
from pathlib import Path

from paos_attention_service import AttentionServiceProblem, read_project_mail_input
from paos_contact import WorkstationProblem, load_native_targets
from paos_registry import ProjectRegistry
from paos_wake_delivery import (
    deliver,
    location_prompt,
    read_deliveries,
    read_reminder,
    target_for_home,
)

BLOCK = re.compile(r"^PAOE 回交 [^\s\n][^\n]*\n\^gd-([0-9a-f]{32})$", re.MULTILINE)
WAIT_FOR_RECEIPT = object()


def _reply(runner, home, rid, targets):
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
    reply = row.get("gemini_reply")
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
    location = str(todo) + "#^" + marker
    # Use the exact Contact just checked. A second lookup could pick up a rebind.
    return deliver(runner.data, sender, key, caller, location_prompt(location), location=location)


def process_returns(runner, pending):
    """Consume changed Homes. Retain only unresolved originals between events."""
    for owner in tuple(pending):
        pending.discard(owner)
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
        for rid in BLOCK.findall(pinned):
            try:
                row = _reply(runner, home, rid, targets)
            except (OSError, ValueError, WorkstationProblem, AttentionServiceProblem) as exc:
                runner.emit({"home": owner, "status": "gemini_return_unavailable", "error": str(exc)})
                continue
            if row is WAIT_FOR_RECEIPT:
                pending.add(owner)
            elif row and not row["replayed"]:
                yield row
