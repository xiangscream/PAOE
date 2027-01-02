"""日常只需写清这次做什么、为什么改、下一步由谁接。

新任务、手写 Markdown 和原有命令共用一份 TODO。收到一封补充材料时，
先写回原话和处理，再收起本人这封信。此处不审批、不生成中间委托。
"""
from __future__ import annotations

import re
import sys
from argparse import Namespace
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

from paos_note import append, latest, note_of, paragraph, quote_lines, stamp


def add_task_parser(sub) -> None:
    """Register task verbs without importing a team plan, inbox or transport."""
    group = sub.add_parser("task", help="开工、接续、记原话、分工和验收").add_subparsers(
        dest="task_command", required=True
    )
    add_journal_commands(group)
    assets = group.add_parser("assets", help="按 S009-T3 这样的任务码只读列出文件，默认查登记项目")
    assets.add_argument("code")
    scope = assets.add_mutually_exclusive_group()
    scope.add_argument("--project", help="只查一个登记项目")
    scope.add_argument("--root", help="只查指定业务目录，例如另存素材的目录")
    digest = group.add_parser("digest", help="只读变动工位、当前行动、带时间的记录和作品路径",
        description="按已有变更选工位，回读当前 TODO 和时间窗内的个人记录，不读取信箱或共享稿正文。"
                    "日志按标题时间筛选，不能据此还原已删正文或区分同一秒内的先后。不会推进消费游标。")
    window = digest.add_mutually_exclusive_group()
    window.add_argument("--since", help="最近时长，例如 30m、2h 或 1d，默认 2h")
    window.add_argument("--after-seq", type=int, help="只选序号大于 N 的变更，用该序号的时间筛选记录")
    digest.add_argument("--project", help="只看指定登记项目，默认全局含 Rooter")
    digest.add_argument("--max-chars", type=int, default=12000, help="JSON 字符预算，默认 12000，最少 512")
    activity = group.add_parser("activity", help="只读各席最近输入时间与本轮明确焦点，未提供不表示空闲")
    activity.add_argument("--project", help="只看该项目")
    activity.add_argument("--summary", action="store_true", help="只读本轮时间、明确任务号与独立会话状态")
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
    for name, help_text in (("link", "在本人 TODO 关联分工、等待或原件"),
                            ("unlink", "解除本人任务的关联，在办分工改派时先关联接手任务")):
        cmd = group.add_parser(name, help=help_text, description=help_text)
        cmd.add_argument("home", help="本人工号或工位号")
        cmd.add_argument("task", help="本人任务号")
        relation = cmd.add_mutually_exclusive_group(required=True)
        relation.add_argument("--assign", metavar="HOME/TASK", help="成员的工号和任务号，改派时先关联接手任务")
        relation.add_argument("--wait-for", metavar="HOME/TASK", help="等待的上游任务，须同时给出 --condition")
        relation.add_argument("--reference", metavar="FILE", help="任务所用的原件路径")
        cmd.add_argument("--condition", help="等待条件。解除等待时沿用原条件")
        if name == "unlink":
            relation.add_argument("--assignment-mail", metavar="PROJECT:MID", help="已结束任务的历史委托信")
            cmd.add_argument("--replaced-by", metavar="HOME/TASK", help="本线已关联的新接手任务")
        else:
            cmd.set_defaults(assignment_mail=None)

    accept = group.add_parser("accept", help="登记成果和验收依据，按依赖清理已办输入")
    accept.add_argument("home", help="本人工号或工位号")
    accept.add_argument("--task", required=True, help="要办结的本人任务号")
    accept.add_argument("--artifact", required=True, help="可回读的成果位置")
    accept.add_argument("--basis", required=True, help="验收原件。普通自验也可引用 fact:事实、session:会话、stage:交付号或 HTTPS 链接")
    accept.add_argument("--remaining", required=True, help="剩余事项和去向，已全部完成时写“无”")
    accept.add_argument("--room", help="有团队计划时指定原 CAT 房间")
    accept.add_argument("--read-to", type=int, help="本人在原房读到的消息序号")
    accept.add_argument(
        "--carry",
        action="append",
        default=[],
        help="仍在等待的责任与接续原件，格式为 HOME/TASK=原件位置",
    )
    accept.add_argument("--cat-url", default="http://127.0.0.1:8870")
    accept.add_argument("--cleanup-inputs", action="store_true", help="按依赖核对已办输入，默认已执行")
    accept.add_argument("--preserved-ref", help="另指定输入保全位置，默认沿用验收成果")


