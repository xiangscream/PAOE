"""Typed forward links on the owner's TODO. Reverse views are derived, never stored."""
import json
from argparse import Namespace
from pathlib import Path

from paos_agent_numbers import staff_number
from paos_attention_service import AttentionServiceProblem, resolve_home_by_registry
from paos_content import pack, read_changes_db, scoped_file
from paos_home import HomeProblem
from paos_installation import effective_data_root, load_installation_descriptor
from paos_mail import MailProblem
from paos_mail_tracking import handoff_status, _confirm_sender
from paos_notice import NoticeProblem
from paos_presence import latest_stage
from paos_registry import ProjectRegistry, RegistryProblem
from paos_workstation import posix_windows_drive_locator
from paos_todo import task_snapshot
from paos_todo import TodoProblem, split_present, write_todo

READ_ERRORS = (ValueError, OSError, TodoProblem, HomeProblem, MailProblem,
               NoticeProblem, AttentionServiceProblem, RegistryProblem)
PROTECTED = ("assign:", "assign-mail:", "wait-for:")
CLOSED = {"done", "cancelled"}


def split_target(locator):
    home, sep, task = locator.partition("/")
    if not sep or not home or not task or "/" in task:
        raise ValueError("请用 HOME/TASK 定位任务")
    return home, task


def parse_wait(ref):
    locator, _, raw = ref[9:].partition(" ")
    info = json.loads(raw)
    if not isinstance(info, dict) or not isinstance(info.get("condition"), str) or not info["condition"].strip():
        raise ValueError("等待条件缺失")
    return split_target(locator), info


def waits(task):
    for ref in task["source_refs"]:
        if ref.startswith("wait-for:"):
            yield parse_wait(ref)


def wait_event(task, upstream, stages):
    """Only a new formal handoff or completion is a signal, never an ordinary edit."""
    if task["state"] in CLOSED:
        return
    for (who, key), info in waits(task):
        if who not in upstream:
            continue
        peer = task_by_id(upstream[who], key)
        if not peer:
            continue
        if peer["state"] == "cancelled":
            yield who, key, "task_cancelled", "cancelled"
            continue
        if peer["state"] == "done":
            yield who, key, "task_done", "done"
            continue
        for home, op in reversed(stages):
            if home != who or stages[home, op]["task"] != key:
                continue
            if op == info.get("after"):
                break
            if "stage:" + op in peer["source_refs"]:
                yield who, key, "stage_delivered", "stage:" + op
                break


def registered_docs(installation):
    from paos_mint import registered_homes, home_todo

    problems = []
    homes = registered_homes(installation, problems.append)
    docs = {}
    for ident, home in homes.items():
        try:
            docs[ident] = home_todo(home)
        except READ_ERRORS as error:
            # A malformed legacy row cannot conceal a typed edge if the readable
            # source has no relationship tokens. Never infer that from I/O failure.
            path = Path(home["home_path"]) / "TODO.md"
            try:
                text = path.read_text("utf-8-sig")
            except (OSError, UnicodeError):
                text = None
            if text is None or any(prefix in text for prefix in PROTECTED):
                problems.append({"home": ident, "reason": "todo_unavailable",
                                 "code": getattr(error, "code", "unreadable")})
    return homes, docs, problems


def task_by_id(doc, ident):
    return next((t for t in doc["tasks"] if t["id"] == ident), None)


def check_cycles(docs, start):
    visiting, seen = set(), set()

    def visit(node):
        if node in visiting:
            raise ValueError("循环等待：" + "/".join(node))
        if node in seen:
            return
        task = task_by_id(docs[node[0]], node[1]) if node[0] in docs else None
        if not task:
            raise ValueError("等待目标不可读：" + "/".join(node))
        visiting.add(node)
        if task["state"] not in CLOSED:
            for target, _ in waits(task):
                visit(target)
        visiting.remove(node)
        seen.add(node)
    visit(start)


def lookup(installation, ident):
    return resolve_home_by_registry(ident, installation_file=str(installation))


def mail_record(installation, home, project, mid):
    record = ProjectRegistry(installation).read_record(project)
    root = Path(posix_windows_drive_locator(record["root_path"])).expanduser()
    def resolve(ident):
        return lookup(installation, ident)
    dispatch = handoff_status(root, mid, resolve, installation)
    _confirm_sender(dispatch, home, resolve)
    return dispatch


