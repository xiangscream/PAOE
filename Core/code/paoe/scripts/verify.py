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


def _load_skip_ids(path: str | None) -> set[str]:
    if not path:
        return set()
    p = Path(path)
    if not p.is_file():
        return set()
    return {line.strip() for line in p.read_text(encoding='utf-8').splitlines() if line.strip()}


def _filter_suite(suite: unittest.TestSuite, skip_ids: set[str], exclude_subdirs: set[str],
                  skipped_counter: list[int]) -> unittest.TestSuite:
    kept = unittest.TestSuite()
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            kept.addTest(_filter_suite(item, skip_ids, exclude_subdirs, skipped_counter))
        else:
            tid = item.id()
            mod_name = item.__class__.__module__
            top_pkg = mod_name.split('.')[0] if '.' in mod_name else ''
            if top_pkg in exclude_subdirs or tid in skip_ids:
                skipped_counter[0] += 1
                continue
            kept.addTest(item)
    return kept


def _run_discover_filtered(start_dir: str, pattern: str, skip_file: str | None,
                           exclude_subdirs: set[str]) -> int:
    loader = unittest.defaultTestLoader
    raw = loader.discover(start_dir=start_dir, pattern=pattern)
    skip_ids = _load_skip_ids(skip_file)
    skipped_counter = [0]
    filtered = _filter_suite(raw, skip_ids, exclude_subdirs, skipped_counter)
    if skipped_counter[0]:
        print(f'[dedup] skipped {skipped_counter[0]} already-verified or excluded tests', flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(filtered)
    return 0 if result.wasSuccessful() else 1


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
    parser.add_argument('--skip-tests-file', default=os.environ.get('PAOS_VERIFY_SKIP_TESTS') or '',
                        help='Newline-delimited unittest IDs already verified in an earlier step')
    parser.add_argument('--exclude-subdirs', default=os.environ.get('PAOS_VERIFY_EXCLUDE_SUBDIRS') or '',
                        help='Comma-separated subdirs under Core/tests to exclude (legacy excluded by default)')
    parser.add_argument('--_discover', nargs=2, metavar=('START', 'PATTERN'), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')

    excludes = {s.strip() for s in args.exclude_subdirs.split(',') if s.strip()}
    if not args.include_legacy:
        excludes.add('legacy')

    if args._discover:
        return _run_discover_filtered(args._discover[0], args._discover[1],
                                      args.skip_tests_file or None, excludes)

    discover_cmd = [str(Path(__file__).resolve()), '--_discover', 'tests', 'test_*.py']
    if args.skip_tests_file:
        discover_cmd.extend(['--skip-tests-file', args.skip_tests_file])
    if excludes:
        discover_cmd.extend(['--exclude-subdirs', ','.join(sorted(excludes))])
    if args.include_legacy:
        discover_cmd.append('--include-legacy')

    results = [
        run('Architecture', [str(CORE / 'scripts/check_architecture.py')]),
        run('Bootstrap + headless real-file integration', discover_cmd),
        run('Core receiver + installation contracts', ['-m', 'unittest', 'discover', '-s', 'tests', '-v'], CORE),
        run('DSH native injection contracts', ['-m', 'unittest', 'discover', '-s', str(CORE / 'scripts/tests'), '-p', 'test_dsh_injection.py', '-v'], CORE),
        run('EXM selected originals + resumable publication', ['-m', 'unittest', 'discover', '-s', str(CORE / 'scripts/tests'), '-p', 'test_exm_*.py', '-v'], CORE),
        run('Codex registered Home preparation', ['-m', 'unittest', 'discover', '-s', str(CORE / 'scripts/tests'), '-p', 'test_codex_session_start_guard.py', '-v']),
        run('Python syntax', ['-m', 'compileall', '-q', str(CORE / 'scripts'), str(PACKAGE / 'portable.py'), str(PACKAGE / 'runtime/system-board')]),
    ]
    print('\nPortable verifier: ' + ('PASS' if all(results) else 'FAIL'))
    print('Scope: synthetic files/localhost; no production Homes, native model or Windows Desktop adoption.')
    return 0 if all(results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
