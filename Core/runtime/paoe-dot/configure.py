"""Save transport configuration, keeping credentials in Windows and jobs in PAOE."""

from __future__ import annotations

import json
from pathlib import Path
import os
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from connection import profile, config, credentials, paos, client


def save(install: Path, values: dict) -> dict:
    url = values["site_url"].strip().rstrip("/")
    address = urlsplit(url)
    if (
        address.scheme != "https"
        or not address.hostname
        or address.username
        or address.query
        or address.fragment
    ):
        raise ValueError("请提供 HTTPS 站点地址。凭据单独填写。")
    staff = values["staff"].strip()
    who = paos("agent", "resolve", staff)
    path = profile(install)
    current = config(install) if path.exists() else {}
    same = url == current.get("site_url")
    resource = current.get("credential_resource") if same else url
    resource = resource or url
    if values.get("relay"):
        credentials(
            resource, dict(DOT_RELAY_KEY=values["relay"], DOT_SITE_ACCESS=values.get("access", ""))
        )
    elif not same:
        raise ValueError("第一次连接请提供站点的桥接密钥。")
    record = dict(
        site_url=url,
        credential_resource=resource,
        project=who["project_id"],
        staff=who["staff_number"],
    )
    # A newly selected address never inherits another mailbox's unsent letters.
    record["queue"] = (
        current["queue"]
        if same and staff == current.get("staff")
        else str(path.parent / "dot" / staff / address.hostname)
    )
    paos(
        "wake",
        "bind",
        record["project"],
        who["home_id"],
        "--driver",
        "dot",
        "--native-session-id",
        record["staff"],
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return dict(configured=True, site_url=url, staff=record["staff"])


def main() -> None:
    install = Path(os.environ["PAOS_INSTALLATION_FILE"])
    action = sys.argv[1]
    if action == "save":
        result = save(install, json.load(sys.stdin))
    elif action == "profile":
        path = profile(install)
        saved = config(install) if path.exists() else {}
        result = dict(
            configured=bool(saved), site_url=saved.get("site_url", ""), staff=saved.get("staff", "")
        )
    elif action == "health":
        from urllib.error import HTTPError, URLError
        saved = config(install)
        try:
            answer = client(saved, timeout=4)("/relay/status", {})
            result = dict(staff=saved["staff"], subscription=answer.get("subscribed"))
        except HTTPError as exc:
            exc.close()
            result = dict(code=exc.code)
        except (TimeoutError, URLError) as exc:
            if isinstance(exc, URLError) and not isinstance(exc.reason, TimeoutError):
                raise
            result = dict(timeout=True)
    elif action == "check":
        answer = client(config(install))("/relay/status", {})
        result = dict(connected=True, subscription=answer.get("subscribed"))
    else:
        raise ValueError("Unknown Dot action")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
