"""Record a single transport attempt for a durable reminder identity."""

import json
from pathlib import Path
from typing import Any, Callable, Iterable
from uuid import uuid4

from paos_content import changes_db, pack, read_changes_db
from paos_installation import effective_data_root, load_installation_descriptor
from paos_wake_receipt import failure_receipt
from runtime_injection import InjectionError, confirm_submission, inject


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


def _submit(target: dict | None, message: str, model: str | None, request_id: str,
            sender: Callable[..., dict], reminder_key: str) -> dict:
    """只调用一次原生发送。没有明确受理或拒绝时保留未知，不能推断为离线。"""
    if not target or not str(target.get("session_id") or "").strip():
        return {"state": "not_submitted", "reason": "unbound", "accepted": False}
    try:
        # These receivers cannot use a logical SQLite mailbox path. Pass the
        # original key separately instead of inferring a mail id from prose.
        if target.get("runtime") in {"dot", "gemini-desktop"}:
            target = {**target, "reminder_key": reminder_key}
        receipt = sender(target=target, message=message, model=model, request_id=request_id)
    except InjectionError as error:
        return failure_receipt(error)
    except ValueError as error:
        return {"state": "not_submitted", "reason": "invalid_target", "accepted": False, "error": str(error)}
    except OSError as error:
        return {"state": "uncertain", "reason": str(error), "accepted": None}
    # 原生发送以异常表示明确拒绝。普通返回值缺少肯定答复时不能据此重发。
    if not isinstance(receipt, dict) or receipt.get("accepted") is not True:
        return {"state": "uncertain", "reason": "missing_acceptance", "accepted": None}
    return {**receipt, "state": "submitted", "accepted": True}


def _binding(target):
    return {key: (target or {}).get(key) for key in ("runtime", "session_id", "base_url", "api_version")}


def _settle(data: Path, result: dict, *, confirmed_lookup: bool = False) -> dict:
    """Commit only new evidence. An observed acceptance cannot become unknown."""
    with changes_db(data) as db:
        db.execute("BEGIN IMMEDIATE")
        current = prior_delivery(db, result["agent_id"], result["reminder_key"])
        if not current or current["request_id"] != result["request_id"]:
            return result
        if confirmed_lookup:
            # The native lookup ran outside this transaction. The sender may
            # have supplied a route and diagnostics while the lookup waited.
            if current["state"] != "uncertain" or current.get("binding") != result.get("binding"):
                return current
            result = _confirmed_receipt(current)
        elif current["state"] == "submitted":
            # A status lookup can confirm acceptance before the sender returns.
            # Only fill the missing route. A late timeout cannot reopen a confirmed delivery.
            if (current.get("reason") != "confirmed_by_request_lookup"
                    or current.get("reply_route") or not result.get("reply_route")):
                return current
            result = {**current, "reply_route": result["reply_route"]}
        elif current["state"] != "uncertain" and result["state"] != "submitted":
            return current
        db.execute("UPDATE delivery_ledger SET receipt=? WHERE request_id=?",
                   (pack(result), result["request_id"]))
    return result


def _begin_delivery(db):
    db.execute("""CREATE TABLE IF NOT EXISTS delivery_ledger (
        home TEXT NOT NULL, reminder_key TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE,
        receipt TEXT NOT NULL, PRIMARY KEY(home, reminder_key))""")
    db.execute("BEGIN IMMEDIATE")


def location_prompt(location: str) -> str:
    return f"请读取原件并接续：{location}"


def cat_prompt(key: str, seq: int) -> str:
    room = key.split(":", 2)[1]
    return f"CAT {room} 第 {seq} 条，请从上次读到的位置接续。"


def _read_ranges(previous, spans):
    """Merge consecutive positions, never an unread gap."""
    ranges = []
    for start, end in sorted([*map(tuple, previous), *spans]):
        if ranges and start <= ranges[-1][1] + 1:
            ranges[-1][1] = max(end, ranges[-1][1])
        else:
            ranges.append([start, end])
    return ranges


