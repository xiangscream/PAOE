"""Explicit Data migration CLI slice; the main paos.py is integrated separately."""
import argparse
import json
import sys

from paos_installation import resolve_installation_path, InstallationProblem
from paos_registry import RegistryProblem


def add_data_parsers(sub):
    data = sub.add_parser('data', help='Installation machine stores').add_subparsers(dest='data_command', required=True)
    prune = data.add_parser('prune-versions', help='释放旧普通保存全文，保留阶段、CAT 与变化索引')
    prune.add_argument('--keep-stages', required=True, action='store_true',
                       help='保留已交付和未完成阶段的原文，普通历史只留版本号')
    prune.add_argument('--dry-run', action='store_true', help='只统计可移除的全文，不写库')
    prune.add_argument('--vacuum', action='store_true', help='清理后压缩数据库，需要额外磁盘空间')
    actions = data.add_parser('migrate', help='Explicit plan, execute or rollback').add_subparsers(dest='migration_command', required=True)
    actions.add_parser('plan', help='Read sources without writes')
    actions.add_parser('execute', help='Migrate with a durable recovery receipt').add_argument('--before-state', required=True)
    actions.add_parser('rollback', help='Restore old-code routes and preserve post-cutover facts').add_argument('--before-state', required=True)


def execute_data(args, installation):
    if args.data_command == 'prune-versions':
        from paos_content import prune_versions
        from paos_installation import effective_data_root, load_installation_descriptor
        data = effective_data_root(load_installation_descriptor(installation))
        return prune_versions(data, dry_run=args.dry_run, vacuum=args.vacuum)
    from paos_data_migration import plan, execute, rollback
    if args.migration_command == 'plan':
        return plan(installation)
    if args.migration_command == 'execute':
        return execute(installation, args.before_state)
    return rollback(args.before_state, installation_path=installation)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installation-file', required=True)
    add_data_parsers(parser.add_subparsers(dest='command', required=True))
    args = parser.parse_args()
    try:
        result = execute_data(args, resolve_installation_path(args.installation_file))
    except (OSError, ValueError, InstallationProblem, RegistryProblem) as exc:
        print(json.dumps({'ok':False,'error':str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
