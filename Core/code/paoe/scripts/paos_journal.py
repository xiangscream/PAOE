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
    new.add_argument("--quote", default="", help="发起时的原话，多行用 - 从标准输入读")
    new.add_argument("--note", help="多人合稿时给已有 Markdown 地址，个人工作用本人任务正文")
    new.add_argument("--present", default="", help="作品入口，与 task update 共用")
    log = verb("log", "沿原任务记下原话和处理，已归位的来信顺手收起", record)
    log.add_argument("task", nargs="?", help="省略时用本人当前任务")
    log.add_argument("--body", default="", help="这次怎样处理，多行可用 -")
    log.add_argument("--quote", default="", help="原话或所收原信的摘录")
    log.add_argument("--via", default="原会话")
    log.add_argument("--id", default="", help="沿用同一笔记录的块号")
    log.add_argument("--mail", help="原信编号，默认引用正文。归位成功才会收信")
    log.add_argument("--next")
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
    from paos_attention_service import resolve_home_by_registry
    return resolve_home_by_registry(ident, installation_file=str(installation))


def _selected(home: dict, task_id: str | None) -> dict:
    """只用已写明的任务或焦点，不能拿最近改动的一项冒充当前任务。"""
    from paos_todo import read_todo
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
    from paos_guidance import with_guidance_hint
    home = _home(installation, args.home)
    parts = []
    if args.note:
        path = (Path(home.get("project_root") or home["home_path"]) / args.note).resolve()
        if path.suffix.lower() != ".md" or not path.is_file():
            raise ValueError(f"请指定能共同编辑的 Markdown 原稿 · {path}")
        parts.append(f"[意图稿](<{path.as_posix()}>)")
    if args.quote:
        parts.append(quote_lines(_text(args.quote)))
    result = new_task(home, args.title, args.next, body="\n\n".join(parts), present=args.present)
    return with_guidance_hint(result, "claim")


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
    result = dict(ok=True,task_id=task["id"],location=ref,replayed=not written)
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
    from paos_workstation import posix_windows_drive_locator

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
