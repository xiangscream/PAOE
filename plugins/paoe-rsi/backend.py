"""Project the registered catalogs and the shared friction log without a second index.

A topic is a reading aid, never a root-cause decision. Only an explicit status
in the original counts as open or resolved. Older prose may have neither.
"""
from pathlib import Path
import re
from uuid import NAMESPACE_URL, uuid5

from paos_desktop_library import _file
from paos_desktop_services import _cli
from paos_installation import effective_system_root, load_installation_descriptor, posix_windows_drive_locator
from paos_library import _validate_tool_catalog_file, load_library_roots

COLUMNS = {
    'workflow': ('ID', 'Title', 'Section', 'Status', 'Tags', 'Path'),
    'skill': ('Skill', 'Title', 'Status', 'Uses', '30d', 'Projects', 'Avg value', 'Last used', 'Path'),
    'tool': ('tool_id', '用途', '安装位置（真实路径）', '调用入口', '关键 IO', '依赖环境', '维护者', '可用状态'),
}
THEMES = (
    ('提醒与接续', r'提醒|唤醒|休眠|回合|断线|观察器|\bmint\b'),
    ('职责与交接', r'分工|认领|任务|交接|待办|\btodo\b|改派'),
    ('通信', r'通信|回信|原信|收信|邮件|云桥|入箱|投递|\bmail\b|\bcat\b'),
    ('画板与阅读', r'画板|批注|作品|页面|面板|标题'),
    ('查找与复用', r'检索|目录|方法|索引|经历|技能|\b(?:qmd|skill|workflow)\b'),
    ('安装与发布', r'安装|升级|发行|发布|打包|启动器'),
)


def _table(path, kind):
    """Read just the named table. A pipe in a Markdown cell may be escaped."""
    if not path.is_file():
        return
    header = COLUMNS[kind]
    inside = False
    for raw in path.read_text('utf-8-sig').splitlines():
        line = raw.strip()
        if not line.startswith('|'):
            if inside:
                break
            continue
        cells = tuple(v.strip().replace(r'\|', '|') for v in re.split(r'(?<!\\)\|', line[1:-1]))
        if not inside:
            inside = cells == header
        elif not re.fullmatch(':?-+:?', cells[0]):
            if len(cells) != len(header):
                raise ValueError('目录列数有误 ' + path.name + ' · ' + cells[0])
            yield cells, raw
    if not inside:
        raise ValueError('未找到目录表头 ' + path.name)


def _roots(cfg):
    if not cfg.get('library_roots_config'):
        return {}
    return load_library_roots(Path(cfg['library_roots_config']), validate_roots=False)


def _methods(roots, kind):
    """Only a name in the appropriate catalog can address a document."""
    if kind == 'tool':
        if not roots.get('tool_catalog'):
            return
        path = Path(_validate_tool_catalog_file(roots['tool_catalog']))
        for (key, purpose, location, entry, io, env, owner, status), line in _table(path, kind):
            row = dict(id=key, purpose=purpose, location=location, entry=entry, io=io,
                       environment=env, maintainer=owner, status=status)
            yield row, path, line
        return
    if not roots.get(kind + '_root'):
        return
    root = Path(roots[kind + '_root']).resolve()
    for cells, _ in _table(_file(root, 'CATALOG.md'), kind):
        key, title, *values, name = cells
        path = _file(root, name.replace('\\', '/'))
        row = dict(id=key, title=title, path=str(path))
        if kind == 'workflow':
            section, status, tags = values
            row.update(section=section, status=status, tags=[s.strip() for s in tags.split(',') if s.strip()])
        else:
            status, uses, month, projects, value, last = values
            row.update(status=status, uses=int(uses), uses_30d=int(month), projects=int(projects),
                       avg_value=float(value) if value else None, last_used=last)
        yield row, path, None


def _log(cfg):
    # Match task friction exactly. A pre-existing System log keeps priority
    # when the installation later gains a named Rooter.
    root = effective_system_root(cfg)
    if cfg.get('rooter_home') and not (root/'FRICTIONS.md').exists():
        root = Path(posix_windows_drive_locator(cfg['rooter_home']))
    return _file(root, 'FRICTIONS.md')


def _topics(title, body):
    named = re.search(r'^(?:主题|同因)[：:]\s*(.+)$', body, re.M)
    if named:
        return [named[1].strip()]
    return [tag for tag, pattern in THEMES if re.search(pattern, title, re.I)] or ['未归类']


def _status(text):
    matches = re.findall(r'^(?:状态[：:]\s*|\[)(已解决|已修复|已关闭|已办|待处理|未解决|待复核|open|resolved)(?:\]|$|[，。 ])',
                         text, re.I | re.M)
    if not matches:
        return 'unknown'
    return 'resolved' if matches[-1].lower() in ('已解决', '已修复', '已关闭', '已办', 'resolved') else 'open'


