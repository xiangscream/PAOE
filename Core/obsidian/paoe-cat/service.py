"""Headless CAT (Roundtable) service entry for the PAOE core plugin.

The core starts this in a worker thread and supplies the shared ``data`` root,
an installation marker path and a stop event.  This module only owns the
independent loopback server lifecycle; it never inspects or takes over an
already running service.
"""
from __future__ import annotations

import json
import select
import socket
import sys
import threading
from pathlib import Path
from typing import Callable

_PLUGIN_DIR = str(Path(__file__).resolve().parent)
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

from roundtable.__main__ import build_service
from roundtable.server import build_server

HOST = "127.0.0.1"
PORT = 8870


def _serve(
    installation: Path,
    data: Path,
    stop: threading.Event,
    ready: Callable[..., None],
    *,
    host: str = HOST,
    port: int = PORT,
) -> None:
    """Serve one CAT instance on ``port``; isolated tests pass a free port."""
    installation = Path(installation)
    # Keep the existing desktop archive through the change of service owner.
    data_root = Path(data) / "runtime" / "cat" / "roundtable"
    cli = str(installation.parent / "bin" / "paos.cmd")
    endpoint = [f"http://{host}:{port}"]

    def locate_message(room_id: str, message_id: str) -> str:
        return f"{endpoint[0]}/api/rooms/{room_id}/messages/{message_id}"

    service = build_service(data_root, cli, locate_message)
    server = build_server(host=host, port=port, service=service)
    actual_port = server.server_address[1]
    endpoint[0] = f"http://{host}:{actual_port}"

    try:
        ready(endpoint=endpoint[0])

        # Wake the blocked accept loop on an explicit stop, not a 200ms clock.
        receive, signal = socket.socketpair()
        with receive, signal:
            def signal_close() -> None:
                stop.wait()
                signal.sendall(b".")

            waiter = threading.Thread(target=signal_close, name="paoe-cat-stop", daemon=True)
            waiter.start()
            try:
                while True:
                    readable, _, _ = select.select([server, receive], [], [])
                    if receive in readable:
                        break
                    server.handle_request()
            finally:
                stop.set()
                waiter.join()
    finally:
        server.server_close()


def run(
    installation: Path,
    data: Path,
    stop: threading.Event,
    ready: Callable[..., None],
) -> None:
    prefs = data / "runtime/plugins/preferences.json"
    settings = json.loads(prefs.read_text("utf-8")) if prefs.exists() else {}
    # A second isolated installation may request an OS-assigned loopback port.
    port = settings.get("cat", {}).get("port", PORT)
    _serve(installation, data, stop, ready, port=port)