def execute_task(args, installation: Path) -> dict:
    """Only an explicit acceptance needs the legacy team protocol."""
    if args.task_command == 'assets':
        from paos_task_assets import assets
        return assets(installation, args)
    if args.task_command == 'digest':
        from paos_task_digest import digest
        return digest(installation, args)
    if args.task_command == 'activity':
        from paos_activity import summary
        return summary(installation, args.project, compact=args.summary)
    confirms = (args.task_command == 'new' or
                (args.task_command == 'update' and args.focus) or
                (args.task_command == 'log' and args.task and args.next is not None))
    if not confirms:
        return _execute(args, installation)
    from paos_activity import focus_ticket, focus_saved
    ticket = focus_ticket(installation)
    result = _execute(args, installation)
    focus_saved(ticket, result)
    return result


def _execute(args, installation):
    if hasattr(args, 'journal'):
        return args.journal(installation, args)
    if args.task_command == 'accept':
        from paos_cli_identity import _resolve_agent_identity
        from paos_cli_io import RestClient, text_arg
        from paos_team_plan_cli import execute_team_actions
        return execute_team_actions(args, installation, _resolve_agent_identity, RestClient, text_arg)
    from paos_task_links import change_link
    return change_link(installation, args)


def add_journal_commands(group) -> None:
    """给 task 目录补日常动作。读取帮助时不探测任何实际工位。"""
    def verb(name, help_text, action):
        cmd = group.add_parser(name, help=help_text)
        cmd.set_defaults(journal=action)
        cmd.add_argument("home", nargs="?" if name == "week" else None, help="本人工号或工位号")
        return cmd

    new = verb("new", "明确要另开一项时才用，沿本人工位分配 T1、T2", start)
    new.add_argument("--title", required=True)
    new.add_argument("--next", required=True)
    new.add_argument("--quote", default="", help="直接写原话，或用 - 读标准输入。@文件会按字面记录")
    new.add_argument("--note", help="多人合稿时给已有 Markdown 地址，个人工作用本人任务正文")
    new.add_argument("--present", default="", help="作品入口，与 task update 共用")
    log = verb("log", "沿原任务记下原话和处理，已归位的来信顺手收起", record)
    log.add_argument("task", nargs="?", help="省略时用本人当前任务")
    log.add_argument("--body", default="", help="写下处理结果。多行用 - 读标准输入，@文件会按字面记录")
    log.add_argument("--quote", default="", help="原话或信件摘录。--quote 和 --body 只可有一项用 - 读标准输入")
    log.add_argument("--via", default="原会话", help="标明原话出处，例如用户原话或画板批注")
    log.add_argument("--id", default="", help="沿用同一笔记录的块号")
    log.add_argument("--mail", help="原信编号，默认引用正文。归位成功才会收信")
    log.add_argument("--next", help="更新本项下一步")
    log.add_argument("--to", action="append", default=[], help="只提醒能读同一原稿的同事，可重复")
    log.add_argument("--now", action="store_true", help="沿已登记会话直接提醒")
    view = verb("resume", "从原件看本项分工、下一步和最近两次转折", resume)
    view.add_argument("task", nargs="?")
    view.add_argument("--at", default="", help="原稿的 #^块号或完整块地址")
    report = verb("friction", "留下一个真实例子，不自动开工作单", friction)
    report.add_argument("--body", required=True)
    verb("week", "按周读汇总在同一份稿里的问题", friction)


def _text(value: str) -> str:
    """只在用户明确指定 - 时读标准输入。"""
    return sys.stdin.buffer.read().decode("utf-8-sig").replace("\r\n","\n").strip() if value=="-" else value.strip()


