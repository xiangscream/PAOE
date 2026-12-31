"""连接地址保留在本机，凭据仅在使用时从当前 Windows 账户读取。"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies
import json
import os
import subprocess
import sys

from orders import PaosError
from paos_installation import effective_data_root, load_installation_descriptor


def profile(installation: Path) -> Path:
    return (
        effective_data_root(load_installation_descriptor(installation))
        / "runtime/plugins/dot-profile.json"
    )


def config(installation: Path) -> dict:
    path = profile(installation)
    if not path.exists():
        raise ValueError("请先在 Dot 桥设置里连接自己的站点与工位。")
    return json.loads(path.read_text("utf-8-sig"))


def credentials(resource: str, secrets: dict | None = None) -> dict:
    """Windows' PasswordVault is also used by the previous desktop release."""
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    args = [
        str(executable),
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(Path(__file__).with_name("vault.ps1")),
    ]
    result = subprocess.run(
        args,
        input=json.dumps(dict(resource=resource, keys=secrets)),
        encoding="utf-8",
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError("无法存取当前 Windows 账户的 Dot 凭据。请在插件设置重新连接。")
    return json.loads(result.stdout)


def paos(*args, body=None):
    descriptor = os.environ["PAOS_INSTALLATION_FILE"]
    script = str(
        Path(load_installation_descriptor(Path(descriptor))["source_root"]) / "scripts/paos.py"
    )
    cmd = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        script,
        "--installation-file",
        descriptor,
        "--json",
        *args,
    ]
    p = subprocess.run(
        cmd,
        input=body,
        capture_output=True,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if p.returncode:
        detail = (p.stderr or p.stdout).strip()
        try:
            error = json.loads(detail)
        except ValueError:
            error = {}
        raise PaosError(error.get("error_code"), "PAOE " + " ".join(args[:2]) + ": " + detail[:500])
    return json.loads(p.stdout)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def bridge_proxy(host):
    """Use Windows proxy settings when the parent supplied only exclusions."""
    proxies = getproxies()
    if os.name == "nt" and proxies.keys() == {"no"}:
        from urllib.request import getproxies_registry, proxy_bypass_registry

        # ProxyHandler still honors NO_PROXY. Respect Windows exceptions too.
        if not proxy_bypass_registry(host):
            proxies = getproxies_registry()
    return ProxyHandler(proxies)


def client(settings: dict, *, timeout=25):
    """Use one authenticated HTTPS API; never attach its credentials to a redirect."""
    url = settings["site_url"].rstrip("/")
    if urlsplit(url).scheme != "https":
        raise ValueError("请使用 HTTPS 站点")
    key = credentials(settings.get("credential_resource") or url)
    headers = {
        "Authorization": "Bearer " + key["DOT_RELAY_KEY"],
        "Content-Type": "application/json",
        "User-Agent": "PAOE-Dot/0.4",
    }
    if key.get("DOT_SITE_ACCESS"):
        headers["OAI-Sites-Authorization"] = "Bearer " + key["DOT_SITE_ACCESS"]
    opener = build_opener(NoRedirect(), bridge_proxy(urlsplit(url).hostname))

    def request(path: str, payload: dict):
        req = Request(
            url + path, data=json.dumps(payload, ensure_ascii=False).encode(), headers=headers
        )
        with opener.open(req, timeout=timeout) as response:
            if response.headers.get_content_type() != "application/json":
                raise RuntimeError("站点返回了登录页，请核对站点访问权限")
            return json.load(response)

    return request
