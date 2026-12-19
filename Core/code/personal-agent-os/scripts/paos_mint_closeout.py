"""Track new TODO completions in the existing Mint ledger."""
import json

from pathlib import Path

from paos_content import pack, read_changes_db
from paos_guidance import (HINT_EXCERPT_BUDGET, PROMPT_BUDGET, byte_count,
                           guide_excerpt, resolve_guide_ref, whole_sentences)
from paos_todo_groups import CAT_ROLE, project_groups

OPEN = {"todo", "doing", "waiting"}
SNAPSHOT = "observed:closeout"
PREFIX = "closeout:"
GUIDES = {
    "section": "TODO-AND-MINT.md#查看本段收尾",
    "neutral": "TODO-AND-MINT.md#查看本段收尾",
    "group_done": "TODO-AND-MINT.md#核对整项是否完成",
    "accepted": "TODO-AND-MINT.md#已有整项验收时收尾",
}


def event_key(task_id, generation):
    return PREFIX + pack([task_id, generation])


def _lookup(db, home, key):
    return db.execute("SELECT status,receipt FROM mint_runs WHERE target_home=? AND checkpoint_id=?",
                      (home, key)).fetchone()


def _put(db, home, key, status, value):
    db.execute("INSERT OR REPLACE INTO mint_runs VALUES(?,?,?,?)", (home, key, status, pack(value)))


def observe(db, doc, *, todo_path, previous=None, presented=False, accepted_task=""):
    """Use the same transition for a committed CLI write or an external edit."""
    home = doc["home_id"]
    snapshot = _lookup(db, home, SNAPSHOT)
    states = json.loads(snapshot["receipt"]) if snapshot else {}
    if previous is not None:
        # The live pre-write document also exposes a reopen between watcher ticks.
        _record(db, previous, states, todo_path)
    hints = _record(db, doc, states, todo_path, presented, accepted_task)
    if snapshot is None or json.loads(snapshot["receipt"]) != states:
        _put(db, home, SNAPSHOT, "observed", states)
    return hints if presented else []


def _record(db, doc, states, todo_path, presented=False, accepted_task=""):
    home = doc["home_id"]
    hints = []
    current = {task["id"]: task for task in doc["tasks"]}
    for task_id in states.keys() - current.keys():
        state, generation = states[task_id]
        if state != "absent":
            states[task_id] = ["absent", generation]
    for task_id, task in current.items():
        state = task["state"]
        prior, generation = states.get(task_id, ("absent", 0))
        if prior == state:
            continue
        if prior in OPEN and state == "done":
            generation += 1
            event = {"task_id": task_id, "generation": generation, "accepted_goal": task_id == accepted_task}
            event["hint"] = hint(doc, task, event, todo_path)
            _put(db, home, event_key(task_id, generation), "presented" if presented else "pending", event)
            hints.append(event["hint"])
        elif state != "done" and prior in {"absent", "done"} and generation:
            _retire(db, home, task_id, generation)
        states[task_id] = [state, generation]
    return hints


def _retire(db, home, task_id, generation):
    db.execute("UPDATE mint_runs SET status='superseded' WHERE target_home=? AND checkpoint_id=? AND status='pending'",
               (home, event_key(task_id, generation)))


def observer_snapshot(data, home, *, previous=None):
    from paos_mint import home_todo, ledger

    if previous is not None:
        doc = home_todo(home)
        # A CLI close and an editor reopen can coalesce into one file event.
        # Compare with the durable transition, not just the last in-memory copy.
        with read_changes_db(data) as db:
            saved = _lookup(db, home["home_id"], SNAPSHOT) if db is not None else None
        if saved:
            states = {key: state for key, (state, _) in json.loads(saved["receipt"]).items()
                      if state != "absent"}
            if states == {t["id"]: t["state"] for t in doc["tasks"]}:
                return doc

    # Re-read under the ledger transaction only for a possible transition.
    with ledger(data) as db:
        db.execute("BEGIN IMMEDIATE")
        doc = home_todo(home)
        observe(db, doc, todo_path=Path(home["home_path"]) / "TODO.md")
        return doc


def pending(db, doc, *, turn=None):
    home = doc["home_id"]
    snapshot = _lookup(db, home, SNAPSHOT)
    states = json.loads(snapshot["receipt"]) if snapshot else {}
    rows = db.execute(
        "SELECT checkpoint_id,receipt FROM mint_runs WHERE target_home=? AND status='pending' AND checkpoint_id LIKE ? ORDER BY rowid",
        (home, PREFIX + "%"))
    for row in rows:
        event = json.loads(row["receipt"])
        state, generation = states.get(event["task_id"], (None, None))
        if (state in {"done", "absent"} and generation == event["generation"]
                and (turn is None or event.get("last_turn") != turn)):
            yield row["checkpoint_id"], event


def pending_homes(data):
    with read_changes_db(data) as db:
        if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE name='mint_runs'").fetchone():
            return []
        return [row[0] for row in db.execute(
            "SELECT DISTINCT target_home FROM mint_runs WHERE status='pending' AND checkpoint_id LIKE ?",
            (PREFIX + "%",))]


def read_events(data, home):
    with read_changes_db(data) as db:
        if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE name='mint_runs'").fetchone():
            return []
        return [{"event_id": row[0], "status": row[1], **json.loads(row[2])} for row in db.execute(
            "SELECT checkpoint_id,status,receipt FROM mint_runs WHERE target_home=? AND checkpoint_id LIKE ? ORDER BY rowid DESC LIMIT 20",
            (home, PREFIX + "%"))]


