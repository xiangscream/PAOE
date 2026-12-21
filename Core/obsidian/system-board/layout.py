"""Local view geometry only. CLI and pointer drags patch the same file, never a TODO."""
import argparse
import json
import math
import os
from pathlib import Path
import tempfile
from contextlib import contextmanager

FILE = Path(__file__).with_name('layout.json')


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


def layout(path=FILE):
    return json.loads(path.read_text('utf8')) if path.exists() else {}


def patch(measured=None, move=None, path=FILE):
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
            nodes[key].update(x=x, y=y, fixed=True)
        with tempfile.NamedTemporaryFile('w', encoding='utf8', dir=path.parent, delete=False) as f:
            json.dump(nodes, f, ensure_ascii=False, allow_nan=False)
        os.replace(f.name, path)
        return nodes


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
    commands=parser.add_subparsers(dest='action',required=True)
    commands.add_parser('layout').add_argument('--near')
    move=commands.add_parser('place')
    move.add_argument('node')
    for opt in ('--x','--y'):
        move.add_argument(opt, type=float, required=True)
    args=parser.parse_args()
    if args.action=='layout':
        rows=layout()
        result=near(rows,args.near) if args.near else rows
    else:
        result=patch(move=(args.node,args.x,args.y))[args.node]
    print(json.dumps(result,ensure_ascii=False))
