"""Headless CAT (Roundtable) service entry for the PAOE core plugin.

The core starts this in a worker thread and supplies the shared ``data`` root,
an installation marker path and a stop event.  This module only owns the
independent loopback server lifecycle; it never inspects or takes over an
already running service.
"""
from __future__ import annotations

import errno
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


def _ensure_port_free(host: str, port: int) -> None:
    """Refuse to create a second listener; Windows otherwise allows reuse binds."""
    if not port:
        return
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        try:
            probe.connect((host, port))
        except OSError:
            return
    raise OSError(errno.EADDRINUSE, f"CAT port already in use: {host}:{port}")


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
    data_root = Path(data) / "cat" / "roundtable"
    cli = str(installation.parent / "bin" / "paos.cmd")
    endpoint = [f"http://{host}:{port}"]

    def locate_message(room_id: str, message_id: str) -> str:
        return f"{endpoint[0]}/api/rooms/{room_id}/messages/{message_id}"

    _ensure_port_free(host, port)
    service = build_service(data_root, cli, locate_message)
    server = build_server(host=host, port=port, service=service)
    actual_port = server.server_address[1]
    endpoint[0] = f"http://{host}:{actual_port}"

    try:
        ready(endpoint=endpoint[0])

        def stop_watcher() -> None:
            stop.wait()
            server.shutdown()

        threading.Thread(
            target=stop_watcher,
            name="paoe-cat-stop",
            daemon=True,
        ).start()
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()


def run(
    installation: Path,
    data: Path,
    stop: threading.Event,
    ready: Callable[..., None],
) -> None:
    _serve(installation, data, stop, ready)
