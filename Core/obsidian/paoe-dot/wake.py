"""Move only the addressed PAOE letter into the local offline queue."""

from pathlib import Path
import json
import re
import sys

if __name__ == "__main__":
    # A source checkout can be run with isolated system Python too.
    source = json.loads(Path(sys.argv[1]).read_text("utf-8-sig"))["source_root"]
    sys.path.insert(0,str(Path(source)/"scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from outbox import enqueue
from connection import config, paos


def handoff(item, settings, run=paos):
    project, staff = settings["project"], settings["staff"]
    if item["recipient"] != staff:
        raise ValueError("Unknown Dot address")
    key = item["key"]
    if key.startswith("mail:"):
        mid = key[5:]
        letter = run("mail", "read", project, staff, mid)
        meta = letter["metadata"]
        sender = meta["sender_id"]
        if meta["sender_kind"] == "agent" and sender != "CAT":
            sender = run("agent", "resolve", sender)["staff_number"]
        else:
            sender = None
        body = letter["markdown"].split("\n---\n", 1)[1].strip()
        body = (
            f"原信 {mid} · {meta['sender_id']}。已有同一委托时沿原进度接续，勿重复发起。\n\n{body}"
        )
    else:
        mid = "dot-wake-" + item["request_id"]
        sender = None
        body = item["message"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,99}", mid) or len(body.encode()) > 262144:
        raise ValueError("Message exceeds bridge ID or payload size limit")
    result = enqueue(Path(settings["queue"]), mid, sender, project, "", body)
    if result["phase"] == "rejected":
        raise ValueError("Bridge rejected the original message ID")
    return {"bridge_id": mid, "bridge_phase": result["phase"]}


if __name__ == "__main__":
    import os
    os.environ["PAOS_INSTALLATION_FILE"]=sys.argv[1]
    result = handoff(json.load(sys.stdin), config(Path(sys.argv[1])))
    print(json.dumps(result))
