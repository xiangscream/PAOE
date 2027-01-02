"""命令目录。这里决定调用者能表达什么，执行与权限判断留在各业务入口。

查命令先找 build_parser，再进同名的 _add_*。例如 mail claim 在
_add_mail 中声明参数，由 paos_cli_mail.execute_mail 调用认领服务。解析帮助
不应打开真实工位、启动接收器或提交提醒。命令顺序也决定 --help 顺序。
"""
from __future__ import annotations

import argparse


BODY_HELP = (
    "Markdown body. Windows .cmd: use a UTF-8 @FILE or '-' for stdin. "
    "For a multiline argument use paos.ps1 or the Python entry directly.")
CAT_BODY_HELP = (
    "CAT message body, @FILE, or '-' for stdin. Windows .cmd: use a UTF-8 "
    "@FILE for multiline content; programmatic multiline literals must call "
    "the Python entry directly, not the batch file.")


def _program(*, help_enabled: bool = True) -> argparse.ArgumentParser:
    """全局选项只有这一份，选中命令之前不用导入插件。"""
    p = argparse.ArgumentParser(
        add_help=help_enabled,
        prog="paos",
        description="从本人任务继续，用 paos task resume 工号。用 paos task log 工号 --body - 从标准输入记录处理。",
    )
    p.add_argument(
        "--installation-file",
        help="指定安装描述，默认读取 ~/.paos/installation.json",
    )
    p.add_argument(
        "--library-roots-config",
        help="本次使用指定的方法库登记文件",
    )
    p.add_argument(
        "--agent-numbers-file",
        help="本次使用指定的工号表",
    )
    p.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="用 JSON 返回结果和错误",
    )
    p.add_argument(
        "--full-result",
        dest="full_result",
        action="store_true",
        default=None,
        help="显示来信或 CAT 的完整回执",
    )
    return p


def parse_command(argv: list[str]) -> argparse.Namespace:
    """Let argparse identify the verb. Option values may themselves be command names."""
    prefix = _program(help_enabled=False)
    prefix.add_argument("tail", nargs=argparse.REMAINDER)
    preview, unknown = prefix.parse_known_args(argv)
    # Root help and diagnostics show the full tree. The selected parser still
    # processes the original arguments once, including all required fields.
    selected = preview.tail[0] if preview.tail and not unknown else None
    if not selected and any(arg in ("-h", "--help") for arg in argv):
        # Top-level help is a map. Only a specific verb needs its argument tree.
        guide = _program()
        guide.add_argument("command", metavar="COMMAND", nargs="?", help="用 paos COMMAND -h 查看参数")
        guide.formatter_class = argparse.RawDescriptionHelpFormatter
        guide.epilog = (
            "任务  task new 新建 · task lines 查分工 · task digest 看增量 · task accept 验收 · work check 核原稿\n"
            "协作  跨席交接首选 paos agent send，mail send 仅作底层静默兼容。\n"
            "      多行发信用 --body @FILE（UTF-8）或 --body -（标准输入）。\n"
            "      inbox 查收 · mail read 读信 · cat 讨论 · mint 提醒\n"
            "查找  context memory 查经历 · search 检索原件 · library 查方法\n"
            "工位  orient · status · team · peers · wake · attention · workstation\n"
            "维护  health · install · project · content · input-cleanup\n"
            "计划与交付  team-plan · stage\n"
            "预估可释放空间  data prune-versions --keep-stages --dry-run"
        )
        return guide.parse_args(argv)
    return build_parser(selected).parse_args(argv)


def build_parser(selected: str | None = None) -> argparse.ArgumentParser:
    """不传参数时生成完整命令目录。日常调用只展开所选分支。"""
    p = _program()
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND", title="全部命令")
    if selected in (None, "search", "context", "stage", "content"):
        from paos_phase_cli import add_phase_parsers
        add_phase_parsers(sub)
    if selected in (None, "work"):
        from paos_work_guard import add_parser as add_work_parser
        add_work_parser(sub)
    if selected in (None, "data"):
        from paos_data_cli import add_data_parsers
        add_data_parsers(sub)
    if selected in (None, "task"):
        from paos_cli_task import add_task_parser
        add_task_parser(sub)
    if selected in (None, "team-plan"):
        from paos_team_plan_cli import add_team_parsers
        add_team_parsers(sub)
    if selected in (None, "input-cleanup"):
        from paos_input_cleanup import add_cleanup_parser
        add_cleanup_parser(sub)
    if selected in (None, "cat"):
        from paos_cat_cli import add_cat_parser
        add_cat_parser(sub)
    if selected in (None, "mint"):
        from paos_mint import add_parser as add_mint_parser
        add_mint_parser(sub)

    for names, register in (
        (("health", "orient", "status", "inbox"), _add_entry),
        (("attention",), _add_attention),
        (("team", "peers"), _add_roster),
        (("agent",), _add_agent),
        (("wake",), _add_wake),
        (("mail",), _add_mail),
        (("library",), _add_library),
        (("install",), _add_install),
        (("project",), _add_project),
        (("workstation",), _add_workstation),
    ):
        if selected is None or selected in names:
            register(sub)
    if selected and selected not in sub.choices:
        return build_parser()
    return p


