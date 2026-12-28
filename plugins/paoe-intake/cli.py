"""Apply one explicit list through the installed desktop plugin and exit.

Examples (the Windows launcher supplies --live):
  PAOE-Intake.cmd hydrate --asset-id xiaohongshu:example01
  PAOE-Intake.cmd refresh-video --asset-id xiaohongshu:example01
  PAOE-Intake.cmd refresh-subtitles --ids-file checked.json
No current directory discovery, HTTP listener, desktop ticket or browser secret.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys


def _request(installation, operation, ids):
    root = Path(__file__).resolve().parents[2]
    core = root/'app/paoe-core/Core' if (root/'app/paoe-core/Core').is_dir() else root/'Core'
    sys.path.insert(0, str(core/'code/paoe/scripts'))
    from paos_desktop_server import BOARD
    from paos_desktop_api import Desktop
    from paos_installation import selected_installation
    from paos_plugin_host import PluginHost
    if not installation.is_file():
        raise FileNotFoundError('找不到已登记的工作区')
    with ExitStack() as stack:
        stack.enter_context(selected_installation(installation))
        app = Desktop(installation, BOARD, installation.parent/'runtime/desktop', readonly=False)
        stack.callback(app.services.close)
        stack.callback(app.events.close)
        host = PluginHost(app, root/'plugins', 0)
        stack.callback(host.close)
        if 'paoe-intake' not in host.loaded:
            raise ValueError('收藏与路由插件未启用或加载失败，请查看桌面设置')
        return host.request('/api/plugins/paoe-intake/'+operation, 'POST', dict(asset_ids=ids))


def main():
    parser = argparse.ArgumentParser(description='仅按明确确认的原号办理，不自动选择其他候选。')
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument('--live', action='store_true', help='本人已登记工作区')
    scope.add_argument('--installation-file', type=Path, help='指定隔离工作区的安装描述')
    parser.add_argument('operation', choices=('hydrate', 'refresh-subtitles', 'refresh-video'))
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--asset-id', action='append', help='平台:原号，可多次指定')
    group.add_argument('--ids-file', type=Path, help='UTF-8 文件，仅含已确认原号组成的 JSON 数组')
    args = parser.parse_args()
    installation = Path.home()/'.paos/installation.json' if args.live else args.installation_file.resolve()
    try:
        ids = json.loads(args.ids_file.read_text('utf-8-sig')) if args.ids_file else args.asset_id
        result = _request(installation, args.operation, ids)
    except (ValueError, OSError, RuntimeError) as exc:
        print(json.dumps(dict(ok=False, message=str(exc)), ensure_ascii=False))
        return 1
    # Do not send original user text, media links or credentials to a terminal.
    fields = ('ok', 'promoted_ids', 'already_archived_ids', 'refreshed_ids', 'no_track_ids',
              'unverified_ids', 'video_results', 'pending_ids', 'interrupted', 'needs_login', 'message', 'warnings')
    print(json.dumps({k: result[k] for k in fields if k in result}, ensure_ascii=False))
    return 2 if result['interrupted'] or result['pending_ids'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
