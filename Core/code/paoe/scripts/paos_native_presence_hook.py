"""Record native presence. Only the first Antigravity invocation reads shared context."""
import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

def observe(event: dict, installation: Path, runtime: str, *, confirm_input=False) -> str | None:
    """Return the bound reader only on entry. Codex has a separate context hook."""
    if runtime == 'codex':
        name, session = event.get('hook_event_name'), event.get('session_id')
        if name not in ('UserPromptSubmit', 'Stop') or not event.get('turn_id'):
            return
        key = 'codex:' + event['turn_id']
    else:
        name, session = event.get('hookEventName'), event.get('conversationId')
        invocation = event.get('invocationNum')
        if name == 'PreInvocation' and type(invocation) is int and invocation == 0:
            key = 'agy:' + uuid4().hex
        elif confirm_input and name == 'PostInvocation' and type(invocation) is int and invocation == 0:
            key = None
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
    matches = [(home, target) for home, target in targets.items()
               if target.get('runtime') == runtime and target.get('session_id') == session]
    if len(matches) != 1:
        return
    home, target = matches[0]
    if target.get('stop_file') and Path(target['stop_file']).exists():
        return
    data = effective_data_root(load_installation_descriptor(installation))
    if runtime == 'antigravity' and confirm_input:
        from paos_antigravity_activity import confirm
        confirm(installation, data, home, target, name)
        if name == 'PostInvocation':
            return  # Confirmation never calls Mint or changes L1 presence.
    if key is None:
        # The synchronous Stop reports whether this conversation is fully idle.
        key = active_native_turn(data, home, session)
        if not key or not key.startswith('agy:'):
            return
    state = 'sleeping' if name == 'Stop' else 'active'
    report_native(data, home, target['session_id'], session, state, key)
    return home if name == 'PreInvocation' else None


def output(shared):
    """Keep new context out of tool steps, idle reports and unrelated sessions."""
    response = {'injectSteps': [{'systemMessage': {'systemMessage': shared}}]} if shared else {}
    sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False) + '\n').encode('utf-8'))
    sys.stdout.buffer.flush()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installation-file', type=Path, required=True)
    parser.add_argument('--runtime', choices=['codex', 'antigravity'], required=True)
    parser.add_argument('--confirm-input', action='store_true',
                        help='Confirm explicit Antigravity input after its first response')
    args = parser.parse_args()
    owner = observe(json.load(sys.stdin.buffer), args.installation_file, args.runtime,
                    confirm_input=args.confirm_input)
    if owner:
        if args.runtime == 'antigravity':
            from antigravity_login_check import launch_once
            launch_once(args.installation_file)
        from paos_mint_shared import deliver
        deliver(args.installation_file, owner, output)
    else:
        output('')
