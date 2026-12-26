"""Run one scoped observer and drain pending events on a normal stop."""

import argparse
from contextlib import nullcontext
import json
import signal
import sys
from threading import Event

from paos_installation import resolve_installation_path, InstallationProblem
from paos_library import LibraryProblem
from paos_registry import RegistryProblem


def add_watch_parser(content_subparsers):
    parser = content_subparsers.add_parser("watch", help="Observe local originals and sync System public rules")
    parser.add_argument("--rules-status", action="store_true", help="Check current rules alignment without writing or starting the observer")
    parser.add_argument('--mint-paused-home', action='append', default=[], help='Explicit installation pause for a Home')
    return parser


def execute_watch(args, installation, *, stop=None, emit=None):
    from paos_content_watch import ContentScope, ContentWatcher, WatcherAlreadyRunning
    from paos_rules_sync import RulesSync

    if emit is None:
        emit = lambda event: print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True)
    previous = {}
    controls = nullcontext()
    try:
        rules = RulesSync(installation)
        if args.rules_status:
            rules.refresh()
            return rules.reconcile()[0]
        if stop is None:
            stop = Event()
            signals = [signal.SIGINT, signal.SIGTERM]
            if sys.platform == "win32":
                from paos_content_watch_win32 import console_stop
                controls = console_stop(stop)
            for sig in signals:
                previous[sig] = signal.signal(sig, lambda *_: stop.set())
        from paos_mint import MintRunner
        mint = MintRunner(installation, paused=getattr(args, 'mint_paused_home', []), emit=emit)
        with controls:
            return ContentWatcher(ContentScope(installation), emit=emit, rules=rules, mint=mint).run(stop)
    except WatcherAlreadyRunning as error:
        return {"ok": False, "error_code": "content_watch_already_running", "error": str(error)}
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-file", required=True)
    content = parser.add_subparsers(dest="command", required=True).add_parser("content")
    add_watch_parser(content.add_subparsers(dest="content_command", required=True))
    args = parser.parse_args()
    try:
        result = execute_watch(args, resolve_installation_path(args.installation_file))
    except (OSError, ValueError, RuntimeError, InstallationProblem, LibraryProblem, RegistryProblem) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
