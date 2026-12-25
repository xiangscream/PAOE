"""Translate native desktop hooks to Mint presence only. No prompts or task actions."""
import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

def observe(event: dict, installation: Path, runtime: str) -> None:
    if runtime == 'codex':
        name, session = event.get('hook_event_name'), event.get('session_id')
        if name not in ('UserPromptSubmit', 'Stop') or not event.get('turn_id'):
            return
        key = 'codex:' + event['turn_id']
    else:
        name, session = event.get('hookEventName'), event.get('conversationId')
        if name == 'PreInvocation' and event.get('invocationNum') == 0:
            key = 'agy:' + uuid4().hex
        elif name == 'Stop' and event.get('fullyIdle') is True:
            key = None
        else:
            return
    if not session:
        return
    # Most PreInvocation calls are tool steps. Avoid loading Core for them.
    from paos_contact import load_native_targets
    from paos_installation import effective_data_root, load_installation_descriptor
    from paos_presence import active_native_turn, report_native

    targets = load_native_targets(installation.parent, installation_path=installation) or {}
    for home, target in targets.items():
        if target.get('runtime') != runtime or target.get('session_id') != session:
            continue
        if target.get('stop_file') and Path(target['stop_file']).exists():
            return
        data = effective_data_root(load_installation_descriptor(installation))
        if key is None:
            # The synchronous Stop reports whether this conversation is fully idle.
            key = active_native_turn(data, home, session)
            if not key or not key.startswith('agy:'):
                return
        state = 'sleeping' if name == 'Stop' else 'active'
        report_native(data, home, target['session_id'], session, state, key)
        return


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installation-file', type=Path, required=True)
    parser.add_argument('--runtime', choices=['codex', 'antigravity'], required=True)
    args = parser.parse_args()
    observe(json.load(sys.stdin.buffer), args.installation_file, args.runtime)
    print('{}')