def _home(installation: Path, ident: str) -> dict:
    """按本次安装解析工号，沿用原登记。"""
    from paos_attention_home import resolve_home_by_registry
    return resolve_home_by_registry(ident, installation_file=str(installation))


def _selected(home: dict, task_id: str | None) -> dict:
    """只用已写明的任务或焦点，不能拿最近改动的一项冒充当前任务。"""
    from paos_todo_format import read_todo
    doc = read_todo(Path(home["home_path"]) / "TODO.md")
    if not task_id:
        ids = [r[5:] for r in doc["current"]["context_refs"] if r.startswith("task:")]
        if len(ids) != 1:
            raise ValueError("请给出要接续的任务号，或用 task update --focus 选一项")
        task_id = ids[0]
    for task in doc["tasks"]:
        if task["id"] == task_id:
            return task
    raise ValueError(f"本人没有任务 {task_id}")


def start(installation: Path, args: Namespace) -> dict:
    """人选与作品由作者决定。无需先建共用稿、工单或讨论房。"""
    from paos_todo import new_task
    home = _home(installation, args.home)
    parts = []
    if args.note:
        path = (Path(home.get("project_root") or home["home_path"]) / args.note).resolve()
        if path.suffix.lower() != ".md" or not path.is_file():
            raise ValueError(f"请指定能共同编辑的 Markdown 原稿 · {path}")
        parts.append(f"[意图稿](<{path.as_posix()}>)")
    if args.quote:
        parts.append(quote_lines(_text(args.quote)))
    return new_task(home, args.title, args.next, body="\n\n".join(parts), present=args.present)


def resume(installation: Path, args: Namespace) -> dict:
    """保留原稿和分工的入口，快速阅读时只带回近期经过。"""
    home = _home(installation, args.home)
    task = _selected(home, args.task)
    note = note_of(home, task)
    body = task["body"] if note == Path(home["home_path"])/"TODO.md" else note.read_text("utf-8-sig")
    anchor = args.at.rsplit("#", 1)[-1].removeprefix("^")
    return dict(ok=True, home=home["home_id"], task_id=task["id"], title=task["title"],
                plan=task["plan"], waiting=task["waiting"], present=task["present"],
                relations=[r for r in task["source_refs"] if r.startswith(("assign:","wait-for:","cat-role:"))],
                note=note.as_posix(), text=latest(body, at=anchor))


def _letter(installation: Path, home: dict, mid: str, excerpt: str) -> tuple[str,str]:
    """通过原收件入口取正文，保留作者原话。读到了才标为已读。"""
    import paos_inbox
    from paos_input_cleanup import _mail_source
    from paos_attention_service import mark_input_read
    from paos_mail import _validate_message_id
    _validate_message_id(mid)
    meta,notice = _mail_source(home, mid, installation)
    raw = paos_inbox.text(Path(home["home_path"])/"mailbox"/(mid+".md"))
    _,boundary,content = raw.replace("\r\n","\n").partition("\n---\n")
    title,_,text = content.lstrip().partition("\n")
    if not boundary or not title.startswith("# "):
        raise ValueError("请直接阅读这封信，暂时无法分开信头和正文")
    original = text.strip() or title[2:]
    if excerpt and excerpt not in original:
        raise ValueError("摘录没有出现在这封信里，保留原信。可省略 --quote 直接接入正文")
    if not notice["read"]:
        mark_input_read(home_ref=home, notice_id=notice["notice_id"])
    return meta["sender_id"]+" 来信", excerpt or original


def _mail_id(author: str, mid: str) -> str:
    """生成可直接由 Obsidian 识别的块号。相同信件在同一收件人处只有一个地址。"""
    if all(v.isascii() and v.replace("-","").isalnum() for v in (author,mid)):
        return f"m-{author}-{mid}"
    return "x-"+author.encode().hex()+"-"+mid.encode().hex()