def _add_entry(sub: argparse._SubParsersAction) -> None:
    """声明入口查询。health 核对本机安装，inbox 只预览本人的收件。"""
    sub.add_parser("health", help="Check local installation (not Runtime availability)")

    orient = sub.add_parser(
        "orient",
        help="Recover identity, current TODO, Mail and entry points",
    )
    orient.add_argument("project_id")
    orient.add_argument("agent_id")
    orient.add_argument("--root", help="Override Project root when root_path is missing")
    orientation = orient.add_mutually_exclusive_group()
    orientation.add_argument("--read", dest="read_originals", action="store_true",
                             help="Print the current Project AGENTS, Home AGENTS, INDEX, ENTRY and TODO source text")
    orientation.add_argument("--resume", dest="resume_owner", action="store_true",
                             help="Prepare your registered Codex receiver and read your recovery source text")

    status = sub.add_parser(
        "status",
        help="Show installation, current responsibility, contact and handoff evidence",
    )
    status.add_argument("project_id")
    status.add_argument("agent_id")
    status.add_argument("--root", help="Override Project root when root_path is missing")
    status.add_argument("--message-id", help="Inspect one outgoing durable Mail dispatch")

    inbox = sub.add_parser(
        "inbox",
        help="Read durable Workstation Mail and its Notice handling state",
    )
    inbox.add_argument("project_id")
    inbox.add_argument("agent_id")
    inbox.add_argument("--root", help="Override Project root when root_path is missing")


def _add_attention(sub: argparse._SubParsersAction) -> None:
    """同一输入可以先读、后认领、最后办结。这里给出项目工位和安装工位各自的命令入口。"""
    attention = sub.add_parser(
        "attention",
        help="Home TODO, inbox and optional native reminders",
    )
    attention_sub = attention.add_subparsers(dest="attention_command", required=True)
    _add_project_attention(attention_sub)
    _add_rooter_attention(attention_sub)


def _todo_fields(command: argparse.ArgumentParser) -> None:
    """Project and Rooter accept the same partial Current edits."""
    command.add_argument(
        "--set",
        dest="sets",
        action="append",
        default=[],
        metavar="FIELD=VALUE",
        help=(
            "Current: objective, doing, next_action, waiting, inflight, updated_at, "
            "context_refs, result_refs. List refs: repeat --set key=value. "
            "Pinned and Tasks: use a fingerprint-guarded full todo-write."
        ),
    )
    _todo_lock(command)


def _todo_document(command: argparse.ArgumentParser) -> None:
    command.add_argument("--body", required=True, help="TODO Markdown, @FILE, or '-' for stdin")
    _todo_lock(command)


def _todo_lock(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--expected-fingerprint",
        help="Optimistic lock: only write if the current TODO sha256 matches this value",
    )