def dismiss_cat_reminders(data, home, room, ids, spans):
    """Keep one read cursor per seat and room in the queue transaction.

    This cursor prevents enqueue after a read. A real pending delivery keeps
    its original receipt. Never overwrite accepted or uncertain submissions.
    """
    cancelled = 0
    with changes_db(data) as db:
        _begin_delivery(db)
        cursor = "cat-read:" + room
        old = prior_delivery(db, home, cursor) or {}
        ranges = _read_ranges(old.get("ranges", []), spans)
        if ranges and ranges != old.get("ranges"):
            db.execute("""INSERT INTO delivery_ledger VALUES(?,?,?,?)
                          ON CONFLICT(home,reminder_key) DO UPDATE SET receipt=excluded.receipt""",
                       (home, cursor, uuid4().hex, pack({"ranges": ranges})))
        # A repeated progress response has no old mention IDs. Its confirmed
        # cursor still repairs pending items after a lost first response.
        keys = {f"cat:{room}:{ident}" for ident in ids}
        pending = db.execute("""SELECT receipt FROM delivery_ledger WHERE home=?
                                AND json_extract(receipt,'$.state')='deferred'""", (home,)).fetchall()
        for (saved,) in pending:
            row = json.loads(saved)
            key = row["reminder_key"]
            if "cat_seq" not in row or not key.startswith(f"cat:{room}:"):
                continue
            if key not in keys and not any(start <= row["cat_seq"] <= end for start, end in ranges):
                continue
            row.update(state="not_submitted", reason="source_read")
            db.execute("UPDATE delivery_ledger SET receipt=? WHERE request_id=?",
                       (pack(row), row["request_id"]))
            cancelled += 1
    return cancelled


def deliver(data: Path, home: str, reminder_key: str, target: dict | None, message: str, *,
            model: str | None = None, cat_seq: int | None = None, location: str | None = None,
            source_refs: Iterable[str] = (), source_keys: Iterable[str] = (),
            sender: Callable[..., dict] | None = None, retry_unsubmitted: bool = False, immediate: bool = False) -> dict[str, Any]:
    """先记请求号，再调用宿主，最后按原号记受理结果。此回执不证明对方已读。

    已有记录时沿原号查询。只有调用方核实原输入仍待处理、首次绑定云桥或原绑定因忙、离线
    明确拒绝的提醒才可恢复。提交后若进程中断，先核原号，不能直接再发。
    """
    request_id = uuid4().hex
    context = {"agent_id": home, "reminder_key": reminder_key, "request_id": request_id,
               "session_id": (target or {}).get("session_id"), "runtime": (target or {}).get("runtime"),
               "binding": _binding(target),
               "source_refs": list(source_refs), "source_keys": list(source_keys), "retry": False}
    if cat_seq is not None:
        context["cat_seq"] = cat_seq
    reserved = {**context, "state": "uncertain", "reason": "reserved_before_submit", "accepted": None}
    with changes_db(data) as db:
        _begin_delivery(db)
        previous = prior_reminder(db, home, reminder_key)
        if previous is not None:
            # 原来未绑定的云桥从未提交，首次接通时可显式补送指定原信。
            # 不从旧诊断推断资格，也不能拆开 Mint 合并送出的来源。
            first_binding = (previous.get("reason") == "unbound" and not previous.get("session_id")
                             and (target or {}).get("runtime") == "dot")
            if (not retry_unsubmitted or not reminder_key.startswith(("mail:", "cat:"))
                    or previous["state"] != "not_submitted" or previous.get("accepted") is not False
                    or (not first_binding and previous.get("reason") not in {"busy", "offline"})):
                return {**previous, "replayed": True}
            if previous["reminder_key"] != reminder_key:
                return {**previous, "reason": "source_claimed_by_mint", "replayed": True}
            if not first_binding and previous.get("binding") != _binding(target):
                return {**previous, "state": "binding_lost", "reason": "binding_changed", "replayed": True}
        if cat_seq is not None:
            room = reminder_key.split(":", 2)[1]
            cursor = prior_delivery(db, home, "cat-read:" + room)
            if cursor and any(start <= cat_seq <= end for start, end in cursor["ranges"]):
                return {**context, "state": "not_submitted", "reason": "source_read",
                        "accepted": False, "replayed": True}
        if reminder_key.startswith(("mail:", "cat:")) and _has_table(db, "mint_runs"):
            old = db.execute("SELECT status FROM mint_runs WHERE target_home=? AND checkpoint_id=?",
                             (home, "source:" + reminder_key)).fetchone()
            if old:
                reason = "source_claimed_by_mint" if old["status"] == "uncertain" else "historical_reminder"
                return {"agent_id": home, "reminder_key": reminder_key, "state": "not_submitted",
                        "reason": reason, "accepted": False, "replayed": True, "retry": False}
        # Presence is advisory. Reserve before the one native call, even
        # during an active turn. Only the receiver can confirm a refusal.
        if previous is not None:
            context["retry"] = reserved["retry"] = True
            db.execute("UPDATE delivery_ledger SET request_id=?, receipt=? WHERE home=? AND reminder_key=?",
                       (request_id, pack(reserved), home, reminder_key))
        else:
            db.execute("INSERT INTO delivery_ledger VALUES(?,?,?,?)", (home, reminder_key, request_id, pack(reserved)))
    submitted = _submit(target, message, model, request_id, sender or inject, reminder_key)
    result = {**submitted, **context, "replayed": False}
    return {**_settle(data, result), "replayed": False}


