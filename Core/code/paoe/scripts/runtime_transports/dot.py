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

from paos_installation import resolve_installation_path, load_installation_descriptor
from .base import InjectionError, Receipt


def adapter_path(installation: Path) -> Path:
    """The relay belongs to this installation, never another vault's profile."""
    source = Path(load_installation_descriptor(installation)["source_root"])
    if source.parents[2].name == 'paoe-core':
        return source.parents[3] / "paoe-dot" / "wake.py"
    return source.parent.parent / "obsidian" / "paoe-dot" / "wake.py"


def send(target: Mapping[str, Any], message: str, model: Any, *,
         request_id: str | None) -> Receipt:
    """Hand one reminder to the user-installed bridge. No cloud secrets in Core."""
    installation = resolve_installation_path().resolve()
    adapter = adapter_path(installation)
    if not adapter.is_file():
        raise InjectionError("请在 System 库安装 PAOE Dot 桥。",code="native_unavailable")
    payload = dict(recipient=target["session_id"], key=target.get("reminder_key", ""),
                   message=message, request_id=request_id)
    proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(adapter),str(installation)],
                          input=json.dumps(payload), capture_output=True, encoding="utf-8")
    if proc.returncode:
        raise InjectionError((proc.stderr.strip().splitlines() or [""])[-1][-400:] or "Dot bridge unavailable")
    return json.loads(proc.stdout)