def compact_mail(installation, home, task_id, *, apply=False, finished=False, mail=""):
    """Drop finished tracking on this TODO only. Mail status remains available by MID.

    An assignment by mail protects its source until every claim already has
    an equivalent direct HOME/TASK link on this very task. Plain tracking never
    assigns work. Unknown, partial and inconsistent receipts stay visible.
    """
    path, before, doc, task = task_snapshot(home, task_id)
    if finished and task["state"] not in CLOSED:
        raise ValueError("任务已重新打开，请核对本人 TODO")
    refs = task["source_refs"]
    remove, kept = [], []
    if mail and (not mail.partition(":")[0] or not mail.partition(":")[2]):
        raise ValueError("请用 PROJECT:MID 指定一封信")
    for ref in refs:
        if mail and ref != "sent-mail:" + mail:
            continue
        if not ref.startswith("sent-mail:"):
            continue
        project, sep, mid = ref[10:].partition(":")
        if not sep or not project or not mid:
            kept.append({"ref": ref, "reason": "invalid_locator"})
            continue
        assignment = f"assign-mail:{project}:{mid}"
        try:
            dispatch = mail_record(installation, home, project, mid)
            rows = dispatch["deliveries"]
            if (not rows or dispatch["message_id"] != mid or dispatch["project_id"] != project
                    or [row["recipient_agent_id"] for row in rows] != dispatch["recipients"]):
                raise ValueError("原号或收件范围不一致")
            for row in rows:
                receipt = row["handoff"]
                if row["state"] not in {"delivered", "deleted", "archived"}:
                    raise ValueError("收件结果待核")
                if assignment not in refs:
                    continue
                who = row["recipient_agent_id"]
                key = receipt.get("task_id")
                # A retired receipt alone cannot create an assignment. Require
                # both the original claim and a surviving direct pointer.
                transferred = row["state"] == "deleted" and receipt["state"] == "transferred"
                in_box = row["state"] == "delivered" and receipt["state"] in {"claimed", "resolved"}
                if not (key and receipt.get("claimed_by") == who and (in_box or transferred)):
                    raise ValueError("尚无可核对的在册接手任务")
                peer = lookup(installation, who)
                if peer["home_id"] != who or (who, key) == (home["home_id"], task_id):
                    raise ValueError("接手身份待核")
                target = task_snapshot(peer, key)[-1]
                if not transferred and "mail:" + mid not in target["source_refs"]:
                    raise ValueError("接手任务缺原号")
                if f"assign:{who}/{key}" not in refs:
                    raise ValueError("主线尚缺等价直接分工")
        except READ_ERRORS as error:
            kept.append({"ref": ref, "reason": getattr(error, "code", str(error))})
            continue
        if assignment in refs:
            remove.append(assignment)
        if all(r["handoff"]["state"] in {"resolved", "withdrawn", "superseded", "transferred", "read_only"} for r in rows):
            remove.append(ref)
        else:
            kept.append({"ref": ref, "reason": "pending"})
    if apply and remove:
        task["source_refs"] = [ref for ref in refs if ref not in remove]
        write_todo(path, doc, expected_fingerprint=before)
    return {"ok": True, "owner": home["home_id"], "task": task_id, "applied": bool(apply and remove),
            "remove": remove, "kept": kept}