def remind_mail(root: Path, *, installation_path: Path | None, agent_id: str,
                message_id: str, sender_id: str, subject: str, sender=None, immediate=False) -> dict:
    """已确认入箱的显式提醒。CLI 和画板共用原信号、直接提交及原生受理回执。"""
    from paos_contact import load_native_targets
    targets = load_native_targets(root, installation_path=installation_path) or {}
    target = target_for_home(targets, agent_id, installation_path)
    source = "mail:" + message_id
    message = f"{sender_id} 发来新消息：{subject}\n请读原信，接着处理。\n（原信：{message_id}）"
    return deliver(delivery_data(root, installation_path), agent_id, source, target,
                   message, source_refs=(source,), sender=sender, immediate=immediate)


def read_deliveries(data, home, *, request_id="", limit=20):
    """Read persisted transport outcomes without creating an installation database."""
    with read_changes_db(data) as db:
        if db is None or not _has_table(db, "delivery_ledger"):
            return []
        if request_id:
            rows = db.execute("SELECT receipt FROM delivery_ledger WHERE home=? AND reminder_key NOT GLOB 'cat-read:*' AND request_id=?",
                              (home, request_id))
        else:
            rows = db.execute("SELECT receipt FROM delivery_ledger WHERE home=? AND reminder_key NOT GLOB 'cat-read:*' ORDER BY rowid DESC LIMIT ?",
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
        if kind not in {"mail", "cat", "direct"} or not ref:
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


def deferred_ids(db, home):
    """Use the pending index without returning delivery contents or history."""
    if db is None or not _has_table(db, "delivery_ledger"):
        return []
    return [dict(row) for row in db.execute(
        """SELECT reminder_key, request_id FROM delivery_ledger
           WHERE home=? AND json_extract(receipt,'$.state')='deferred' ORDER BY rowid""", (home,))]


def deferred_mail(data, installation, homes, paused, only_home=None):
    """Drain old active-turn deferrals by original ID, never explicit sleep-mail.

    Revalidate the mailbox outside the writer. Two observers may see one row,
    but only one can reserve the native call. Never replay an uncertain call.
    """
    from paos_presence import bound_target, read_record
    from paos_home import HomeProblem
    from paos_attention_service import AttentionServiceProblem
    from paos_registry import RegistryProblem
    from paos_workstation import posix_windows_drive_locator

    with read_changes_db(data) as db:
        if db is None or not _has_table(db, "delivery_ledger") or not _has_table(db, "session_presence"):
            return
        rows = db.execute("""SELECT receipt FROM delivery_ledger AS d
            JOIN session_presence AS p ON p.home=d.home
            WHERE json_extract(receipt,'$.state')='deferred' AND p.state IN ('sleeping','active')""").fetchall()
    for saved in rows:
        row = json.loads(saved[0])
        owner, key = row["agent_id"], row["reminder_key"]
        if (only_home and owner != only_home) or owner not in homes or owner in paused:
            continue
        if (data / "mint-paused" / owner).is_file():
            continue
        try:
            target = bound_target(installation, homes[owner])
        except (OSError, ValueError, HomeProblem, AttentionServiceProblem, RegistryProblem) as error:
            yield {"status": "unavailable", "home": owner, "error": str(error)}
            continue
        stop = target.get("stop_file")
        if stop and Path(posix_windows_drive_locator(stop)).exists():
            continue
        reason = ""
        if row["binding"] != _binding(target):
            reason = "binding_changed"
        elif "cat_seq" not in row and "location" not in row:
            fact, = _read_acknowledgements(installation, homes[owner], [key])
            if fact["state"] != "unread":
                reason = "source_" + fact["state"]
        with changes_db(data) as db:
            db.execute("BEGIN IMMEDIATE")
            if prior_delivery(db, owner, key) != row:
                continue
            if not reason:
                presence = read_record(db, owner, row["session_id"])
                if not presence or presence["state"] not in {"active", "sleeping"}:
                    continue
            # Only a pending wake needs the address. Never retain it in receipt history.
            location = row.pop("location", None)
            reserved = ({**row, "state": "not_submitted", "reason": reason} if reason else
                        {**row, "state": "uncertain", "reason": "reserved_before_submit", "accepted": None})
            db.execute("UPDATE delivery_ledger SET receipt=? WHERE request_id=?",
                       (pack(reserved), row["request_id"]))
        if reason:
            yield reserved
            continue
        if location is not None:
            message = location_prompt(location)
        elif "cat_seq" in row:
            message = cat_prompt(key, row["cat_seq"])
        elif key.startswith("mail:"):
            # Codex extracts the original mail ID from this line after sleep.
            message = f"PAOE 有一封待处理来信，请读原信后接续。\n（原信：{key[5:]}）"
        else:
            message = f"请从本人工位读取原件：{key}"
        result = _submit(target, message, None, row["request_id"], inject, key)
        yield _settle(data, {**row, "reason": "", **result})


def _verify_original_submission(data, row, target):
    if (target and target.get("runtime") == "antigravity" and row.get("binding") == _binding(target)
            and row["state"] == "submitted" and row.get("native_disposition") == "exit_zero_unconfirmed"
            and row.get("trajectory_baseline")):
        from runtime_transports.antigravity import observe_sdk
        # Read-only status projection. The original send record stays intact.
        index = observe_sdk(target["session_id"], row["trajectory_baseline"])
        if index is not None:
            return {**row, "native_disposition": "trajectory_sdk_step_observed", "step_index": index}
        return row
    if row["state"] != "uncertain" or not target or row.get("binding") != _binding(target):
        return row
    if confirm_submission(target, row["request_id"]) is not True:
        return row
    return _settle(data, row, confirmed_lookup=True)


def _confirmed_receipt(row):
    # Keep a prior failure available for diagnosis without showing obsolete
    # instructions to investigate an attempt the native app has now confirmed.
    confirmed = row.copy()
    prior = {k: confirmed.pop(k) for k in ("error_code", "error", "diagnostic", "repair_owner", "next_action")
             if k in confirmed}
    if prior:
        confirmed["prior_diagnostic"] = {**prior, "reason": row.get("reason")}
    confirmed.update(state="submitted", accepted=True, reason="confirmed_by_request_lookup")
    return confirmed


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
