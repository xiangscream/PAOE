"""Local view geometry and highlight only. CLI and pointer drags patch files, never a TODO."""
import argparse
import json
import math
import os
from pathlib import Path
import tempfile
from contextlib import contextmanager

def state_dir(data_root: Path) -> Path:
    """Keep view state with this installation. Never write the old plugin files."""
    folder = data_root / 'runtime' / 'system-board'
    folder.mkdir(parents=True, exist_ok=True)
    for name in ('layout.json', 'highlight.json'):
        source = Path(__file__).with_name(name)
        target = folder / name
        if target.exists() or not source.is_file():
            continue
        saved = source.read_bytes()
        try:
            with target.open('xb') as output:
                output.write(saved)
        except FileExistsError:
            # Another view may have already restored or moved the node.
            continue
    return folder


@contextmanager
def editing(path):
    # Short OS lock released even if the writing window exits.
    with path.with_suffix('.lock').open('a+b') as lock:
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def layout(path: Path):
    return json.loads(path.read_text('utf8')) if path.exists() else {}


def patch(measured=None, move=None, *, path: Path, dock=False):
    """A late measurement may update size, never another writer's coordinates."""
    with editing(path):
        nodes = layout(path)
        for item in measured or []:
            key = item['id']
            row = nodes.setdefault(key, dict(x=item['x'], y=item['y'], fixed=False))
            row.update({k:item[k] for k in ('width','height','label','links')})
        if move:
            key,x,y = move
            if not all(math.isfinite(v) for v in (x,y)):
                raise ValueError('坐标须为有限数字')
            if key not in nodes:
                raise ValueError('未找到节点，请先打开画板并读取布局')
            # A returned work follows its existing authors again. Keep x,y
            # for the thin-link view if the shelf no longer fits.
            nodes[key].update(x=x, y=y, fixed=not (dock and key.startswith('work:')))
        with tempfile.NamedTemporaryFile('w', encoding='utf8', dir=path.parent, delete=False) as f:
            json.dump(nodes, f, ensure_ascii=False, allow_nan=False)
        os.replace(f.name, path)
        return nodes


def highlight(nodes=(), note='', clear=False, *, path: Path):
    """Write or clear the local highlight signal without touching layout or tasks."""
    if clear:
        if nodes or note:
            raise ValueError('highlight --clear 不能同时指定节点或备注')
        state = dict(nodes=[], note='')
    else:
        if not isinstance(note, str):
            raise ValueError('备注须为文字')
        picked = []
        for node in nodes:
            if not isinstance(node, str) or not node.strip():
                raise ValueError('节点名不能为空')
            if node not in picked:
                picked.append(node)
        if not picked:
            raise ValueError('至少指定一个节点，或使用 highlight --clear')
        state = dict(nodes=picked, note=note)
    # Each suggestion replaces the last one. Readers only see complete files.
    with tempfile.NamedTemporaryFile('w', encoding='utf8', dir=path.parent, delete=False) as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(f.name, path)
    return state


def near(nodes, key):
    if key not in nodes:
        raise ValueError('未找到该节点')
    center = nodes[key]
    def distance(k):
        row = nodes[k]
        return math.hypot(row['x']-center['x'], row['y']-center['y'])
    return {k:nodes[k] for k in sorted(nodes, key=distance)[:9]}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installation-file',type=Path,
                        default=Path(os.environ.get('PAOS_INSTALLATION_FILE',Path.home()/'.paos/installation.json')))
    commands=parser.add_subparsers(dest='action',required=True)
    commands.add_parser('layout').add_argument('--near')
    move=commands.add_parser('place')
    move.add_argument('node')
    for opt in ('--x','--y'):
        move.add_argument(opt, type=float, required=True)
    mark=commands.add_parser('highlight')
    mark.add_argument('nodes', nargs='*')
    mark.add_argument('--note', default='')
    mark.add_argument('--clear', action='store_true')
    args=parser.parse_args()
    install=json.loads(args.installation_file.read_text('utf-8-sig'))
    folder=state_dir(Path(install['data_root']).expanduser())
    positions=folder/'layout.json'
    if args.action=='layout':
        rows=layout(positions)
        result=near(rows,args.near) if args.near else rows
    elif args.action=='place':
        result=patch(move=(args.node,args.x,args.y),path=positions)[args.node]
    else:
        try:
            result=highlight(args.nodes,args.note,args.clear,path=folder/'highlight.json')
        except ValueError as e:
            parser.error(str(e))
    print(json.dumps(result,ensure_ascii=False))