def record(installation: Path, args: Namespace) -> dict:
    """原件优先。上次写完稿子后中断，重入只补收信，不再改后来写下的打算。"""
    from paos_todo import add_turn
    from paos_input_cleanup import delete_input, read_deleted
    home = _home(installation, args.home)
    base = Path(home["home_path"])
    owner = home["home_id"]
    task = _selected(home, args.task)
    note = note_of(home, task)
    personal = note == base / "TODO.md"
    if not personal and (note.suffix.lower() != ".md" or not note.is_file()):
        raise ValueError(f"无法追加到原稿 · {note}")
    if args.mail and args.id:
        raise ValueError("来信用原信编号定位，省略 --id 即可")
    if args.body == args.quote == "-":
        raise ValueError("标准输入只对应一段文字")
    key = _mail_id(owner, args.mail) if args.mail else args.id or uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9-]+", key):
        raise ValueError("Obsidian 块号使用英文字母、数字和短横线")
    ref = f"{note.as_posix()}#^{key}"
    existing = task["body"] if personal else note.read_text(encoding="utf-8-sig")
    written = False
    if "^"+key not in existing.splitlines():
        via,quote,body = args.via,_text(args.quote),_text(args.body)
        if args.mail:
            prior = read_deleted(base,"mail",args.mail,owner)
            if prior:
                return dict(ok=True, replayed=True, location=prior["preserved_ref"], mail=prior["disposition"])
            via,quote = _letter(installation,home,args.mail,quote)
        if not body and not quote:
            raise ValueError("写下这次的原话或处理")
        block = paragraph(owner,via,quote,body,key,personal=personal)
        written = add_turn(home,task["id"],note=note,key=key,block=block,plan=args.next)
    result = dict(ok=True,home=owner,task_id=task["id"],location=ref,replayed=not written)
    if args.mail:
        try:
            receipt = delete_input(home, message_id=args.mail, disposition="transferred",
                                   preserved_ref=ref, installation_file=installation)
        except (ValueError,OSError) as problem:
            raise ValueError(f"原稿已保存在 {ref}，原信仍需收尾 · {problem}") from problem
        result["mail"]=receipt["state"]
        if receipt["state"] != "deleted":
            return {**result, "ok":False, "error":receipt.get("error") or "原信仍需收尾"}
    if args.to:
        from paos_agent_activation import send_pointer
        result["alerts"] = {who:send_pointer(installation,who,key,None,
                             location=ref,immediate=args.now)["state"] for who in dict.fromkeys(args.to)}
    return result


def friction(installation: Path, args: Namespace) -> dict:
    """只追加到安装级同一份摩擦表，既有手写段落保留原位。"""
    from paos_installation import effective_system_root, load_installation_descriptor
    from paos_installation import posix_windows_drive_locator

    config = load_installation_descriptor(installation)
    # 新安装可先共用 System 的表。以后指定协调人也沿原件继续写，避免分成两份。
    note = effective_system_root(config) / "FRICTIONS.md"
    if config.get("rooter_home") and not note.exists():
        note = Path(posix_windows_drive_locator(config["rooter_home"])) / "FRICTIONS.md"
    if args.task_command == "friction":
        text = _text(args.body)
        if not text:
            raise ValueError("请写下遇到的问题")
        append(note, f"\n## {stamp()} · {args.home}\n\n{quote_lines(text)}")
        return dict(ok=True,note=note.as_posix())
    today = date.today()
    days = {(today - timedelta(days=n)).isoformat() for n in range(today.weekday() + 1)}
    body = note.read_text("utf-8-sig") if note.is_file() else ""
    # 手写标题常被其他笔记引用，日期也可写在首段开头。正文提及的其他日期不参与分组。
    heading_date = re.compile(r"\d{4}-\d\d-\d\d(?!\d)")
    rows = []
    for section in re.findall(r"^## .*?(?=^## |\Z)", body, re.M | re.S):
        title, _, text = section[3:].partition("\n")
        day = heading_date.match(title) or heading_date.match(text.lstrip())
        if day and day[0] in days:
            rows.append(section)
    return dict(ok=True, note=note.as_posix(), text="\n".join(rows), count=len(rows))
