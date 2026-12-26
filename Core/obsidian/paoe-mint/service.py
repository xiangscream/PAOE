"""Run the existing Mint observer for the PAOE Obsidian Mint plugin.

The Obsidian host owns the process and gives us a stop event.  We reuse the
normal content-watch entry instead of adding another observer, timer or task
store.  ``ready`` is only called after the observer reports its real ``ready``
event, once.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import threading
from typing import Any, Callable


def run(installation: Path, data: Path, stop: threading.Event,
        ready: Callable[..., None]) -> None:
    """Run one scoped Mint observer until ``stop`` is set."""
    from paos_content_watch_cli import execute_watch

    notified = False

    def emit(event: dict[str, Any]) -> None:
        nonlocal notified
        if not notified and isinstance(event, dict) and event.get("event") == "ready":
            notified = True
            ready()

    # ``data`` is the host's absolute data_root; execute_watch resolves the
    # same installation scope through the original installation descriptor.
    _ = data
    args = argparse.Namespace(rules_status=False, mint_paused_home=[])
    execute_watch(args, Path(installation), stop=stop, emit=emit)
