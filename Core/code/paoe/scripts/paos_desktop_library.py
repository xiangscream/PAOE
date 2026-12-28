"""Selected memory articles and named library methods for the standalone shell."""
from argparse import Namespace
from pathlib import Path
import json
import re
from urllib.parse import unquote

from paos_installation import load_installation_descriptor
from paos_library import load_library_roots, parse_frontmatter
from paos_memory import GROUPS, execute_memory, memory_root

MENUS = {
    'workflow': ('Workflow流程库.md', '| 任务场景 | 首选入口与关键阶段直达 |'),
    'skill': ('Skill技能库.md', '## 现行 active Skill'),
    'tool': ('Tool工具库.md', '| 当前想做什么 | 工具说明页 |'),
}


def _file(root: Path, name: str, suffix='.md') -> Path:
    if name.startswith(('//', '\\\\')):
        raise ValueError('不读取共享路径')
    path = root / name
    if (not path.is_relative_to(root) or '..' in path.parts or path.suffix.lower() != suffix
            or any(':' in part for part in path.relative_to(root).parts)
            or path.resolve() != path):
        raise ValueError('原件超出登记范围')
    return path


def memory_file(installation, name):
    root, _ = memory_root(installation)
    path = _file(root, name)
    relative = path.relative_to(root)
    if (relative.parts[0] not in GROUPS and name not in ('HOME.md', 'HISTORY.md')
            and path not in {root/'HOME.md', root/'HISTORY.md'}):
        raise ValueError('只读已收录的经历')
    if any(p.startswith('.') for p in relative.parts):
        raise ValueError('不读取隐藏文件')
    return path


def memory_search(installation, query, exact, readonly):
    args = Namespace(project='', date=None, exact=query if exact else '',
                     query='' if exact else query, refresh=False, view='all', limit=5)
    return execute_memory(args, installation, readonly=readonly)


def _curated(kind, root, menu):
    """The same public menu fields used by system-board/methods.mjs."""
    start = MENUS[kind][1]
    active = False
    pattern = {'workflow': r'Workflows/(wf-[a-z0-9-]+)\.md',
               'skill': r'([a-z0-9-]+)/[\w-]+\.md', 'tool': r'([a-z0-9-]+)\.md'}[kind]
    for line in menu.splitlines():
        if not active:
            active = line.startswith(start)
            continue
        if line.startswith('## ') or (kind != 'skill' and not line.startswith('|')):
            break
        match = re.match(r'^- \[([^\]]+)\]\(([^)]+)\)' if kind == 'skill'
                         else r'^\| ([^|]+) \| \[([^\]]+)\]\(([^)]+)\)', line)
        if not match or (kind == 'workflow' and not match[1].startswith('**WF-')):
            continue
        title, target = match.groups()[-2:]
        name = unquote(target)
        parsed = re.fullmatch(pattern, name)
        if not parsed:
            raise ValueError('分类入口无效：' + title)
        ident = parsed[1]
        label = ident if kind == 'skill' else re.sub('[*\x60]', '', match[1])
        file = _file(root, ident + '/SKILL.md' if kind == 'skill' else name)
        yield dict(kind=kind, id=ident, title=title, description=label,
                   path=str(file)), _file(root, name) if kind == 'skill' else None


def _entries(kind, cfg):
    if kind == 'tool':
        workflow, skill = Path(cfg['workflow_root']).resolve(), Path(cfg['skill_root']).resolve()
        root = workflow.parent/'tool'
        if workflow.name != 'workflow' or skill != workflow.parent/'skill':
            root = None
    else:
        if not cfg.get(kind + '_root'):
            return []
        root = Path(cfg[kind + '_root']).resolve()
    if root is not None:
        menu = _file(root, MENUS[kind][0])
        if menu.is_file():
            items = list(_curated(kind, root, menu.read_text('utf-8-sig')))
            if not items or len({r['id'] for r, _ in items}) != len(items):
                raise ValueError('分类为空或有重复入口：' + kind)
            return items
    if kind == 'tool':
        tool = cfg.get('tool_catalog')
        return [(dict(kind=kind, id='local', title='本机工具目录', description='', path=tool), None)] if tool else []
    catalog = _file(root, '.paos/catalog.json', '.json')
    if not catalog.is_file():
        return []
    source = json.loads(catalog.read_text('utf-8-sig'))
    if source['kind'] != kind:
        raise ValueError('分类与目录不一致')
    return [(dict(kind=kind, id=item['id'], title=item['title'], description=item.get('description', ''),
                  path=str(_file(root, item['relative_path']))), None)
            for item in source['items'] if item['status'] == 'active']


def methods(installation, kind, ident=''):
    cfg = load_library_roots(Path(load_installation_descriptor(installation)['library_roots_config']),
                             validate_roots=False)
    if kind == 'registered':
        address = cfg.get('tool_catalog')
        return dict(ok=True, path=address or '', body=Path(address).read_text('utf-8-sig') if address else '')
    if kind not in MENUS:
        raise ValueError('未知分类')
    items = _entries(kind, cfg)
    if not ident:
        return dict(ok=True, items=[row for row, _ in items])
    for row, link in items:
        if row['id'] != ident:
            continue
        if link and not re.search(r'\((?:\./)?SKILL\.md[)#]', link.read_text('utf-8-sig')):
            raise ValueError('技能入口不指向当前正文')
        text = Path(row['path']).read_text('utf-8-sig')
        meta = parse_frontmatter(text)
        if not text.strip() or meta.get('status', 'active') != 'active':
            raise ValueError('原件为空或已停用')
        if kind != 'tool':
            if meta.get('id') != ident:
                raise ValueError('原件身份已变动')
            text = re.sub(r'^---\n.*?\n---(?:\n|$)', '', text, count=1, flags=re.S)
        return dict(ok=True, path=row['path'], body=text)
    raise FileNotFoundError('当前目录没有这项方法')