def change_link(installation: Path, args: Namespace) -> dict:
    """从安装登记定位本人任务。分工只写主线 TODO，反向关系从主线读取。

    改派分两步。先关联新任务，再点名解除旧分工。第二步失败时保留两条关系，
    核对本线已有的接手任务后再解除旧关系。不会改成员的任务。
    """
    if hasattr(args, "journal"):
        return args.journal(installation, args)
    if args.task_command == "lines":
        return project_lines(installation, args.project, cross_project=args.cross_project)
    if args.task_command == "compact":
        return compact_mail(installation, lookup(installation, args.home), args.task, apply=args.apply, mail=args.mail)
    home = lookup(installation, args.home)
    if args.task_command == "update":
        from paos_todo import update_task
        return update_task(home, args.task, plan=args.plan, present=args.present, focus=args.focus)
    path, before, doc, task = task_snapshot(home, args.task)
    owner = home["home_id"]
    remove = args.task_command == "unlink"
    refs = task["source_refs"]
    if args.reference:
        if not remove:
            scoped_file(Path(home["project_root"] or home["home_path"]), args.reference)
        ref = "reference:" + args.reference
    elif args.assignment_mail:
        if not remove:
            raise ValueError("已有委托用 mail track --assign 关联")
        ref = "assign-mail:" + args.assignment_mail
    else:
        other, target = split_target(args.assign or args.wait_for)
        try:
            peer = lookup(installation, other)
            other = peer["home_id"]
        except READ_ERRORS:
            if not remove:
                raise
        if not remove:
            _, _, _, target_task = task_snapshot(peer, target)
            if (other, target) == (owner, args.task):
                raise ValueError("不能指向任务自身")
        pointer = other + "/" + target
        if args.assign:
            ref = "assign:" + pointer
        else:
            condition = (args.condition or "").strip()
            if not condition:
                raise ValueError("请明确要核对的 --condition")
            prefix = "wait-for:" + pointer + " "
            ref = next((r for r in refs if r.startswith(prefix)
                        and parse_wait(r)[1]["condition"] == condition), None)
            if not ref and not remove:
                if target_task["state"] in CLOSED:
                    raise ValueError("目标已结束，请核对现有成果")
                data = effective_data_root(load_installation_descriptor(installation))
                with read_changes_db(data) as db:
                    after = latest_stage(db, other, target_task) if db else ""
                ref = prefix + pack({"condition": condition, "after": after})
    if getattr(args, "replaced_by", None) and not args.assign:
        raise ValueError("--replaced-by 仅用于改派直接分工")
    if args.condition and not args.wait_for:
        raise ValueError("--condition 仅用于等待关系")
    changed = (ref in refs) == remove
    if changed:
        if remove:
            if ref.startswith("assign-mail:") and task["state"] not in CLOSED:
                raise ValueError("请先用直接分工接回邮件关系，再用 task compact 解除")
            if ref.startswith("assign:") and task["state"] not in CLOSED:
                # The replacement has to be a real direct assignment already
                # accepted on this line. Other lines still own their own edges.
                replacement = getattr(args, "replaced_by", None)
                if not replacement:
                    raise ValueError("改派请先关联接手任务，再用 --replaced-by 指明")
                successor, successor_id = split_target(replacement)
                replacement_home = lookup(installation, successor)
                replacement_ref = "assign:" + replacement_home["home_id"] + "/" + successor_id
                if replacement_ref == ref or replacement_ref not in refs:
                    raise ValueError("请先在本主线关联另一项接手任务")
                if task_snapshot(replacement_home, successor_id)[-1]["state"] in CLOSED:
                    raise ValueError("接手任务已结束")
            refs.remove(ref)
        else:
            if task["state"] in CLOSED and not args.reference:
                raise ValueError("已结束的任务不能新增分工或等待")
            refs.append(ref)
            if args.wait_for:
                _, docs, _ = registered_docs(installation)
                docs[owner] = doc
                check_cycles(docs, (owner, args.task))
        write_todo(path, doc, expected_fingerprint=before)
    return {"ok": True, "owner": owner, "task": args.task, "changed": changed, "ref": ref}


def relations(installation, home, task, *, tracked=False, project=None, issues=None):
    """Produce task references and invitations. Tracking alone never pins a task."""
    refs = task["source_refs"]
    for target, info in waits(task):
        yield target, "wait", info["condition"], None
    for ref in refs:
        kind, _, value = ref.partition(":")
        if kind == "assign":
            yield split_target(value), "assign", "", None
        elif kind == "assign-mail" or (tracked and kind == "sent-mail" and "assign-mail:" + value not in refs):
            pid, _, mid = value.partition(":")
            if project and project != pid:
                continue
            try:
                dispatch = mail_record(installation, home, pid, mid)
            except READ_ERRORS as error:
                if issues is None:
                    raise
                issues.append({"message_id": mid, "state": "unavailable",
                               "reason": getattr(error, "code", "mail_missing")})
                continue
            for delivery in dispatch["deliveries"]:
                who = delivery["recipient_agent_id"]
                claim = delivery["handoff"]
                # A retired receipt proves a past handoff, never a current task link.
                ident = (claim.get("task_id") if delivery["state"] != "deleted"
                         and claim.get("claimed_by") == who else "")
                proof = {"message_id": mid, "project": pid, "delivery": delivery["state"],
                         "handoff": claim, "subject": dispatch["subject"]}
                yield (who, ident or ""), "assign" if kind == "assign-mail" else "tracked", mid, proof


