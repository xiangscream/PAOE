"""Read registered task lines and session reports. One worker per visible leaf."""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from board_scope import INSTALL, ROOT, item, link, resolve, staff_map
from paos_contact import load_native_targets, team_member_statuses, _team_role_summaries
from paos_content import read_changes_db
from paos_installation import effective_data_root
from paos_presence import read_record
from paos_task_links import project_lines, READ_ERRORS
from paos_todo import parse_todo
from paos_wake_delivery import target_for_home


def states(root, config, homes):
    targets = load_native_targets(root, installation_path=INSTALL) or {}
    result = {}
    with read_changes_db(effective_data_root(config)) as db:
        for who in homes:
            session = (target_for_home(targets, who, INSTALL) or {}).get("session_id")
            row = read_record(db, who, session) if session else None
            result[who] = row["state"] if row else "unknown"
    return result


def snapshot(record, root, config):
    staff, numbers = staff_map(record, config)
    team_file = item(root, "TEAM.md")
    roles = _team_role_summaries(root, set(staff), numbers)
    statuses = team_member_statuses(str(team_file), list(staff), numbers)
    team = [dict(agent_id=h, staff=n, role_summary=roles.get(h, ""), member_status=statuses.get(h))
            for h, n in staff.items()]
    item(root, "INDEX.md")
    report = project_lines(INSTALL, record["id"])
    homes = set(staff)
    for line in report["lines"]:
        line["staff"] = staff.get(line["owner"]) or line["staff"]
        if not line["staff"]:
            raise ValueError("未登记主线负责人工号")
        for edge in line["links"]:
            edge["staff"] = staff.get(edge["home"]) or edge["staff"]
        pairs = [(line["owner"], line["task"])]
        pairs.extend((e["home"], e["member"]) for e in line["links"] if "member" in e)
        for home, task in pairs:
            if home not in staff and home != ROOT:
                raise ValueError("分工超出当前项目")
            homes.add(home)
            task["artifact"] = link(task.pop("artifact_ref"), root)
            ref = task.get("present", "")
            task["present"] = link(ref, root, present=True)
            task["missing"] = bool(ref and not task["present"])
    return dict(team=team, report=report, presence=states(root, config, homes),
                observed_at=datetime.now().astimezone().isoformat())


def member(record, root, who):
    if who not in record["homes"]:
        raise ValueError("未登记本项目成员")
    text = item(root, f"Workstations/{who}/TODO.md").read_text("utf-8-sig")
    doc = parse_todo(text)
    if (doc["home_kind"], doc["project_id"], doc["home_id"]) != ("project_agent", record["id"], who):
        raise ValueError("TODO 身份不符")
    return dict(todo=text)


def serve(vault, project):
    for raw in sys.stdin:
        req = json.loads(raw)
        try:
            record, root, config = resolve(vault)
            if record["id"] != project:
                raise ValueError("库登记已变化，请重开画板")
            if req["op"] == "board":
                value = snapshot(record, root, config)
            elif req["op"] == "offers":
                from review import publications
                from action import Action
                value = publications(Action(vault, project), req["who"])
            elif req["op"] == "member":
                value = member(record, root, req["who"])
            else:
                raise ValueError("未知读取请求")
            reply = dict(id=req["id"], value=value)
        except READ_ERRORS + (sqlite3.Error,) as error:
            reply = dict(id=req["id"], error=str(error))
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--serve":
        serve(*sys.argv[2:])
    else:
        record, root, config = resolve(sys.argv[1])
        print(json.dumps(dict(project=record["id"], root=str(root), rooter=config.get("rooter_home", ""))))
