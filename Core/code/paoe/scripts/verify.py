#!/usr/bin/env python3
"""Run the current Core regression suites in isolated subprocesses.

Learning note: each suite has its own process, current working directory and
module discovery root.  This prevents a successful import in one suite from
masking a missing module in another.  We intentionally do not run the retired
Vault scanner or the absent HTTP Dashboard.
"""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import subprocess
import sys
import unittest

CORE = Path(__file__).resolve().parents[1]
PACKAGE = CORE.parents[1]


def _remaining(suite, verified):
    """Exclude only exact test IDs that passed inside this unpacked archive."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _remaining(item, verified)
        elif item.id() not in verified:
            yield item


def _run_remaining(skip_file):
    verified = set(Path(skip_file).read_text(encoding='utf-8').splitlines())
    suite = unittest.defaultTestLoader.discover('tests')
    tests = unittest.TestSuite(_remaining(suite, verified))
    print(f'[dedup] {suite.countTestCases() - tests.countTestCases()} required checks already passed')
    result = unittest.TextTestRunner(verbosity=2).run(tests)
    return 0 if result.wasSuccessful() and result.testsRun else 1


def run(label, arguments, cwd=PACKAGE):
    print(f'\n=== {label} ===', flush=True)
    env = dict(os.environ, PYTHONIOENCODING='utf-8')
    # Synthetic workspaces must not inherit an operator's live task identity.
    for key in ('CODEX_THREAD_ID', 'OPENCODE_SESSION_ID', 'DSH_SESSION_ID'):
        env.pop(key, None)
    p = subprocess.run([sys.executable, *arguments], cwd=cwd, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
    print(p.stdout, flush=True)
    return p.returncode == 0 and 'Ran 0 tests' not in p.stdout


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--include-legacy', action='store_true',
                        help='Also run one-off historical migration tests under Core/tests/legacy/')
    parser.add_argument('--skip-tests-file', help=argparse.SUPPRESS)
    parser.add_argument('--_remaining', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')

    if args._remaining:
        return _run_remaining(args._remaining)

    discover_cmd = ['-m', 'unittest', 'discover', '-s', 'tests', '-v']
    if args.skip_tests_file:
        discover_cmd = [str(Path(__file__).resolve()), '--_remaining',
                        str(Path(args.skip_tests_file).resolve())]

    results = [
        run('Architecture', [str(CORE / 'scripts/check_architecture.py')]),
        run('Bootstrap + headless real-file integration', discover_cmd),
        run('Core receiver + installation contracts', ['-m', 'unittest', 'discover', '-s', 'tests', '-v'], CORE),
        run('DSH native injection contracts', ['-m', 'unittest', 'discover', '-s', str(CORE / 'scripts/tests'), '-p', 'test_dsh_injection.py', '-v'], CORE),
        run('EXM selected originals + resumable publication', ['-m', 'unittest', 'discover', '-s', str(CORE / 'scripts/tests'), '-p', 'test_exm_*.py', '-v'], CORE),
        run('Codex registered Home preparation', ['-m', 'unittest', 'discover', '-s', str(CORE / 'scripts/tests'), '-p', 'test_codex_session_start_guard.py', '-v']),
        run('Python syntax', ['-m', 'compileall', '-q', str(CORE / 'scripts'), str(PACKAGE / 'portable.py'), str(PACKAGE / 'runtime/system-board')]),
    ]
    # legacy has no __init__.py. Default discovery does not recurse into it.
    if args.include_legacy:
        results.append(run('Historical migrations',
                           ['-m', 'unittest', 'discover', '-s', 'tests/legacy', '-v']))
    print('\nPortable verifier: ' + ('PASS' if all(results) else 'FAIL'))
    print('Scope: synthetic files/localhost; no production Homes, native model or Windows Desktop adoption.')
    return 0 if all(results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
