"""Store a small advice list. A suggested reply is text, never a send action."""
from datetime import datetime
import json
from uuid import uuid4

from paos_library import _atomic_write_text
from paos_local_writer import edit_file
from paos_plugin_host import local_path, read_json

LEVELS = {'decision', 'milestone', 'blocker', 'pulse'}


def _file(ctx):
    return local_path(ctx.data/'runtime/system-board/coordinator-brief.json')


def register(ctx):
    """Watch the same file for updates from the desktop or the coordinator."""
    ctx.watch_file(_file(ctx), 'brief')


def _items(rows):
    if not isinstance(rows, list) or len(rows) > 5:
        raise ValueError('信息角最多保留五条建议')
    result = []
    for row in rows:
        if not isinstance(row, dict) or row.get('level') not in LEVELS:
            raise ValueError('请指定建议类型')
        item = dict(id=uuid4().hex, created_at=datetime.now().astimezone().isoformat(timespec='seconds'),
                    summary='', focus_node='', doc_ref='', suggested_reply='', title='', level='')
        for key in item:
            if key in row:
                if not isinstance(row[key], str):
                    raise ValueError('请填写文本 ' + key)
                item[key] = row[key].strip()
        if not item['title'] or not item['id']:
            raise ValueError('请填写标题和编号')
        result.append(item)
    if len({x['id'] for x in result}) != len(result):
        raise ValueError('建议编号重复')
    return result


def _read(path):
    data = read_json(path)
    enabled = data.get('enabled_full_power', False)
    if type(enabled) is not bool:
        raise ValueError('模式开关应为布尔值')
    return dict(enabled_full_power=enabled, items=_items(data.get('items', [])))


def _save(path, data):
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def receive(ctx, event, payload):
    """Update the same clipping only. Preserve other suggestions, even at capacity."""
    path = _file(ctx)
    with edit_file(path):
        data = _read(path)
        rows = data['items']
        for item in rows:
            if item['id'] == payload['id']:
                if item['level'] != 'pulse':
                    return False
                if all(item.get(key) == value for key, value in payload.items()):
                    return True
                item.update(payload)
                break
        else:
            if len(rows) == 5:
                return False
            rows.append(dict(payload, level='pulse'))
        data['items'] = _items(rows)
        _save(path, data)
    return True


def handle(ctx, method, route, args, *, extension):
    """Patch only fields the coordinator edited, so a mode switch preserves new items."""
    if route != 'brief':
        raise FileNotFoundError
    path = _file(ctx)
    if method == 'GET':
        return dict(ok=True, **_read(path))
    if set(args) - {'items', 'enabled_full_power'} or not args:
        raise ValueError('请提交建议或模式开关')
    with edit_file(path):
        data = _read(path)
        if 'enabled_full_power' in args:
            if type(args['enabled_full_power']) is not bool:
                raise ValueError('模式开关应为布尔值')
            data['enabled_full_power'] = args['enabled_full_power']
        if 'items' in args:
            data['items'] = _items(args['items'])
        _save(path, data)
    return dict(ok=True, **data)