def _accepted(task):
    return task["state"] == "done" and "accepted-task:" + task["id"] in task["acceptance_refs"]


def incoming(installation, homes, docs, target, problems):
    member = task_by_id(docs[target[0]], target[1]) if target[0] in docs else None
    for owner, doc in docs.items():
        for task in doc["tasks"]:
            if not any(r.startswith(PROTECTED) for r in task["source_refs"]):
                continue
            try:
                for peer, kind, detail, proof in relations(installation, homes[owner], task):
                    if peer == target:
                        # An accepted assignment stays visible without pinning a finished member.
                        # Siblings may already have retired. Each wait and other lead still counts.
                        historical = (kind == "assign" and _accepted(task)
                                      and member is not None and member["state"] == "done")
                        yield {"home": owner, "task": task["id"], "kind": kind, "detail": detail,
                               "project": doc["project_id"], "protected": not historical, "receipt": proof}
            except READ_ERRORS as error:
                problems.append({"home": owner, "task": task["id"], "error": str(error)})


def public_dependency(edge):
    return {key: edge[key] for key in ("home", "task", "kind", "protected")}


def blockers(installation, home, tasks, *, cleaning_mail=""):
    """Check actual inbound relationships even for completed member tasks."""
    if not tasks or not installation:
        return []
    homes, docs, problems = registered_docs(installation)
    blocked = []
    for task in tasks:
        ident = task["id"]
        if not cleaning_mail and any(r.startswith(PROTECTED) for r in task["source_refs"]):
            blocked.append({"task": ident, "reason": "outgoing_dependency"})
        for edge in incoming(installation, homes, docs, (home["home_id"], ident), problems):
            if not edge["protected"]:
                continue
            # A direct TODO link survives ordinary handoff cleanup. An explicit
            # assignment by mail still needs that very message until released.
            if cleaning_mail and edge["kind"] == "assign" and edge["detail"] != cleaning_mail:
                continue
            origin = public_dependency(edge)
            if edge["project"] and home["project_id"] and edge["project"] != home["project_id"]:
                origin = {"protected": True, "restricted": True}
            blocked.append({"task": ident, "reason": "incoming_dependency", "from": origin})
    if problems:
        def location(problem):
            who = problem.get("home")
            if not who:
                return "registry"
            other = homes.get(who)
            if home["project_id"] and (not other or other["project_id"] not in ("", home["project_id"])):
                return "restricted"
            return who
        blocked.append({"reason": "dependency_check_incomplete",
                        "check_homes": sorted({location(p) for p in problems}),
                        "next": "恢复列出的工位登记、TODO 或关联原件后重新核对"})
    return blocked


def check_replacement(installation, home, previous, candidate):
    """A full writer may not silently sever links or drop a retained row."""
    old = {t["id"]: t for t in previous["tasks"]}
    new = {t["id"]: t for t in candidate["tasks"]}
    removed = []
    for ident, task in old.items():
        if ident not in new:
            removed.append(task)
            continue
        lost = set(task["source_refs"]) - set(new[ident]["source_refs"])
        if any(r.startswith(PROTECTED) for r in lost):
            raise ValueError("先用 task unlink 明确解除关系")
        if lost:
            from paos_context import local_source
            root = Path(home["project_root"] or home["home_path"])
            inputs = Path(home["home_path"]).resolve()
            for ref in lost:
                path = local_source(root, ref)
                if ref.startswith(("mail:", "notice:")) or (path and
                        path.parent in {inputs / "mailbox", inputs / "notices"}):
                    removed.append(task)
                    break
    if removed:
        reasons = blockers(installation, home, removed)
        if reasons:
            raise TodoProblem("task_link_dependency", "仍有关联或无法核实，保留原任务", {"blockers": reasons})
    for task in new.values():
        marker = "accepted-task:" + task["id"]
        if marker in task["acceptance_refs"]:
            prior = old.get(task["id"])
            if (not prior or marker not in prior["acceptance_refs"] or task["state"] != "done"
                    or prior["artifact_ref"] != task["artifact_ref"]):
                raise ValueError("验收依据限于原任务和成果。重新开工请先移除旧验收标记。")
        added = set(task["source_refs"]) - set(old.get(task["id"], {}).get("source_refs", []))
        if any(r.startswith(PROTECTED) for r in added):
            raise ValueError("请用 task link 或 mail track --assign 登记关系")