def _entries(path):
    """Keep section boundaries and the original quote, including later annotations."""
    if not path.is_file():
        return
    log = path.read_text('utf-8-sig')
    seen = {}
    for match in re.finditer(r'^## (.+?)\n(.*?)(?=^## |\Z)', log, re.M | re.S):
        heading, content = match.groups()
        body = re.sub(r'^> ?', '', content, flags=re.M).strip()
        who = re.fullmatch(r'(\d{4}-\d\d-\d\d)T\S+\s*·\s*(.+)', heading)
        title = heading
        if who and body:
            title = re.split(r'[。\n]', body, maxsplit=1)[0][:100]
        day = re.search(r'\d{4}-\d\d-\d\d|\d{1,2} *月 *\d{1,2} *日', heading)
        if not day:
            day = re.match(r'\d{4}-\d\d-\d\d|\d{1,2} *月 *\d{1,2} *日', body)
        # Imported hand-written sections have no stored IDs. An append should
        # not change an earlier link, even for two entries in the same second.
        signature = heading + '\n' + title
        seen[signature] = seen.get(signature, 0) + 1
        key = uuid5(NAMESPACE_URL, signature + '#' + str(seen[signature])).hex
        row = dict(id=key, title=title, source=who[2] if who else path.name,
                   date=day[0] if day else '', summary=body[:400], tags=_topics(title, body),
                   status=_status(heading + '\n' + body))
        yield row, match[0].rstrip()


def _frictions(path):
    items = [row for row, _ in _entries(path)][::-1]
    groups = {}
    for item in items:
        groups.setdefault(item['tags'][0], []).append(item)
    clusters = [dict(theme=k, count=len(v), items=v) for k, v in groups.items()]
    counts = {s + '_count': sum(row['status'] == s for row in items) for s in ('open', 'resolved', 'unknown')}
    return dict(total=len(items), items=items, clusters=sorted(clusters, key=lambda c: -c['count']), **counts)


def _overview(cfg):
    roots = _roots(cfg)
    data = {k + 's': [row for row, _, _ in _methods(roots, k)] for k in COLUMNS}
    frictions = _frictions(_log(cfg))
    summary = {f'active_{k}': sum(row['status'] == 'active' for row in data[k])
               for k in ('workflows', 'skills')}
    summary.update(retired_methods=sum(row['status'] == 'retired' for k in ('workflows', 'skills')
                                       for row in data[k]),
                   open_frictions=frictions['open_count'])
    return dict(ok=True, **data, frictions=frictions, rsi_summary=summary)


def _doc(cfg, kind, key):
    if kind == 'friction':
        path = _log(cfg)
        for row, block in _entries(path):
            if row['id'] == key:
                return dict(ok=True, title=row['title'], path=str(path), text=block)
    elif kind in COLUMNS:
        for row, path, line in _methods(_roots(cfg), kind):
            if row['id'] == key:
                text = line if line is not None else path.read_text('utf-8-sig')
                return dict(ok=True, title=row.get('title', key), path=str(path), text=text)
    raise FileNotFoundError('目录中没有这份原件')


def _submit(ctx, cfg, args):
    home = args.get('home') or 'Human'
    if any(not isinstance(args[k], str) for k in ('title', 'detail')) or not isinstance(args.get('source_ref', ''), str):
        raise ValueError('标题、现象与出处请用文本')
    title, detail = args['title'].strip(), args['detail'].replace('\r\n', '\n').strip()
    if (not re.fullmatch(r'(?:S[0-9]{3,}|rooter-[0-9]+|[Hh]uman)', home)
            or not title or not detail or len(title.splitlines()) != 1):
        raise ValueError('请提供工位、单行标题和具体问题')
    path = _log(cfg)
    body = f"{title}\n{detail}\n状态：待处理"
    if args.get('source_ref'):
        body += '\n出处：' + ' '.join(args['source_ref'].splitlines())
    result = _cli(ctx.installation, 'task', 'friction', home, '--body', '-', body=body)
    if not result['ok']:
        return result
    # Match the actual CLI quote, not the last line of a concurrently edited log.
    for row, block in reversed(list(_entries(path))):
        quote = re.sub(r'^> ?', '', block.partition('\n')[2], flags=re.M).strip()
        if row['source'] == home and quote == body:
            return dict(ok=True, entry=row)
    raise ValueError('已追加，未能定位刚才的原文。请核对摩擦表，勿重复提交。')


def handle(ctx, method, route, args, *, extension):
    """Read the selected installation's sources. Only friction can write, via the CLI."""
    cfg = load_installation_descriptor(ctx.installation)
    if method == 'GET' and route == 'overview':
        return _overview(cfg)
    if method == 'GET' and route == 'doc':
        return _doc(cfg, args['kind'], args['id'])
    if method == 'POST' and route == 'friction':
        return _submit(ctx, cfg, args)
    raise FileNotFoundError