def on_resume(data, home):
    """Expose pending guidance in the explicit recovery response, once."""
    from paos_mint import home_todo, ledger
    from paos_todo import TodoProblem

    try:
        with ledger(data) as db:
            db.execute("BEGIN IMMEDIATE")
            doc = home_todo(home)
            observe(db, doc, todo_path=Path(home["home_path"]) / "TODO.md")
            batch = list(pending(db, doc))
            hints = [current_hint(doc, event) for _, event in batch]
            for key, event in batch:
                _put(db, doc["home_id"], key, "presented", event)
            return hints
    except (FileNotFoundError, TodoProblem):
        # Recovery can return existing diagnostics for an unavailable TODO.
        return []


def _related(doc, task):
    roles = {ref for ref in task["source_refs"] if ref.startswith(CAT_ROLE) and "/" not in ref}
    if len(roles) == 1:
        return [peer for peer in doc["tasks"] if roles.intersection(peer["source_refs"])]
    for group in project_groups(doc["tasks"]):
        if group["name"] and any(peer["id"] == task["id"] for peer in group["tasks"]):
            return group["tasks"]
    return []


def current_hint(doc, event):
    task = next((item for item in doc["tasks"] if item["id"] == event["task_id"]), None)
    if task is not None:
        return hint(doc, task, event, event["hint"]["todo"])
    # Keep the observed completion after ordinary task cleanup. A missing
    # item gives no new basis for broadening the original advice.
    return {**event["hint"], "removed": True}


def hint(doc, task, event, todo_path):
    related = _related(doc, task)
    others = [peer["id"] for peer in related
              if peer["id"] != task["id"] and peer["state"] in OPEN]
    if others:
        scope = "section"
    elif event["accepted_goal"]:
        scope = "accepted"
    elif related:
        scope = "group_done"
    else:
        scope = "neutral"
    ref = resolve_guide_ref(GUIDES[scope])
    result = {"event_id": event_key(task["id"], event["generation"]), "task_id": task["id"],
              "state": "done", "scope": scope, "open_tasks": others,
              "todo": str(todo_path), "artifact": task["artifact_ref"], "guide_ref": GUIDES[scope]}
    if ref:
        result["guide_ref"] = f"{ref[0].as_posix()}#{ref[1]}"
        result["excerpt"] = whole_sentences(guide_excerpt(ref), HINT_EXCERPT_BUDGET)
    return result


def render_hints(hints):
    lines = []
    for item in hints:
        location = "已移出" if item.get("removed") else "原工位待办"
        line = f"{item['task_id']} 已办结。{location} {item['todo']}。专项指南 {item['guide_ref']}。"
        if item["open_tasks"]:
            line += " 同组还有 " + "、".join(item["open_tasks"]) + "。"
        if item["artifact"]:
            line += " 成果 " + item["artifact"] + "。"
        if excerpt := item.get("excerpt"):
            line += "\n" + excerpt
        lines.append(line)
    return "\n".join(lines)


def wake_pending(data, installation, home, wake=None):
    """Use the original session and record a known refusal separately from an unknown send."""
    from paos_mint import home_todo, ledger
    from paos_presence import bound_target, read, read_record
    from paos_todo import TodoProblem
    from paos_wake_delivery import deliver

    try:
        binding = bound_target(installation, home)
    except (OSError, ValueError):
        return None
    ident = home["home_id"]
    session = binding["session_id"]
    current = read(data, ident, session)
    if not current or current["state"] != "sleeping":
        return None
    with ledger(data) as db:
        db.execute("BEGIN IMMEDIATE")
        presence = read_record(db, ident, session)
        if not presence or presence["state"] != "sleeping":
            return None
        turn = [session, presence["generation"]]
        try:
            doc = home_todo(home)
        except (OSError, ValueError, TodoProblem):
            return None
        observe(db, doc, todo_path=Path(home["home_path"]) / "TODO.md")
        item = next(pending(db, doc, turn=turn), None)
        if not item:
            return None
        key, event = item
        channel_key = key + ":" + pack(turn)
        details = current_hint(doc, event)
        _put(db, ident, key, "uncertain", {**event, "last_turn": turn, "reason": "reserved_before_submit"})
    message = render_hints([details])
    if byte_count(message) > PROMPT_BUDGET:
        details = {**details, "artifact": "", "open_tasks": [], "excerpt": ""}
        message = render_hints([details])
    try:
        receipt = (deliver(data, ident, channel_key, binding, message, source_refs=[event["task_id"]])
                   if wake is None else wake(installation, home, message))
    except (OSError, ValueError) as error:
        receipt = {"state": "uncertain", "accepted": None, "reason": str(error)}
    state = ("submitted" if receipt.get("accepted") is True else
             "pending" if receipt.get("accepted") is False else "uncertain")
    with ledger(data) as db:
        db.execute("BEGIN IMMEDIATE")
        if state == "pending":
            latest = json.loads(_lookup(db, ident, SNAPSHOT)["receipt"])
            task_state, generation = latest[event["task_id"]]
            if task_state not in {"done", "absent"} or generation != event["generation"]:
                state = "superseded"
        _put(db, ident, key, state, {**event, "last_turn": turn, "delivery": receipt})
    return {"home": ident, "checkpoint_id": key, "status": state, "receipt": receipt}