def summary(doc, task, allowed, data):
    current = doc["current"]
    focus = {ref for ref in current["context_refs"] if ref.startswith("task:")}
    view = {k: task[k] for k in ("id", "title", "state", "waiting", "result", "artifact_ref")}
    view.update(plan=task.get("plan", ""), present=task.get("present", ""), doing="", objective="")
    if focus == {"task:" + task["id"]}:
        view.update(plan=view["plan"] or current["next_action"], doing=current["doing"],
                    objective=current["objective"])
    view["focused"] = focus == {"task:" + task["id"]}
    view["current_updated_at"] = current["updated_at"] if view["focused"] else ""
    view["stages"] = [r[6:] for r in task["source_refs"] if r.startswith("stage:")]
    # A plain done checkbox does not identify an acceptance. A stage must
    # match both this TODO and a completed operation in the existing ledger.
    view["delivery_state"] = "unconfirmed"
    if task["state"] == "cancelled":
        view["delivery_state"] = "cancelled"
    elif _accepted(task):
        view["delivery_state"] = "accepted"
    elif view["stages"]:
        with read_changes_db(data) as db:
            if db and latest_stage(db, doc["home_id"], task):
                view["delivery_state"] = "delivered"
    view["conditions"] = []
    for ref in task["source_refs"]:
        if ref.startswith("wait-for:"):
            try:
                (who, _), info = parse_wait(ref)
            except ValueError:
                view["invalid_wait"] = True
            else:
                if allowed is None or who in allowed:
                    view["conditions"].append(info["condition"])
    return view


def _index_locators(text, issues=None):
    """Read the current list only. Keep old examples and fenced text out of it."""
    current = found = False
    fence = ""
    for raw in text.splitlines():
        line = raw.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = ""
        elif line.startswith(("\x60\x60\x60", "~~~")):
            fence = line[:len(line) - len(line.lstrip(line[0]))]
        elif line.startswith(("# ", "## ")):
            current = line == "## 当前主线"
            found |= current
        elif current and line.startswith("- **"):
            locator, separator, _ = line[4:].partition("**")
            yield locator if separator else ""
    if not found and issues is not None:
        issues.append({"locator": "INDEX.md#当前主线", "state": "section_missing"})


def present_target(installation: Path, project: str, locator: str) -> dict[str, str]:
    """按目标库定位文件。仅检查文件是否存在，不读正文，不追踪导航页内的链接。

    path 是相对目标登记根的已解码路径，query 和 fragment 保持作者原样。
    空项目号是安装级工位。目标离线时不借用同名本地文件。
    """
    try:
        explicit, address = split_present(locator)
        if address.scheme == "https":
            return {"state": "external", "url": locator}
        project = explicit or project
        if project:
            base = ProjectRegistry(installation).read_record(project)["root_path"]
        else:
            base = lookup(installation, "rooter-001")["home_path"]
        root = Path(posix_windows_drive_locator(base)).expanduser().resolve()
        path = (root / address.path).resolve()
        if path.is_relative_to(root) and path.is_file():
            return dict(state="local", project=project, path=path.relative_to(root).as_posix(),
                        query=address.query, fragment=address.fragment)
    except (ValueError, OSError, RegistryProblem, AttentionServiceProblem, HomeProblem, TodoProblem) as error:
        return dict(state="unavailable", project=project, reason=getattr(error, "code", "invalid_or_unavailable"))
    return dict(state="unavailable", project=project, reason="file_unavailable")


