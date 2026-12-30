"""Run the optional private HTTPS transport, independent of the board and task lifecycle."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPException
from pathlib import Path
import sqlite3
import sys
from threading import Event
from urllib.error import HTTPError
from collections.abc import Callable

from connection import client, config, paos
from orders import receive_batch
from outbox import prepare_queue, send_pending, MessageReceiptError
from outbox_event import outbox_event, signal, wait


def send_loop(state: Path, handle: int, stop: Event, call: Callable) -> None:
    """An empty local outbox waits indefinitely. Only an interrupted send has a retry time."""
    with closing(sqlite3.connect(state / "relay.sqlite")) as db:
        prepare_queue(db)
        while not stop.is_set():
            try:
                retry = send_pending(db, call)
            except (MessageReceiptError, OSError, HTTPException) as exc:
                if isinstance(exc, HTTPError) and exc.code < 500 and exc.code != 429:
                    raise
                print("Dot send interrupted", type(exc).__name__, file=sys.stderr, flush=True)
                retry = True
            if not stop.is_set():
                wait(handle, retry)


def exchange(settings: dict, call: Callable, local: Callable, stop: Event, ready: Callable) -> None:
    """The current remote /relay/orders endpoint offers pull only. Keep its interval
    inside this opt-in adapter. It never enumerates or follows up local letters.
    """
    state = Path(settings["queue"])
    state.mkdir(parents=True, exist_ok=True)
    with outbox_event(state) as handle, ThreadPoolExecutor(max_workers=1) as pool:
        sender = pool.submit(send_loop, state, handle, stop, call)
        sender.add_done_callback(lambda _: stop.set())
        try:
            ready()
            while not stop.is_set():
                receive_batch(local, call, settings["staff"], settings["project"])
                stop.wait(15)
        finally:
            stop.set()
            signal(handle)
            sender.result()


def run(installation: Path, data: Path, stop: Event, ready: Callable) -> None:
    """Use the original subscription and queue; plugin startup never creates a remote order."""
    settings = config(installation)
    exchange(settings, client(settings), paos, stop, ready)