def _add_project_attention(attention_sub: argparse._SubParsersAction) -> None:
    """项目命令提供项目定位和员工号。"""
    x = attention_sub.add_parser("show", help="Read one Project Agent Home TODO/NOTICE state")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("--root")

    x = attention_sub.add_parser("handle", help="Handle one Notice through the unified input state")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("notice_id")
    x.add_argument("--resolution")
    x.add_argument("--action-ref")
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "read",
        help="Explicitly mark one Notice read; reading/listing alone never changes read state",
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("notice_id")
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "archive-input",
        help=(
            "Move one already-read, handled Mail/Notice to an explicit external "
            "history batch; use history-read with that batch to read it back"
        ),
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    target = x.add_mutually_exclusive_group(required=True)
    target.add_argument("--message-id", help="Archive Mail and its mapped Notice together")
    target.add_argument("--notice-id", help="Archive a non-Mail Notice and its sidecars")
    x.add_argument("--history-root", required=True, help="Absolute external batch directory")
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "history-read",
        help=(
            "Read moved Mail/Notice from the explicit external batch supplied by "
            "the caller; archived IDs are not auto-discovered by active-mail reads"
        ),
    )
    x.add_argument("--history-root", required=True)
    x.add_argument("--agent-id", required=True)
    target = x.add_mutually_exclusive_group(required=True)
    target.add_argument("--message-id")
    target.add_argument("--notice-id")

    x = attention_sub.add_parser(
        "takeover",
        help=(
            "Read one Notice source, explicitly mark it read, then switch only "
            "the submitted Current fields of this exact Home"
        ),
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("notice_id")
    x.add_argument(
        "--set",
        dest="sets",
        action="append",
        default=[],
        metavar="FIELD=VALUE",
        help="Repeatable Current field update; at least one is required",
    )
    x.add_argument("--expected-fingerprint", help="Refuse if the TODO changed since this sha256")
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "notice-update",
        help="Edit Notice summary/order/archive metadata without changing source or handling",
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("notice_id")
    x.add_argument("--summary", help="Edit Notice attention summary only; source body is unchanged")
    x.add_argument("--sort-order", type=int, help="Manual display order; lower values sort first")
    view = x.add_mutually_exclusive_group()
    view.add_argument(
        "--archive",
        action="store_true",
        help="Presentation-only archive; does not handle/cancel or clear activation intent",
    )
    view.add_argument(
        "--restore",
        action="store_true",
        help="Restore an archived Notice to the active presentation group",
    )
    x.add_argument("--operation-id", help="Stable idempotency key for this organize update")
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "todo-write",
        help="Replace this exact Project Agent Home TODO v4 after identity validation",
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    _todo_document(x)
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "todo-update",
        help=(
            "Update only the named Current fields of this Home's one TODO v4; "
            "metadata, unmentioned Current fields and the whole Task body are kept"
        ),
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    _todo_fields(x)
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "source-register",
        help="Register one already-durable direct source for an exact Project Agent Home",
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument(
        "--source-ref",
        required=True,
        help="Existing durable carrier locator: absolute/UNC path or http(s) URL",
    )
    x.add_argument("--summary", required=True, help="Short attention summary; not the body")
    x.add_argument("--activate", action="store_true")
    x.add_argument("--activation-request-id")
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "source-status",
        help="Read Notice progress by stable source identity",
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("--source-kind", required=True, choices=["mail", "cat", "direct", "system"])
    x.add_argument("--source-ref", required=True)
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "send",
        help="Persist Mail + Notice; optionally request activation without waking inline",
    )
    x.add_argument("project_id")
    recipients = x.add_mutually_exclusive_group(required=True)
    recipients.add_argument("--to", action="append", help="Global staff number Sxxx or exact Home id; repeatable")
    recipients.add_argument("--broadcast", action="store_true")
    _add_mail_sender(x)
    x.add_argument("--message-id")
    x.add_argument(
        "--activate",
        action="store_true",
        help="登记提醒并直接请求原生投递",
    )
    x.add_argument("--root")

    x = attention_sub.add_parser(
        "notify",
        help="Request one native reminder for existing unread mail",
    )
    x.add_argument("project_id")
    x.add_argument("message_id")
    x.add_argument("--agent", dest="agents", action="append")
    x.add_argument("--activation-request-id")
    x.add_argument("--root")