def project_lines(installation: Path, project: str, *, cross_project: bool = False) -> dict:
    """沿一份 INDEX 查主线及其直接分工、等待。仅显式跨库时解析其他库和展示地址。

    每个工位的 TODO 只在本次查询中复用。没有明确关系时不查其他工位或邮件。
    """
    from paos_mint import home_todo
    from paos_home import project_agent_home
    record = ProjectRegistry(installation).read(project)
    data = effective_data_root(load_installation_descriptor(installation))
    index = Path(posix_windows_drive_locator(record["root_path"])).expanduser() / "INDEX.md"
    allowed = set(record["homes"])
    lines, issues, docs, seen = [], [], {}, set()

    def document(who):
        if who not in docs:
            if who in allowed:
                home = project_agent_home(project=record, agent_id=who)
            else:
                home = lookup(installation, who)
                if not cross_project and home["home_kind"] != "rooter":
                    raise ValueError("不在本项目")
            docs[who] = home_todo(home)
        return docs[who]

    def staff(who):
        return staff_number(who, installation_path=installation)

    def describe(doc: dict, task: dict) -> dict:
        item = summary(doc, task, None if cross_project else allowed, data)
        if cross_project:
            item["project"] = doc["project_id"]
            if item["present"]:
                item["present_target"] = present_target(installation, doc["project_id"], item["present"])
        return item

    for locator in _index_locators(index.read_text("utf-8-sig"), issues):
        try:
            name, ident = split_target(locator)
            owner = name if name in allowed else lookup(installation, name)["home_id"]
            if (owner, ident) in seen:
                continue
            seen.add((owner, ident))
            doc = document(owner)
            task = task_by_id(doc, ident)
            if not task or task["state"] in CLOSED:
                issues.append({"locator": locator, "state": "retired"})
                continue
            edges = {}
            for ref in task["source_refs"]:
                if ref.startswith("assign:"):
                    who, key = split_target(ref[7:])
                    kind, condition = "assign", ""
                elif ref.startswith("wait-for:"):
                    (who, key), info = parse_wait(ref)
                    kind, condition = "wait", info["condition"]
                else:
                    continue
                if not cross_project and who not in allowed and not (owner in allowed and who == "rooter-001"):
                    continue
                if (who, key) not in edges:
                    edge = dict(home=who, staff=staff(who), project=project, task=key,
                                kinds=[], conditions=[], state="unverified")
                    edges[who, key] = edge
                    try:
                        peer = document(who)
                    except READ_ERRORS:
                        peer = None
                    if cross_project:
                        edge["project"] = peer["project_id"] if peer else None
                    member = task_by_id(peer, key) if peer else None
                    if member:
                        edge.update(state="linked", member=describe(peer, member))
                edge = edges[who, key]
                if kind not in edge["kinds"]:
                    edge["kinds"].append(kind)
                if condition:
                    edge["conditions"].append(condition)
                    if edge.get("member", {}).get("state") == "cancelled":
                        edge["state"] = "needs_review"
            if not cross_project and owner not in allowed and not edges:
                issues.append({"locator": locator, "state": "unlinked"})
                continue
            lines.append(dict(ok=True, project=project, owner=owner, staff=staff(owner),
                              task=describe(doc, task), links=list(edges.values()),
                              issues=[], locator=locator))
        except READ_ERRORS as error:
            issues.append({"locator": locator, "state": "unavailable",
                           "reason": getattr(error, "code", "invalid_or_unavailable")})
    return dict(ok=True, project=project, lines=lines, issues=issues)


