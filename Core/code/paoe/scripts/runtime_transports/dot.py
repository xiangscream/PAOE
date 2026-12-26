"""User-installed Dot cloud-bridge relay.

Core does not hold cloud credentials or implement the vendor protocol; it
hands one already-reserved reminder and request id to the local bridge script
and returns that script's receipt unchanged.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

from .base import InjectionError, Receipt


def send(target: Mapping[str, Any], message: str, model: Any, *,
         request_id: str | None) -> Receipt:
    """Hand one reminder to the user-installed bridge. No cloud secrets in Core."""
    adapter = Path.home() / ".paos" / "bin" / "paos-dot-wake.py"
    payload = dict(recipient=target["session_id"], key=target.get("reminder_key", ""),
                   message=message, request_id=request_id)
    proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(adapter)],
                          input=json.dumps(payload), capture_output=True, encoding="utf-8")
    if proc.returncode:
        raise InjectionError(proc.stderr.strip()[-400:] or "Dot bridge unavailable")
    return json.loads(proc.stdout)