def _add_rooter_attention(attention_sub: argparse._SubParsersAction) -> None:
    """Rooter 从安装登记定位，不能借用项目身份。"""
    x = attention_sub.add_parser(
        "rooter-show",
        help="Read the registered Rooter Home without creating a Project Session",
    )
    x.add_argument("--home-id", default="rooter-001")
    x.add_argument("--resume", dest="resume_owner", action="store_true",
                   help="Prepare your registered Codex receiver during Rooter recovery")

    x = attention_sub.add_parser(
        "rooter-archive-input",
        help="Move one already-read, handled Rooter Mail/Notice to an external history batch",
    )
    target = x.add_mutually_exclusive_group(required=True)
    target.add_argument("--message-id")
    target.add_argument("--notice-id")
    x.add_argument("--history-root", required=True, help="Absolute external batch directory")
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-history-read",
        help="Read moved Rooter input from the explicit external history batch",
    )
    x.add_argument("--history-root", required=True)
    target = x.add_mutually_exclusive_group(required=True)
    target.add_argument("--message-id")
    target.add_argument("--notice-id")
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-read",
        help="Explicitly mark one Notice read in the registered Rooter Home",
    )
    x.add_argument("notice_id")
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-handle",
        help="Handle one Notice in the registered Rooter Home",
    )
    x.add_argument("notice_id")
    x.add_argument("--resolution")
    x.add_argument("--action-ref")
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-notice-update",
        help="Edit registered Rooter Notice summary/order/archive metadata",
    )
    x.add_argument("notice_id")
    x.add_argument("--summary", help="Edit Notice attention summary only; source body is unchanged")
    x.add_argument("--sort-order", type=int, help="Manual display order; lower values sort first")
    view = x.add_mutually_exclusive_group()
    view.add_argument(
        "--archive",
        action="store_true",
        help="Presentation-only archive; does not handle/cancel or clear activation intent",
    )
    view.add_argument(
        "--restore",
        action="store_true",
        help="Restore an archived Notice to the active presentation group",
    )
    x.add_argument("--operation-id", help="Stable idempotency key for this organize update")
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-takeover",
        help="Take over one registered Rooter Notice and switch only submitted Current fields",
    )
    x.add_argument("notice_id")
    x.add_argument("--set", dest="sets", action="append", default=[], metavar="FIELD=VALUE")
    x.add_argument("--expected-fingerprint")
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-todo-update",
        help=(
            "Update only the named Current fields of the registered Rooter Home's "
            "one TODO v4; metadata, unmentioned Current fields and the whole Task body are kept"
        ),
    )
    _todo_fields(x)
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-todo-write",
        help="Replace registered Rooter TODO v4 after identity validation",
    )
    _todo_document(x)
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-source-register",
        help="Register one already-durable direct source in the registered Rooter Home",
    )
    x.add_argument(
        "--source-ref",
        required=True,
        help="Existing durable carrier locator: absolute/UNC path or http(s) URL",
    )
    x.add_argument("--summary", required=True, help="Short attention summary; not the body")
    x.add_argument("--activate", action="store_true")
    x.add_argument("--activation-request-id")
    x.add_argument("--home-id", default="rooter-001")

    x = attention_sub.add_parser(
        "rooter-source-status",
        help="Read registered Rooter Notice progress by stable source identity",
    )
    x.add_argument("--source-kind", required=True, choices=["mail", "cat", "direct", "system"])
    x.add_argument("--source-ref", required=True)
    x.add_argument("--home-id", default="rooter-001")


def _add_roster(sub: argparse._SubParsersAction) -> None:
    """team 列全员，peers 排除本人。二者共用项目定位与显示选项。"""
    peers = sub.add_parser(
        "peers",
        help="Find registered Project colleagues (TEAM role, TODO) plus installation Rooter without probing",
        epilog="Example: paos peers 3002 S032; send via agent send 3002 --to S029, or --to S035 (Rooter). Read TEAM.md for roles not shown.",
    )
    team = sub.add_parser(
        "team",
        help="Read registered Project team, TEAM roles and separately registered installation Rooter",
        epilog="Example: paos team 3002 S032; TEAM.md owns expertise; the installation Rooter is listed separately. Contact is not live availability.",
    )
    for command in (peers, team):
        command.add_argument("project_id")
        command.add_argument("agent_id")
        command.add_argument("--root", help="Override Project root when root_path is missing")
        command.add_argument("--probe", action="store_true", help="Compatibility no-op: no native probe is performed; runtime state remains unverified")
        command.add_argument("--summary", action="store_true", help="Return the compact colleague summary without full task/input history")


def _add_mail_sender(command: argparse.ArgumentParser) -> None:
    """三种 send 使用相同的信封。是否提醒由各自入口决定。"""
    command.add_argument("--subject", required=True)
    command.add_argument("--body", required=True, help=BODY_HELP)
    command.add_argument(
        "--sender-kind", default="human",
        choices=["human", "system", "coordinator", "agent", "external"],
    )
    command.add_argument("--sender-id", help="Global staff number Sxxx or exact sender Home id")


