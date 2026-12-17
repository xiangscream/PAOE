"""Record a single transport attempt for a durable reminder identity."""

import json
from pathlib import Path
from uuid import uuid4

from paos_content import changes_db, pack, read_changes_db
from paos_installation import effective_data_root, load_installation_descriptor
from runtime_injection import InjectionError, InjectionUncertain, confirm_submission, inject


def delivery_data(root, installation):
    if installation is None:
        return Path(root) / "private-data"
    return effective_data_root(load_installation_descriptor(installation))


def target_for_home(targets, home_id, installation=None):
    """Resolve the registered Contact, including its legacy Home alias."""
    if not targets:
        return None
    from paos_attention_service import AttentionServiceProblem, resolve_home_by_registry
    from paos_home import HomeProblem

    exact = targets.get(home_id)
    if isinstance(exact, dict):
        return exact
    installation_file = str(installation) if installation else None
    try:
        current = resolve_home_by_registry(home_id, installation_file=installation_file)["home_id"]
    except (AttentionServiceProblem, HomeProblem):
        return None
    for key, target in targets.items():
        if not isinstance(target, dict) or key == home_id:
            continue
        try:
            if resolve_home_by_registry(key, installation_file=installation_file)["home_id"] == current:
                return target
        except (AttentionServiceProblem, HomeProblem):
            continue
    return None


def _has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def prior_delivery(db, home, reminder_key):
    if not reminder_key or not _has_table(db, "delivery_ledger"):
        return None
    row = db.execute("SELECT receipt FROM delivery_ledger WHERE home=? AND reminder_key=?",
                     (home, reminder_key)).fetchone()
    return json.loads(row["receipt"]) if row else None


def prior_reminder(db, home, reminder_key):
    """A bundled Mint attempt can own several durable source identities."""
    prior = prior_delivery(db, home, reminder_key)
    if prior is not None or not reminder_key.startswith(("mail:", "cat:")) or not _has_table(db, "delivery_ledger"):
        return prior
    row = db.execute("""SELECT delivery.receipt FROM delivery_ledger AS delivery,
                        json_each(delivery.receipt, '$.source_keys') AS source
                        WHERE delivery.home=? AND source.value=? LIMIT 1""",
                     (home, reminder_key)).fetchone()
    return json.loads(row["receipt"]) if row else None


def _submit(target, message, model, request_id, sender):
    if not target or not str(target.get("session_id") or "").strip():
        return {"state": "not_submitted", "reason": "unbound", "accepted": False}
    try:
        receipt = sender(target=target, message=message, model=model, request_id=request_id)
    except InjectionUncertain as error:
        return {**error.details(), "state": "uncertain", "reason": str(error), "accepted": None}
    except InjectionError as error:
        state, reason = {
            "native_busy": ("not_submitted", "busy"),
            "native_stopped": ("not_submitted", "stopped"),
            "native_unreachable": ("not_submitted", "offline"),
            "native_unavailable": ("not_submitted", "offline"),
            "receiver_connection_refused": ("not_submitted", "offline"),
            "dsh_session_not_found": ("binding_lost", "session_not_found"),
            "opencode_session_not_found": ("binding_lost", "session_not_found"),
            "native_session_not_found": ("binding_lost", "session_not_found"),
        }.get(error.code, ("not_submitted", "rejected"))
        return {**error.details(), "state": state, "reason": reason, "accepted": False, "error": str(error)}
    except ValueError as error:
        return {"state": "not_submitted", "reason": "invalid_target", "accepted": False, "error": str(error)}
    except OSError as error:
        return {"state": "uncertain", "reason": str(error), "accepted": None}
    if not isinstance(receipt, dict) or receipt.get("accepted") is not True:
        return {"state": "uncertain", "reason": "missing_acceptance", "accepted": None}
    return {**receipt, "state": "submitted", "accepted": True}


def _binding(target):
    return {key: (target or {}).get(key) for key in ("runtime", "session_id", "base_url", "api_version")}


def _settle(data, result):
    """Commit only new evidence. An observed acceptance cannot become unknown."""
    with changes_db(data) as db:
        db.execute("BEGIN IMMEDIATE")
        current = prior_delivery(db, result["agent_id"], result["reminder_key"])
        if current["state"] == "submitted" or (
                current["state"] != "uncertain" and result["state"] != "submitted"):
            return current
        db.execute("UPDATE delivery_ledger SET receipt=? WHERE request_id=?",
                   (pack(result), result["request_id"]))
    return result


