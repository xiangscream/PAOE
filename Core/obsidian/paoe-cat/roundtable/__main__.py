"""Command-line entry point for the roundtable sidecar.

Usage::

    python -m roundtable --port 8870 [--host 127.0.0.1] [--data <dir>]
                        [--paos-cli <installed executable path>]

The sidecar binds loopback only. ``--paos-cli`` points at an already installed
PAOS CLI; when it is absent the sidecar still saves public messages and reports
reminders as ``not_configured``.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from roundtable.identity import PaosCliIdentityResolver
from roundtable.reminders import PaosCliReminders
from roundtable.server import build_server, is_loopback_host, serve_forever
from roundtable.service import RoundtableService
from roundtable.store import RoomStore

DEFAULT_PORT = 8870
DEFAULT_HOST = "127.0.0.1"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m roundtable",
        description="独立圆桌 sidecar（仅 loopback）。",
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址，必须为 loopback，默认 127.0.0.1。")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口，默认 8870。")
    parser.add_argument("--data", default=None, help="数据目录，默认 ~/.paos/cat/data。")
    parser.add_argument(
        "--paos-cli",
        default="",
        help="已安装 PAOS CLI 的单个可执行文件路径；空格原样保留，不接受组合命令。",
    )
    parser.add_argument(
        "--log-level",
        default="info",
        choices=("debug", "info", "warning", "error"),
        help="运行日志级别，默认 info；提醒失败以 warning 记录，不新增日志设施。",
    )
    return parser.parse_args(argv)


def build_service(data_root: Path, paos_cli: str, message_locator=None) -> RoundtableService:
    store = RoomStore(data_root)
    store.ensure_root()
    reminders = None
    identity_resolver = None
    cli_value = (paos_cli or "").strip()
    if cli_value:
        identity_resolver = PaosCliIdentityResolver(cli_value)
        reminders = PaosCliReminders(
            cli_value,
            message_locator=message_locator,
            identity_resolver=identity_resolver,
        )
    return RoundtableService(store, reminders=reminders, identity_resolver=identity_resolver,
                             human_action_reader=identity_resolver.read_human_action if identity_resolver else None)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if not is_loopback_host(args.host):
        print(
            f"refused: roundtable binds loopback only, got host {args.host!r}",
            file=sys.stderr,
        )
        return 2

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper()),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stderr,
    )

    data_root = Path(args.data).expanduser() if args.data else Path.home() / ".paos" / "cat" / "data"

    def message_locator(room_id: str, message_id: str) -> str:
        return f"http://{args.host}:{args.port}/api/rooms/{room_id}/messages/{message_id}"

    service = build_service(data_root, args.paos_cli, message_locator)

    server = build_server(host=args.host, port=args.port, service=service)
    url = f"http://{args.host}:{args.port}/health"
    print(f"Roundtable health: {url}")
    print(f"Data root:  {data_root}")
    if service.reminders is None:
        print("Reminders:  not_configured (pass --paos-cli to enable)")
    else:
        print("Reminders:  enabled")
    try:
        serve_forever(server)
    except OSError as error:
        print(f"failed to bind {args.host}:{args.port}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