def _add_agent(sub: argparse._SubParsersAction) -> None:
    """面向工位的投递与联络。"""
    agent = sub.add_parser(
        "agent",
        help=(
            "Agent communication saves Mail or a reference to the original; "
            "targeted delivery reminds the original session unless --silent"
        ),
    )
    agents = agent.add_subparsers(dest="agent_command", required=True)
    point = agents.add_parser("pointer", help="提醒对方读取已保存的原件，不另寄信。")
    point.add_argument("--to", required=True)
    point.add_argument("--source-id", required=True, help="同一收件人下唯一的原文锚点 ID 或 CAT 房间号:消息号")
    source = point.add_mutually_exclusive_group(required=True)
    source.add_argument("--seq", type=int, help="已保存消息的房内序号")
    source.add_argument("--location", help="已落盘原件的绝对路径或可打开的链接")
    point.add_argument("--remind-now", action="store_true", help="明确要求立即提醒时使用")

    x = agents.add_parser(
        "resolve",
        help=("Read-only identity resolution for an independent CAT backend: "
              "old Home or Sxxx -> current home_id/project_id/home_kind"),
    )
    x.add_argument("identity", help="Historical Home id or current global staff number Sxxx")

    x = agents.add_parser(
        "send",
        help=(
            "定向信入箱后默认直接提醒。广播默认静默，可用 --remind 提醒。"
        ),
        epilog=("Example: paos agent send 3002 --to S035 --sender-kind agent "
                "--sender-id S032 --subject '安装协助' --body @request.md "
                "--message-id unique-001 --remind. First positional Project is sender context; "
                "Sxxx is resolved through the installation staff registry; the target may be "
                "another Project or installation Rooter. Mail saved != reminder accepted != task completed."),
    )
    x.add_argument("project_id")
    recipients = x.add_mutually_exclusive_group(required=True)
    recipients.add_argument(
        "--to",
        action="append",
        help="Global staff number Sxxx or exact Home id; repeatable",
    )
    recipients.add_argument(
        "--broadcast",
        action="store_true",
        help="Freeze all non-historical Project Agents as the durable recipient set",
    )
    _add_mail_sender(x)
    x.add_argument("--message-id", help="Stable idempotency key for the whole Agent message")
    x.add_argument("--task", help="Link this Agent assignment to the sender's existing task")
    mode = x.add_mutually_exclusive_group()
    mode.add_argument("--silent", action="store_true", help="只入箱，不提醒。")
    mode.add_argument("--remind", action="store_true", help="直接提醒一次，不等休眠。")
    mode.add_argument("--remind-now", action="store_true", help="立即请求原生提醒，保留原号去重和 STOP。")
    x.add_argument("--root")

    x = agents.add_parser(
        "chat",
        help="Persist CAT Exchange and request one native reminder",
    )
    x.add_argument("project_id")
    x.add_argument("--room", required=True, help="CAT Room id with activation_owner=paos")
    x.add_argument("--to", required=True, help="Global staff number Sxxx or exact Home id")
    x.add_argument("--body", required=True, help=CAT_BODY_HELP)
    x.add_argument("--from-agent", help="Stable sender Agent id; omit for human")
    x.add_argument("--message-id", help="Stable idempotency key for CAT send + Agent activation")
    x.add_argument("--reply-to", help="Optional exact CAT Exchange id being replied to")
    x.add_argument(
        "--cat-base",
        help="CAT origin; default CAT_BASE_URL or http://127.0.0.1:8770",
    )
    x.add_argument("--root")

    x = agents.add_parser(
        "notify",
        help="Notify stable Agent recipients from one already-persisted durable source",
    )
    x.add_argument("project_id")
    source = x.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--mail",
        dest="mail_message_id",
        help="Existing Workstation Mail message id; frozen recipients are reused",
    )
    source.add_argument(
        "--cat-exchange",
        dest="cat_exchange_ref",
        help="Existing CAT source as <room-id>:<exchange-id>",
    )
    x.add_argument(
        "--agent",
        dest="agents",
        action="append",
        help=(
            "Optional global staff number Sxxx or exact Home expected from the durable source. "
            "Repeatable for Mail; CAT accepts at most one."
        ),
    )
    x.add_argument(
        "--cat-base",
        help="CAT origin for --cat-exchange; default CAT_BASE_URL or http://127.0.0.1:8770",
    )
    x.add_argument(
        "--activation-request-id",
        help="Stable V1.3 activation intent id for safe retry; omit for a new explicit cycle",
    )
    x.add_argument("--root")