def view(installation, project, owner, ident):
    record = ProjectRegistry(installation).read_record(project)
    data = effective_data_root(load_installation_descriptor(installation))
    home = lookup(installation, owner)
    owner = home["home_id"]
    allowed = set(record["homes"])
    if home["home_kind"] != "rooter" and owner not in allowed:
        raise ValueError("目标不在当前项目")
    homes, docs, problems = registered_docs(installation)
    if owner not in docs or not (task := task_by_id(docs[owner], ident)):
        raise ValueError("主线不可读或已退出")
    edges, issues = {}, []
    try:
        for (who, key), kind, detail, proof in relations(
                installation, home, task, tracked=True, project=project, issues=issues):
            # Keep the project roster closed. A typed edge can include the
            # installation Rooter; ordinary correspondence grants no task view.
            rooter_edge = (owner in allowed and kind in {"assign", "wait"}
                           and homes.get(who, {}).get("home_kind") == "rooter")
            if who not in allowed and not rooter_edge:
                issues.append({"state": "out_of_scope"})
                continue
            row = edges.setdefault((who, key, "" if key else detail), {
                "home": who, "task": key, "project": project, "staff": staff_number(who, installation_path=installation),
                "kinds": [], "messages": [], "conditions": [], "receipts": []})
            if kind not in row["kinds"]:
                row["kinds"].append(kind)
            if kind == "wait":
                row["conditions"].append(detail)
            elif detail:
                row["messages"].append(detail)
                row["receipts"].append(proof)
            if not key:
                handoff = proof["handoff"]["state"]
                row["state"] = ("retired" if proof["delivery"] == "deleted" else
                                "invited" if handoff == "awaiting_claim" else "unverified")
                continue
            peer = task_by_id(docs[who], key) if who in docs else None
            if peer and kind == "wait" and peer["state"] == "cancelled" and row.get("state") != "needs_review":
                row["state"] = "needs_review"
                issues.append({"home": who, "task": key, "state": "wait_source_cancelled",
                               "next": "核对取消原因，调整原等待或改派"})
            if not peer or (kind != "wait" and detail and "mail:" + detail not in peer["source_refs"]):
                row.setdefault("state", "unverified")
                issues.append({"home": who, "task": key, "state": "unverified", "source": detail})
                continue
            row["member"] = summary(docs[who], peer, allowed, data)
            if row.get("state") != "needs_review":
                row["state"] = "linked"
        check_cycles(docs, (owner, ident))
    except READ_ERRORS as error:
        issues.append({"state": "unavailable", "reason": getattr(error, "code", "link_invalid")})
    back = list(incoming(installation, homes, docs, (owner, ident), problems))
    if owner not in allowed:
        outgoing = any("assign" in row["kinds"] or "wait" in row["kinds"] for row in edges.values())
        if not outgoing and not any(edge["home"] in allowed for edge in back):
            raise ValueError("本项目没有关联该安装级任务的依据")
    if problems:
        issues.append({"state": "reverse_incomplete"})
    visible = []
    for incoming_link in back:
        if incoming_link["home"] in allowed:
            visible.append(incoming_link)
        elif owner in allowed and incoming_link["home"] == "rooter-001":
            visible.append(public_dependency(incoming_link))
        else:
            issues.append({"state": "restricted_dependency", "protected": incoming_link["protected"]})
    return {"ok": True, "project": project, "owner": owner,
            "owner_project": home["project_id"], "staff": staff_number(owner, installation_path=installation),
            "task": summary(docs[owner], task, allowed, data), "links": list(edges.values()),
            "references": [r[10:] for r in task["source_refs"] if r.startswith("reference:")],
            "incoming": visible, "issues": issues}


def add_link_parsers(group):
    from paos_journal import add_journal_commands
    add_journal_commands(group)
    update = group.add_parser("update", help="按本人任务号更新打算、呈现入口或切换焦点")
    update.add_argument("home")
    update.add_argument("task")
    update.add_argument("--plan", help="本项下一步")
    update.add_argument("--present", help="长期成果入口，相对路径、project:项目号/相对路径或 HTTPS")
    update.add_argument("--focus", action="store_true", help="切换当前任务，保留原项等待")
    lines = group.add_parser("lines", help="从项目 INDEX 读当前主线、直接分工与等待，不查信",
                             description="INDEX.md 的 ## 当前主线 下每项一行 - **工位/任务号** · 简题。仅列未结束主线。")
    lines.add_argument("project")
    lines.add_argument("--cross-project", action="store_true",
                       help="沿明确关系读取其他登记项目的任务并定位 Present，不读文件内容")
    compact = group.add_parser("compact", help="预览本人任务的已办发信引用及已有等价直接分工的委托")
    compact.add_argument("home")
    compact.add_argument("task")
    compact.add_argument("--mail", default="", metavar="PROJECT:MID", help="只核该信，不读取其他往来")
    compact.add_argument("--apply", action="store_true", help="仅更新本人 TODO。保留未决跟踪、原号回执和收件人原件")
    for name in ("link", "unlink"):
        cmd = group.add_parser(name)
        cmd.add_argument("home")
        cmd.add_argument("task")
        relation = cmd.add_mutually_exclusive_group(required=True)
        relation.add_argument("--assign", metavar="HOME/TASK")
        relation.add_argument("--wait-for", metavar="HOME/TASK")
        relation.add_argument("--reference", metavar="FILE")
        relation.add_argument("--assignment-mail", metavar="PROJECT:MID")
        cmd.add_argument("--condition")
        if name == "unlink":
            cmd.add_argument("--replaced-by", metavar="HOME/TASK", help="本线已关联的新接手任务")
