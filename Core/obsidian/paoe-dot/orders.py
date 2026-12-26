"""云端来信。用 PAOE 的工位地址直接投递，无需单列名单。

云端订单号同时是 Mail 号。入箱后由 Mail 统一安排提醒，桥不跟进业务。
正文只进入原信，不拼入命令、提醒或云端报告。
"""

from http.client import HTTPException
import re
import sys
from urllib.parse import urlsplit

ORDER_ID = re.compile(r"dot-order-[0-9a-f]{32}")


class PaosError(RuntimeError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(detail)


def _https(link) -> bool:
    if not isinstance(link, str) or any(c.isspace() or ord(c) < 32 for c in link):
        return False
    try:
        url = urlsplit(link)
        return (
            url.scheme == "https"
            and bool(url.hostname)
            and url.username is None
            and "\\" not in link
            and url.port != 0
        )
    except ValueError:
        return False


def _text(order: dict) -> str:
    """校验原文后生成纯文本，保留标题、正文及按原顺序提供的链接。"""
    title, body, links = order.get("title"), order.get("body"), order.get("links", [])
    if (
        not isinstance(title, str)
        or not title.strip()
        or len(title) > 100
        or any(ord(c) < 32 for c in title)
        or len(title.splitlines()) != 1
        or not isinstance(body, str)
        or not body.strip()
        or len(body) > 6000
        or "\x00" in title + body
        or not isinstance(links, list)
        or len(links) > 8
        or not all(map(_https, links))
    ):
        raise ValueError("invalid order")
    return (
        title.strip() + "\n\n" + body.strip() + ("\n\n原件\n" + "\n".join(links) if links else "")
    )


def destination(run, staff: str, sender: str) -> dict:
    """The staff number addresses the original Home. Rooter has no project vault."""
    if not isinstance(staff, str) or staff == sender or not re.fullmatch(r"S[0-9]{3,}", staff):
        raise PaosError("identity_mismatch", "invalid destination")
    identity = run("agent", "resolve", staff)
    target = "rooter" if identity["home_kind"] == "rooter" else identity["project_id"]
    if identity["staff_number"] != staff:
        raise PaosError("identity_mismatch", "address does not match PAOE")
    return {"project": target, "recipient": identity["home_id"]}


def _delivery(run, order: dict, text: str, sender: str, project: str) -> None:
    """先查发件人的原号。只有从未投递的待发单可以写信，云端漏收报告也不补写。"""
    mid, recipient = order["id"], order["recipient"]
    subject = sender + " 云桥消息 · " + order["title"].strip()
    try:
        status = run("mail", "status", project, mid)
    except PaosError as error:
        if error.code != "mail_dispatch_missing" or order["delivery"] not in ("pending", "blocked"):
            raise
        sent = run(
            "agent",
            "send",
            project,
            "--to",
            recipient,
            "--sender-kind",
            "agent",
            "--sender-id",
            sender,
            "--subject",
            subject,
            "--message-id",
            mid,
            "--remind",
            "--body",
            "-",
            body=text,
        )
        if recipient not in sent["home_deliveries"]:
            raise PaosError("delivery_unconfirmed", "no local receipt")
        return
    # A later title or decision is not a reason to lose a receipt. Only
    # sender, destination and the original message ID identify delivery.
    if status.get("sender_id") != sender or status.get("message_id") != mid:
        raise PaosError("envelope_mismatch", "different order envelope")
    (delivery,) = status["deliveries"]
    if delivery["recipient_agent_id"] != recipient or delivery["state"] not in (
        "delivered",
        "deleted",
        "archived",
    ):
        raise PaosError("delivery_unconfirmed", "check original delivery")


def process_order(run, order: dict, sender: str, project: str) -> dict:
    """桥只报告投递。网络重试沿原信号复用本地回执。"""
    try:
        text = _text(order)
        target = destination(run, order["recipient"], sender)
        _delivery(run, {**order, **target}, text, sender, project)
    except PaosError as exc:
        return dict(id=order["id"], delivery="blocked", reason=exc.code or "delivery_unconfirmed")
    except ValueError:
        return dict(id=order["id"], delivery="blocked", reason="invalid_order")
    return dict(id=order["id"], delivery="delivered")


def receive_batch(run, api, sender: str, project: str) -> None:
    """一次投完当批原信，再逐笔回告。站点下次仍会提供未确认的原号。"""
    try:
        batch = api("/relay/orders", {})["orders"]
    except (OSError, HTTPException, RuntimeError, ValueError, KeyError) as exc:
        print("order channel unavailable:", type(exc).__name__, file=sys.stderr, flush=True)
        return
    reports = []
    for order in batch:
        if not isinstance(order, dict) or not ORDER_ID.fullmatch(str(order.get("id", ""))):
            continue
        try:
            reports.append(process_order(run, order, sender, project))
        except (KeyError, TypeError, OSError) as exc:
            print(
                order["id"], "delivery incomplete", type(exc).__name__, file=sys.stderr, flush=True
            )
    for report in reports:
        try:
            if api("/relay/order-report", report).get("ok") is not True:
                raise ValueError("report not acknowledged")
            print(report["id"], report["delivery"], flush=True)
        except (OSError, HTTPException, ValueError) as exc:
            print(report["id"], "report pending", type(exc).__name__, file=sys.stderr, flush=True)