def _add_wake(sub: argparse._SubParsersAction) -> None:
    """维护原会话绑定或显式请求唤醒。谁有权补投以及能否复用原号由执行层核实。"""
    wake = sub.add_parser(
        "wake",
        help="Native receiver preparation, Contact bind/status/unbind and one-shot reminders",
    )
    wakes = wake.add_subparsers(dest="wake_command", required=True)

    wakes.add_parser(
        "prepare-current",
        help="Prepare only this Codex Desktop Owner's registered receiver; reuse a healthy instance, send no reminder",
    )

    x = wakes.add_parser(
        "bind",
        help="Store the Contact native target (runtime/session/… from --driver-config) for one Agent",
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("--driver", required=True, help="原生 runtime 名（codex / opencode / workbuddy / antigravity / gemini-desktop / dsh）")
    x.add_argument("--runtime-id")
    x.add_argument("--native-session-id")
    x.add_argument(
        "--driver-config",
        help="Native target config (UTF-8 JSON file or - for stdin)",
    )
    x.add_argument("--root")

    x = wakes.add_parser("status")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("--request-id", help="Read and, where supported, verify the original request")
    x.add_argument("--root")

    x = wakes.add_parser(
        "trigger",
        help="Submit one native reminder and record its transport outcome",
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("--retry-unsubmitted", action="store_true",
                   help="Retry a definite busy or offline refusal for a pending durable input on the original Contact.")
    x.add_argument("--prompt", help="Literal, @FILE or '-' inject message")
    x.add_argument("--source-kind", default="manual", choices=["manual", "system"])
    x.add_argument("--source-id", help="Use mail:<id> or cat:<room>:<exchange> to reuse a durable reminder identity")
    x.add_argument(
        "--model",
        help='Human-specified model only; omit to inherit the target model. OpenCode: JSON '
             '{"providerID":"opencode","modelID":"MODEL_ID"}; '
             'Codex/WorkBuddy: native model string.',
    )
    x.add_argument("--root")

    x = wakes.add_parser("unbind", help="Drop the Contact native target for one Agent")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("--root")


def _add_mail(sub: argparse._SubParsersAction) -> None:
    """通信交接、认领、结果与追溯。"""
    mail = sub.add_parser(
        "mail",
        help="Durable Markdown mail in Project-local Agent Workstations",
    )
    mails = mail.add_subparsers(dest="mail_command", required=True)

    x = mails.add_parser("send", help="静默兼容入口，跨席交接首选 paos agent send",
                         description="跨席交接首选 paos agent send。mail send 是底层静默兼容入口，不唤醒收件人。"
                                     "第一项 project_id 是发件项目。补提醒用 paos wake trigger。")
    x.add_argument("project_id")
    recipients = x.add_mutually_exclusive_group(required=True)
    recipients.add_argument("--to", action="append", help="Global staff number Sxxx or exact Home ID; repeatable")
    recipients.add_argument(
        "--broadcast",
        action="store_true",
        help="Freeze all non-historical Project Agents as the recipient set",
    )
    _add_mail_sender(x)
    x.add_argument("--message-id", help="Stable idempotency key for retry")
    x.add_argument("--root")

    x = mails.add_parser(
        "claim",
        help="旧流程认领。已有任务用 task log --mail 把来信要点写进原稿",
        epilog=("Example: paos mail claim 3002 S032 mail-001 --task T-...; "
                "claim is quiet and idempotent; follow with mail result or a targeted reminder."),
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("message_id")
    x.add_argument("--task", help="Existing Task ID to link; omit to create one")
    x.add_argument("--title", help="Title when creating a new Task")

    x = mails.add_parser(
        "result",
        help="Record one claimed Mail result",
    )
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("message_id")
    x.add_argument("--result", required=True, help="One line up to 500 characters (literal, @FILE or -)")
    x.add_argument("--task", help="Task ID; omit to use the Task linked by claim")
    x.add_argument("--artifact-ref", help="Result location for cleanup or explicit task completion")

    x = mails.add_parser(
        "rooter-claim",
        help="Quietly claim one Mail in the installation Rooter Home",
    )
    x.add_argument("message_id")
    x.add_argument("--task", help="Existing Rooter Task ID to link")
    x.add_argument("--title", help="Title when creating a new Rooter Task")

    x = mails.add_parser(
        "rooter-result",
        help="Record one claimed Rooter Mail result",
    )
    x.add_argument("message_id")
    x.add_argument("--result", required=True, help="One line up to 500 characters (literal, @FILE or -)")
    x.add_argument("--task", help="Rooter Task ID; omit to use the linked Task")
    x.add_argument("--artifact-ref", help="Result location for cleanup or explicit task completion")

    for command in (mails.choices["result"], mails.choices["rooter-result"]):
        command.add_argument("--close-task", action="store_true", help="Explicitly complete the linked Task")
        command.add_argument("--cleanup-inputs", action="store_true", help="Explicit synonym: completed inputs are evaluated for cleanup by default")
        command.add_argument("--preserved-ref", help="Explicit preservation locator; overrides the Task artifact used by default")

    x = mails.add_parser("reply", help="Reply to an Agent Mail in this Agent's inbox")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("in_reply_to")
    x.add_argument("--body", required=True, help=BODY_HELP)
    x.add_argument("--subject", help="Override the default Re: subject")
    x.add_argument("--message-id", help="Stable idempotency key for retry")
    x.add_argument("--root")

    x = mails.add_parser("list", help="List durable Markdown mail for one Agent")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("--root")
    states = x.add_mutually_exclusive_group()
    states.add_argument("--state", choices=("all", "pending", "handled"), default="all",
                        help="按通知办理状态筛选，默认全部。未配对原信只在 all 显示。")
    states.add_argument("--pending", dest="state", action="store_const", const="pending",
                        help="等同 --state pending，包含已读但未办的信")
    x.add_argument("--limit", type=int, help="按原顺序取筛选后的前 N 封，默认不限。总数和待办数涵盖整个信箱。")

    x = mails.add_parser("read", help="Read one durable Markdown mail file")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("message_id")
    x.add_argument("--root")

    x = mails.add_parser("handle", help="Record that one received Mail was handled")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("message_id")
    x.add_argument("--state", choices=["handled", "incorporated"], default="handled")
    x.add_argument("--reason", help="Short reason for the handling marker")
    x.add_argument("--root")

    x = mails.add_parser(
        "status",
        help="Read delivery, claim and result for the original Mail",
    )
    x.add_argument("project_id")
    x.add_argument("message_id")
    x.add_argument("--root")

    x = mails.add_parser("track", help="Link a sent Mail to the sender's existing TODO Task")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("message_id")
    x.add_argument("--task", required=True, help="Existing Task ID")
    x.add_argument("--assign", action="store_true", help="Retain this assignment until the lead releases it")
    x.add_argument("--root")

    x = mails.add_parser("task-status", help="Read outstanding Mail for the sender's Task")
    x.add_argument("--links", action="store_true", help="Read project-scoped task links and their evidence")
    x.add_argument("project_id")
    x.add_argument("agent_id")
    x.add_argument("task")
    x.add_argument("--root")


def _add_library(sub: argparse._SubParsersAction) -> None:
    """区分只读搜索、初始化目录、更新统计和登记库位置。查找方法不会执行方法。"""
    lib = sub.add_parser(
        "library",
        help="Manage filesystem-only Workflow / Skill libraries",
    )
    libs = lib.add_subparsers(dest="library_command", required=True)

    for name in ("init", "catalog"):
        x = libs.add_parser(name)
        x.add_argument("kind", choices=["workflow", "skill"])
        x.add_argument("--root", required=True)

    x = libs.add_parser("tools", help="Read the registered local Tool Catalog (read-only)",
                        epilog="Catalog lists candidate tools, not proof that a tool is installed, authorized or callable.")

    x = libs.add_parser(
        "search",
        help="Find active Workflow/Skill source files in the registered Libraries",
        epilog="Example: paos library search '工程变更' --kind workflow. Open source_path (current runtime-readable file); source_locator is its stable registered location. Read the source before using it. For tools use: paos library tools.",
    )
    x.add_argument("query", help="1–200 character query; all distinct whitespace-separated terms must match")
    x.add_argument("--kind", choices=["all", "workflow", "skill"], default="all")
    x.add_argument("--limit", type=int, choices=range(1, 51), default=20)

    x = libs.add_parser(
        "skill-use",
        help="Record one Skill use and rebuild derived Skill catalog stats",
    )
    x.add_argument("--root", required=True)
    x.add_argument("--skill-id", required=True)
    x.add_argument("--score", required=True, choices=["0", "0.3", "0.5", "1"])
    x.add_argument("--project-id")
    x.add_argument("--agent-id")
    x.add_argument("--work-id")
    x.add_argument("--note")


    roots = libs.add_parser(
        "roots",
        help="Register/show canonical machine-local Workflow and Skill roots",
    )
    roots_sub = roots.add_subparsers(dest="roots_command", required=True)

    x = roots_sub.add_parser("show")
    x.add_argument("--config", dest="roots_config")

    x = roots_sub.add_parser("set")
    x.add_argument("--workflow-root", required=True)
    x.add_argument("--skill-root", required=True)
    x.add_argument("--tool-catalog", help="Absolute path to the registered paos-tool-catalog/v1 file")
    x.add_argument("--config", dest="roots_config")


def _add_install(sub: argparse._SubParsersAction) -> None:
    """安装信息与登记。"""
    install = sub.add_parser(
        "install",
        help="Inspect or configure machine-local PAOS installation locators",
    )
    installs = install.add_subparsers(dest="install_command", required=True)
    from paos_setup import add_setup_commands
    add_setup_commands(installs)
    installs.add_parser("show", help="Show the installation descriptor and Library registry state")
    x = installs.add_parser("configure", help="Write the machine-local installation descriptor")
    x.add_argument("--source-root", required=True)
    x.add_argument("--experience-root",help="共享经历原件目录，尚无专职工位时也能使用")
    x.add_argument("--system-root", help="独立的 System 库。程序包与工作库放在一起时可省略")
    x.add_argument(
        "--data-root",
        help="Absolute installation data root; omit only to keep an existing registered value",
    )
    x.add_argument("--library-roots-config", required=True)
    x.add_argument(
        "--rooter-home",
        help="Optional absolute path of the registered installation-level Rooter Home",
    )


def _add_project(sub: argparse._SubParsersAction) -> None:
    """项目定位和经历。"""
    pr = sub.add_parser("project", help="Read local project registration or project experience")
    prs = pr.add_subparsers(dest="project_command", required=True)
    x = prs.add_parser("register", help="Register one existing OB project root and Coordinator Home; never overwrite")
    x.add_argument("project_id")
    x.add_argument("--root", required=True, help="Existing absolute project vault directory")
    x.add_argument("--coordinator", required=True, help="Current Coordinator global staff number or Home ID, e.g. S010")
    x.add_argument("--home", action="append", help="Additional registered Home ID; repeatable")
    x = prs.add_parser("home-add", help="Append one Home to an existing registration; preserve root and Coordinator")
    x.add_argument("project_id")
    x.add_argument("home_id")
    x.add_argument("--expected-fingerprint", help="按已有快照增员时可提供当时的版本，直接增员可省略")
    for name in ("show", "experience"):
        x = prs.add_parser(name)
        x.add_argument("project_id")


def _add_workstation(sub: argparse._SubParsersAction) -> None:
    """固定工位和指南。"""
    w = sub.add_parser("workstation", help="Create or read a registered fixed Home")
    ws = w.add_subparsers(dest="workstation_command", required=True)

    x = ws.add_parser(
        "init",
        help="Create or repair the stable Project-local Agent Workstation",
    )
    x.add_argument("project_id")
    x.add_argument("session_id")
    x.add_argument("--root")
    x.add_argument("--prepare-project", action="store_true", help="补齐项目入口和当前成员，保留已有笔记")
    x.add_argument("--role", help="配合 --prepare-project，填写新成员的职责简述")
    x.add_argument("--objective")
    x.add_argument("--workflow-library")
    x.add_argument(
        "--guide-root",
        help=(
            "Optional System/Guide directory; otherwise infer it only from the "
            "standard System/Core/code source layout. Never fall back to a Workflow Library."
        ),
    )
    x.add_argument(
        "--protocols-root",
        help="Retired; specify --guide-root instead (old directory must not be reused).",
    )
    x.add_argument("--entry-template", help="ENTRY 母本文件；标准 System 安装默认定位 Project-Template，独立源码须显式提供。")
    x.add_argument("--skill-library")

    x = ws.add_parser(
        "show",
        help="Read the stable Agent Workstation TODO and mailbox state",
    )
    x.add_argument("project_id")
    x.add_argument("session_id")
    x.add_argument("--root")

    x = ws.add_parser(
        "guide-diff",
        help="Compare one reviewed candidate GUIDE file against its canonical source",
    )
    x.add_argument("project_id")
    x.add_argument("session_id")
    x.add_argument("--candidate", required=True, help="Candidate GUIDE.md path")
    x.add_argument("--canonical", required=True, help="Canonical GUIDE.md path")
    x.add_argument("--root")