def deliver(data, home, reminder_key, target, message, *, model=None, source_refs=(), source_keys=(),
            sender=None, retry_unsubmitted=False):
    """Reserve before submission. Only a verified bridge reply may retry a refusal."""
    request_id = uuid4().hex
    context = {"agent_id": home, "reminder_key": reminder_key, "request_id": request_id,
               "session_id": (target or {}).get("session_id"), "runtime": (target or {}).get("runtime"),
               "binding": _binding(target),
               "source_refs": list(source_refs), "source_keys": list(source_keys), "retry": False}
    reserved = {**context, "state": "uncertain", "reason": "reserved_before_submit", "accepted": None}
    with changes_db(data) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS delivery_ledger (
            home TEXT NOT NULL, reminder_key TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE,
            receipt TEXT NOT NULL, PRIMARY KEY(home, reminder_key))""")
        db.execute("BEGIN IMMEDIATE")
        previous = prior_reminder(db, home, reminder_key)
        if previous is not None:
            # Recheck under the writer transaction. A bundled Mint attempt
            # owns its sources and must never be retried as a single Mail.
            if (not retry_unsubmitted or not reminder_key.startswith("mail:dot-re-")
                    or previous["state"] != "not_submitted" or previous.get("accepted") is not False
                    or previous.get("reason") not in {"busy", "offline"}):
                return {**previous, "replayed": True}
            if previous["reminder_key"] != reminder_key:
                return {**previous, "reason": "source_claimed_by_mint", "replayed": True}
            if previous.get("binding") != _binding(target):
                return {**previous, "state": "binding_lost", "reason": "binding_changed", "replayed": True}
        if reminder_key.startswith(("mail:", "cat:")) and _has_table(db, "mint_runs"):
            old = db.execute("SELECT status FROM mint_runs WHERE target_home=? AND checkpoint_id=?",
                             (home, "source:" + reminder_key)).fetchone()
            if old:
                reason = "source_claimed_by_mint" if old["status"] == "uncertain" else "historical_reminder"
                return {"agent_id": home, "reminder_key": reminder_key, "state": "not_submitted",
                        "reason": reason, "accepted": False, "replayed": True, "retry": False}
        # Any historical claim above must leave the old receipt and ID intact.
        if previous is not None:
            context["retry"] = reserved["retry"] = True
            db.execute("UPDATE delivery_ledger SET request_id=?, receipt=? WHERE home=? AND reminder_key=?",
                       (request_id, pack(reserved), home, reminder_key))
        else:
            db.execute("INSERT INTO delivery_ledger VALUES(?,?,?,?)", (home, reminder_key, request_id, pack(reserved)))
    submitted = _submit(target, message, model, request_id, sender or inject)
    result = {**submitted, **context, "replayed": False}
    return {**_settle(data, result), "replayed": False}


def read_deliveries(data, home, *, request_id="", limit=20):
    """Read persisted transport outcomes without creating an installation database."""
    with read_changes_db(data) as db:
        if db is None or not _has_table(db, "delivery_ledger"):
            return []
        if request_id:
            rows = db.execute("SELECT receipt FROM delivery_ledger WHERE home=? AND request_id=?",
                              (home, request_id))
        else:
            rows = db.execute("SELECT receipt FROM delivery_ledger WHERE home=? ORDER BY rowid DESC LIMIT ?",
                              (home, limit))
        return [json.loads(row[0]) for row in rows]


def read_reminder(data, home, reminder_key):
    with read_changes_db(data) as db:
        return prior_reminder(db, home, reminder_key) if db is not None else None


def _read_acknowledgements(installation, home_ref, source_refs):
    from paos_attention_service import AttentionServiceProblem, read_source_status

    facts = []
    for locator in source_refs:
        kind, _, ref = locator.partition(":")
        if kind not in {"mail", "cat"} or not ref:
            continue
        try:
            source = read_source_status(home_ref=home_ref, source_kind=kind,
                                        source_ref=ref, installation_file=str(installation))
        except AttentionServiceProblem as error:
            facts.append({"source_ref": locator, "state": "unknown", "reason": error.code})
            continue
        notice = source.get("notice", {})
        deletion = source.get("deletion", {})
        if notice.get("state") == "handled" or deletion.get("was_handled"):
            state = "handled"
        elif notice.get("claimed"):
            state = "claimed"
        elif notice.get("read") or deletion.get("was_read"):
            state = "read"
        else:
            state = "unread" if notice else "unknown"
        facts.append({"source_ref": locator, "state": state})
    return facts


def _verify_original_submission(data, row, target):
    if row["state"] != "uncertain" or not target or row.get("binding") != _binding(target):
        return row
    if confirm_submission(target, row["request_id"]) is not True:
        return row
    return _settle(data, {**row, "state": "submitted", "accepted": True,
                          "reason": "confirmed_by_request_lookup"})


def status_view(root, installation, home_id, target, *, request_id=""):
    from paos_attention_service import AttentionServiceProblem, resolve_home_by_registry
    from paos_home import HomeProblem
    from paos_presence import read as read_presence

    data = delivery_data(root, installation)
    session_id = (target or {}).get("session_id")
    presence = read_presence(data, home_id, session_id) if session_id else None
    receipts = read_deliveries(data, home_id, request_id=request_id)
    if request_id and receipts:
        receipts[0] = _verify_original_submission(data, receipts[0], target)
    home_ref = None
    if any(row["source_refs"] for row in receipts):
        try:
            home_ref = resolve_home_by_registry(home_id, installation_file=str(installation))
        except (AttentionServiceProblem, HomeProblem):
            pass  # Keep the recorded transport outcome even if this Home was retired.
    for row in receipts:
        facts = _read_acknowledgements(installation, home_ref, row["source_refs"]) if home_ref else []
        row["acknowledgements"] = facts
        if (row["state"] == "submitted" and row.get("binding") == _binding(target)
                and presence and presence["state"] == "sleeping"
                and any(fact["state"] == "unread" for fact in facts)):
            row["maintenance"] = {"reason": "submitted_without_acknowledgement", "owner": "S034"}
    return {
        "session_presence": presence,
        "recent_deliveries": receipts,
        "uncertain_attempts": [row for row in receipts if row["state"] == "uncertain"],
    }
