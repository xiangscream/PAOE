"""Collect references once and link each source from one EXM learning day.

The original stays on the platform, local disk or NAS. The asset record and
editable note describe it. Images and timed subtitles belong under derived/.
A new selection at a different time belongs to that same asset.
"""
from contextlib import ExitStack
from datetime import datetime
from html import escape
import json
import os
from pathlib import Path, PureWindowsPath
from threading import Lock
import re
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import NAMESPACE_URL, uuid4, uuid5

from paos_desktop_library import _file
from paos_desktop_services import preferences, update_preferences
from paos_desktop_setup import local_folder, project_view, records
from paos_installation import effective_system_root, load_installation_descriptor
from paos_library import _atomic_write_text, load_library_roots
from paos_local_writer import BusyWriter, edit_file
from paos_memory import memory_root
from paos_plugin_host import local_path as _inside, read_json

from . import bili_access, media, sync, xhs_video

PLATFORMS = ('bilibili', 'xiaohongshu')
SOURCES = (*PLATFORMS, 'youtube', 'web', 'local')
VIDEO = {'.mov', '.mkv', '.mp4', '.avi', '.webm', '.m4v', '.mts', '.m2ts', '.mpg', '.mpeg',
         '.insv', '.360', '.wmv', '.flv', '.ts', '.mxf', '.hevc', '.m3u8'}
PRIVATE = {'xsec_token', 'xsec_source', 'access_token', 'token', 'auth', 'auth_key', 'signature',
           'session', 'sessionid', 'api_key', 'key', 'sig', 'share_token', 'spm_id_from', 'fbclid'}


def _now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _text(value, limit=10000):
    if not isinstance(value, str) or len(value) > limit or '\0' in value:
        raise ValueError('请检查文本格式或长度')
    return value.strip()


def _settings(ctx):
    return _inside(ctx.data/'runtime/desktop/paoe-intake/config.json')


def _roots(ctx):
    cfg = read_json(_settings(ctx))
    workspace = effective_system_root(load_installation_descriptor(ctx.installation)).parent
    root = Path(cfg.get('assets_root', workspace/'Assets'))
    exm, _ = memory_root(ctx.installation)
    return _inside(root/'intake'), _inside(exm/'Intake')


def _projects(ctx):
    return [dict(id=r['id'], name=project_view(r)['name']) for r in records(ctx.installation)]


def _config(ctx, args):
    if not args or set(args) - {'assets_root', 'bilibili_folders', 'selected_folders'}:
        raise ValueError('请设置本机资产目录或收藏夹')
    changes = {}
    if 'assets_root' in args:
        folder = local_folder(args['assets_root'])
        root, exm = _roots(ctx)
        cfg = load_installation_descriptor(ctx.installation)
        libraries = _library(ctx)
        protected = [effective_system_root(cfg), ctx.data, exm.parent,
                     *(Path(r['root_path']) for r in records(ctx.installation)),
                     *(Path(libraries[name]) for name in ('workflow_root', 'skill_root') if libraries.get(name))]
        if any(folder.is_relative_to(p) for p in protected):
            raise ValueError('资产目录请放在项目、资料库和运行数据之外')
        if folder != root.parent and any(root.glob('*/*/asset.json')):
            raise ValueError('已有母本，请先迁移原目录，避免重复收录')
        changes['assets_root'] = str(_inside(folder/'intake').parent)
    ids = args.get('bilibili_folders', args.get('selected_folders', []))
    if not isinstance(ids, list) or any(not re.fullmatch(r'toview|[1-9][0-9]{0,19}', str(x)) for x in ids):
        raise ValueError('请传入收藏夹编号列表')
    if 'bilibili_folders' in args or 'selected_folders' in args:
        changes['bilibili_folders'] = list(dict.fromkeys(map(str, ids)))
    update_preferences(_settings(ctx), changes)
    return dict(ok=True, config=read_json(_settings(ctx)))


def _identity(raw, *, web_only=False):
    """Use a platform ID where available. Generic and local IDs are stable URI names.

    A local reference is always lexical. Never contact an SMB host or probe a
    local file submitted in a clipping. The extension may only submit web URLs.
    """
    raw = _text(raw, 8192)
    if not raw or any(ord(c) < 32 for c in raw):
        raise ValueError('请提供链接或视频路径')
    if re.fullmatch('BV[A-Za-z0-9]{10}', raw) and not web_only:
        raw = 'https://www.bilibili.com/video/' + raw
    ref = PureWindowsPath(raw)
    if not web_only and ref.is_absolute():
        if (raw.startswith(('\\\\?\\', '\\\\.\\')) or '..' in ref.parts
                or ref.suffix.lower() not in VIDEO or ':' in raw[len(ref.drive):]):
            raise ValueError('请提供本地或 NAS 视频的绝对路径')
        return 'local', uuid5(NAMESPACE_URL, str(ref).casefold()).hex, str(ref)
    url = urlsplit(raw)
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username is not None
            or '\\' in raw or ' ' in url.netloc):
        raise ValueError('需要不含账号凭据的 HTTP 或 HTTPS 链接')
    domain = url.hostname.lower()
    query = parse_qs(url.query)
    if domain in ('bilibili.com', 'www.bilibili.com', 'm.bilibili.com'):
        found = re.fullmatch(r'/video/(BV[A-Za-z0-9]{10})/?', url.path)
        if found:
            return 'bilibili', found[1], 'https://www.bilibili.com/video/' + found[1]
    if domain in ('xiaohongshu.com', 'www.xiaohongshu.com', 'm.xiaohongshu.com'):
        found = re.fullmatch(r'/(?:explore|discovery/item|user/profile/[\w-]+)/([a-zA-Z0-9_-]{6,64})/?', url.path)
        if found:
            return 'xiaohongshu', found[1], 'https://www.xiaohongshu.com/explore/' + found[1]
    if domain in ('www.youtube.com', 'youtube.com', 'm.youtube.com', 'youtu.be', 'music.youtube.com'):
        key = query.get('v', [''])[0] if url.path == '/watch' else ''
        if domain == 'youtu.be' or url.path.startswith(('/shorts/', '/embed/', '/live/')):
            key = url.path.strip('/').split('/')[-1]
        if re.fullmatch('[A-Za-z0-9_-]{11}', key):
            return 'youtube', key, 'https://www.youtube.com/watch?v=' + key
    fields = [(k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
              if k.lower() not in PRIVATE and not k.lower().startswith(('utm_', 'x-amz-', 'x-goog-'))]
    clean = urlunsplit((url.scheme, url.netloc.lower(), url.path or '/', urlencode(fields), ''))
    return 'web', uuid5(NAMESPACE_URL, clean).hex, clean


def _clip(args, platform, url):
    clip = {key: media.without_access(_text(args.get(key, ''), 4000 if key == 'excerpt' else 10000))
            for key in ('selection_text', 'excerpt', 'note')}
    query = parse_qs(urlsplit(args['input']).query) if platform in ('bilibili', 'youtube') else {}
    part = query.get('p', [''])[0]
    if 'part' in args:
        if platform != 'bilibili' or type(args['part']) is not int or not 1 <= args['part'] <= 99999:
            raise ValueError('分 P 应为 B 站视频的正整数分段号')
        part = str(args['part'])
    if platform == 'bilibili' and re.fullmatch('[1-9][0-9]{0,4}', part):
        clip['part'] = int(part)
        url += '?p=' + part
    sec = args.get('timestamp_sec')
    if sec is None and query.get('t'):
        raw = query['t'][0].removesuffix('s')
        if re.fullmatch('[0-9]{1,9}', raw):
            sec = int(raw)
    if sec is not None:
        if type(sec) not in (int, float) or not 0 <= sec < 1_000_000_000:
            raise ValueError('时间点必须是非负秒数')
        clip['timestamp_sec'] = int(sec)
        if platform in ('bilibili', 'youtube'):
            url += ('&' if '?' in url else '?') + 't=' + str(int(sec))
        elif platform == 'local':
            url = PureWindowsPath(url).as_uri() + '#t=' + str(int(sec))
    if 'timestamp_sec' in clip or 'part' in clip or any(clip.values()):
        return dict(clip, url=url)
    return None


def _terms(text):
    return set(re.findall(r'[a-z][a-z0-9-]+|[\u3400-\u9fff]{2,}', text.casefold()))


def _library(ctx):
    cfg = load_installation_descriptor(ctx.installation)
    if not cfg.get('library_roots_config'):
        return {}
    return load_library_roots(Path(cfg['library_roots_config']), validate_roots=False)


def _suggestions(ctx, item, hint):
    """Offer transparent matches only. An association never creates an assignment."""
    text = ' '.join([item['title'], item.get('section', ''), *item['tags']]).casefold()
    projects = _projects(ctx)
    if hint and not any(p['id'] == hint for p in projects):
        raise ValueError('所选项目没有登记')
    result = []
    for project in projects:
        terms = sorted(t for t in _terms(project['name']) if t in text)
        if project['id'] == hint or terms:
            reason = '手选关联' if project['id'] == hint else '标题或标签包含 ' + terms[0]
            result.append(dict(project_id=project['id'], label=project['name'], reason=reason))
    roots = _library(ctx)
    if roots.get('skill_root'):
        path = _file(Path(roots['skill_root']), '.paos/catalog.json', '.json')
        for skill in preferences(path).get('items', []):
            if skill.get('status') != 'active':
                continue
            terms = sorted(t for t in skill.get('tags', []) if len(t) >= 2 and t.casefold() in text)
            if terms:
                result.append(dict(project_id='', skill_id=skill['id'], label=skill['title'],
                                   reason='技能关键词 ' + terms[0]))
    return result


def _folder(root, asset_id):
    platform, _, key = _text(asset_id, 120).partition(':')
    if platform not in SOURCES or not re.fullmatch(r'[a-zA-Z0-9_-]{6,64}', key):
        raise ValueError('收藏编号无效')
    return _inside(root/platform/key)


def _record(folder):
    item = read_json(_inside(folder/'asset.json'))
    if item and item.get('asset_id') != folder.parent.name + ':' + folder.name:
        raise ValueError('母本编号与目录不符')
    if item:
        _defaults(item)
        if item.get('video_status') == 'ready' and (
                item.get('video_file') != xhs_video.FILE or not _inside(folder/xhs_video.FILE).is_file()):
            item.update(video_status='unavailable', video_file='', capture_status='partial')
    return item


def _defaults(item):
    # Older records remain readable without rewriting them during a preview.
    for key, value in (('intake_stage', 'archived'), ('cover_file', ''),
                       ('transcript_status', 'none'), ('distill_status', 'pending'),
                       ('body_status', 'missing'), ('xsec_url', '')):
        item.setdefault(key, value)
    if item.get('platform') == 'xiaohongshu':
        item.setdefault('note_type', 'unknown')
        item.setdefault('video_status', 'unavailable')
        item.setdefault('video_file', '')
        if item.get('capture_status') == 'complete' and item['video_status'] not in ('ready', 'no_video'):
            item['capture_status'] = 'partial'
    if (item.get('platform') == 'bilibili' and item['transcript_status'] == 'ready'
            and not item.get('transcript_source')):
        # Old versions copied the requested cid, regardless of the response.
        # Reading an old asset must not rewrite it or certify that transcript.
        item.update(transcript_status='unverified', transcript_reason='这份旧字幕还没核对到当前分集，暂不引用')
        item['subtitles'] = []
        item.pop('transcript_file', None)
        item.pop('transcript_cid', None)


def _enrich(item, args):
    """Merge explicit page facts. Never replace a more complete platform record."""
    author = media.without_access(_text(args.get('author', ''), 250))
    tags = args.get('tags', [])
    images = args.get('images', [])
    if not isinstance(tags, list) or len(tags) > 100:
        raise ValueError('标签请使用最多 100 项的数组')
    if not isinstance(images, list) or len(images) > 64:
        raise ValueError('图片请使用最多 64 项的数组')
    if images and item['platform'] != 'xiaohongshu':
        raise ValueError('只有小红书笔记接受公开图集')
    changes = {}
    if author and not item.get('author'):
        changes['author'] = ' '.join(author.splitlines())
    additions = [media.without_access(_text(tag, 120).lstrip('#').strip()) for tag in tags]
    if any(additions):
        changes['tags'] = list(dict.fromkeys([*item['tags'], *filter(None, additions)]))
    if images:
        clean = [media.public_url(url, 'xiaohongshu') for url in images]
        changes['images'] = list(dict.fromkeys([*item.get('images', []), *clean]))[:64]
        if not item.get('cover'):
            changes['cover'] = clean[0]
    if item['platform'] == 'xiaohongshu':
        link = media.open_link(args['input'], item['url'])
        if link:
            changes['xsec_url'] = link
    excerpt = media.without_access(_text(args.get('excerpt', ''), 4000))
    if excerpt and item['body_status'] != 'ready' and len(excerpt) > len(item['summary']):
        changes.update(summary=excerpt, body_status='excerpt')
    if all(item.get(k) == v for k, v in changes.items()):
        return False
    item.update(changes)
    return True


def _image_status(folder, item, files=()):
    cover = item['cover_file']
    issues = media.image_issues(folder, cover, files)
    if (item['platform'] == 'xiaohongshu' and issues.get(cover) in ('protected', 'missing')
            and media.has_preview(folder, item)):
        item['cover_preview'] = True
        del issues[cover]
    item['image_issues'] = issues


def _detail(ctx, asset_id):
    folder = _folder(_roots(ctx)[0], asset_id)
    item = _record(folder)
    if not item:
        raise FileNotFoundError('未找到这份收藏')
    if item['intake_stage'] == 'candidate':
        # Before approval the visible card is the only record. The preview
        # is generated on demand, with no note, learning entry or deep read.
        note = '# ' + _plain(item['title']) + '\n\n' + _quote(item['author']) + '\n\n' + _quote(item['summary'])
    else:
        note = _inside(folder/'note.md').read_text('utf-8-sig')
    derived = _inside(folder/'derived')
    files = []
    for directory in (derived, _inside(derived/'images')):
        if directory.is_dir():
            files.extend(p.relative_to(folder).as_posix() for p in sorted(directory.iterdir())
                         if not p.name.startswith('.') and p.resolve() == p and p.is_file())
    if item['platform'] == 'bilibili':
        current = item.get('transcript_file', '')
        files = [f for f in files if not f.startswith('derived/subtitles.')
                 or f in (current, current.removesuffix('.txt')+'.json')]
        item['derived'] = [d for d in item['derived'] if d.get('path') in files]
    _image_status(folder, item, files)
    return dict(ok=True, item=item, note=note, derived=files, asset_dir=str(folder))


def _plain(text):
    # Source excerpts are data. Do not turn page-supplied markup into embeds,
    # internal links, note headings or asset markers in the user's vault.
    return re.sub(r'([\\\[\]*_\x60|#])', r'\\\1', escape(media.without_access(text), quote=False))


def _quote(text):
    return '\n'.join('> ' + _plain(line) for line in text.splitlines())


def _outline(item, folder, *, daily):
    """Keep evidence and interpretation distinct. A saved page does not prove review."""
    link = item['url'] if item['platform'] != 'local' else PureWindowsPath(item['original_ref']).as_uri()
    title = _plain(' '.join(item['title'].splitlines()))
    identity = item['platform'] + ' · ' + item['item_id']
    if daily:
        identity += f" · [母本笔记](<{(folder/'note.md').as_uri()}>)"
    if item.get('duration'):
        identity += f" · 时长 {item['duration']} 秒"
    evidence = '已读取收藏卡片和可用元数据。' if item.get('collected_source') else '已登记来源。'
    # EXM associates a heading with its own paragraphs. Put the source
    # identity under the title so searching for the title can return this block.
    if item['body_status'] == 'ready':
        evidence = '已读到笔记正文。'
    elif item['body_status'] == 'excerpt':
        evidence = '仅收录页面摘录。'
    elif item['transcript_status'] == 'ready':
        evidence = '已保存带时间码的字幕。'
    lines = [f"## {title}", '', identity, '', '### 原件身份与覆盖实证', '',
             f"[打开原件](<{link.replace('>', '%3E')}>)",
             '', _quote(' · '.join(filter(None, [item['author'], item.get('section'), *item['tags']]))),
             _quote(item['summary']), '', evidence + '原文与画面覆盖范围待核。', '',
             '' if daily else _references(item), '',
             '### 上下因果链与取舍权衡', '', '待回到原文或时间码，记录条件、选择与后果。', '',
             '### 隐形规则与心智模型', '', '待核对作者如何判断，以及判断适用的条件。', '',
             '### 原话实证与 ZRX 收藏动因推测', '', '待补原话与出处。收藏动因待确认。', '',
             '### 实际侧落脚点（15–60 分钟最小可上手验证）', '',
             '深读后选一个现有项目，写下可动手的输入、只改哪一处、怎样对照和验收。', '']
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines))


def _references(item):
    evidence = []
    for file in item['derived']:
        if file.get('kind') == 'video':
            evidence.append(f"[本地视频](<{file['path']}>)")
        if file.get('kind') == 'transcript':
            evidence.append(f"[分段字幕](<{file['path']}>)")
    cached = [v['path'] for v in item['derived'] if v.get('kind') == 'image']
    urls = cached or item.get('images', [])
    for index, link in enumerate(urls, 1):
        if link.startswith('derived/images/') or link.startswith('https://'):
            evidence.append(f"[图 {index}](<{link.replace('>', '%3E')}>)")
    return ' · '.join(evidence)


def _append_once(path, marker, body, heading):
    """Append a complete block once. Preserve human changes and recover partial saves."""
    with edit_file(path):
        before = path.read_bytes() if path.is_file() else b''
        if marker.encode('utf8') in before:
            return
        block = ('' if before else heading + '\n') + '\n' + body.strip() + '\n\n' + marker + '\n'
        if before and not before.endswith(b'\n'):
            block = '\n' + block
        # A hand-edited note can use a BOM, CRLF and meaningful trailing spaces.
        # Append a new block without normalizing any existing bytes.
        with path.open('ab') as file:
            file.write(block.encode('utf8'))


def _notes(item, folder, day):
    note = _inside(folder/'note.md')
    outline = _outline(item, folder, daily=False)
    marker = '<!-- asset_id=' + item['asset_id'] + ' -->'
    _append_once(note, marker, outline + '\n### 衍生档\n\n[打开可再生衍生目录](<derived/>)',
                 '# 收藏原件')
    for clip in item['clips']:
        parts = [_quote(clip[k]) for k in ('selection_text', 'excerpt', 'note') if clip[k]]
        if 'timestamp_sec' in clip or 'part' in clip:
            segment = f"第 {clip['part']} 部分 " if 'part' in clip else ''
            second = f"第 {clip['timestamp_sec']} 秒" if 'timestamp_sec' in clip else ''
            parts.insert(0, f"[{segment}{second}](<{clip['url']}>)")
        _append_once(note, '<!-- clip=' + clip['id'] + ' -->',
                     '### 本次摘录\n\n' + '\n\n'.join(parts), '# 收藏原件')
    _append_once(day, marker, _outline(item, folder, daily=True), '# 收藏与学习轨迹 · ' + day.name[:10])


def _replace_track(folder, item, metadata, stage):
    """Supersede generated tracks only. Never delete or edit a user's prose.

    An old track may have the same language and filename as a corrected one.
    Keep superseded bytes outside the active reader; never reuse a stale path
    when the player supplies no verifiable replacement.
    """
    prior = folder/'derived'/('.previous-'+uuid4().hex)
    kept = []
    for entry in item['derived']:
        name = entry.get('path', '')
        if (entry.get('kind') not in ('transcript', 'subtitle_json') or
                not re.fullmatch(r'derived/subtitles\.[a-zA-Z0-9_-]{1,32}\.(txt|json)', name)):
            kept.append(entry)
            continue
        path = _inside(folder/name)
        if path.is_file():
            incoming = stage/name
            if incoming.is_file() and path.read_bytes() == incoming.read_bytes():
                continue
            prior.mkdir(exist_ok=True)
            with edit_file(path):
                os.replace(path, prior/path.name)
    item['derived'] = kept
    for key in ('transcript_file', 'transcript_cid', 'transcript_source', 'transcript_reason',
                'transcript_status', 'subtitles'):
        item.pop(key, None)
        if key in metadata:
            item[key] = metadata[key]


def _install_media(folder, item, stage, now):
    """Publish complete files only, keeping independent derivatives and notes intact."""
    known = {entry['path']: entry for entry in item['derived']}
    for staged in sorted(stage.rglob('*')):
        if not staged.is_file():
            continue
        name = staged.relative_to(stage).as_posix()
        target = _inside(folder/name)
        with edit_file(target):
            if name == xhs_video.FILE:
                # Windows rename refuses an original supplied during the download.
                staged.rename(target)
            else:
                os.replace(staged, target)
        if name.startswith('derived/images/'):
            kind = 'image'
        elif name.startswith('derived/cover.'):
            kind = 'cover'
        elif name == xhs_video.FILE:
            kind = 'video'
        elif name.endswith('.txt'):
            kind = 'transcript'
        else:
            kind = 'subtitle_json'
        known[name] = dict(kind=kind, path=name, created_at=now)
    item['derived'] = list(known.values())


def _save(ctx, args, metadata=None, *, stage=None, extension=False):
    platform, key, ref = _identity(args['input'], web_only=extension)
    asset_id = f'{platform}:{key}'
    root, exm = _roots(ctx)
    folder = _folder(root, asset_id)
    path = _inside(folder/'asset.json')
    derived = _inside(folder/'derived')
    clip = _clip(args, platform, ref)
    _inside(folder/'note.md')
    if type(args.get('route_to_guapi', False)) is not bool:
        raise ValueError('是否交给瓜皮需用布尔值')
    title = media.without_access(' '.join(_text(args.get('title', ''), 1000).splitlines()))
    hint = _text(args.get('project_hint', ''), 120)
    now = _now()
    candidate = metadata is not None and metadata.get('intake_stage') == 'candidate'
    with edit_file(path):
        item = _record(folder)
        added = not item
        pending = bool(item and item['intake_stage'] == 'candidate')
        if candidate and item and not pending:
            # An approval or manual clip from another window already won.
            return dict(ok=True, added=0, skipped=1, promoted=False, item={k: v for k, v in item.items()
                        if k != 'xsec_url'}, exm_file='', asset_dir=str(folder))
        if added:
            item = dict(asset_id=asset_id, platform=platform, item_id=key, url=ref, original_ref=ref,
                        title=title or ref, author='', folder_name='', section='', tags=[], summary='',
                        collected_at=now, synced_at=now, clips=[], derived=[], suggested_uses=[],
                        exm_ref='Intake/' + now[:10] + '-收藏与学习轨迹.md')
            _defaults(item)
        if candidate:
            item.update(intake_stage='candidate', exm_ref='')
        elif pending:
            item.update(intake_stage='archived', exm_ref='Intake/' + now[:10] + '-收藏与学习轨迹.md')
        enriched = _enrich(item, args)
        hydrated = metadata is not None
        supplement = False
        if hydrated:
            # Imported snippets are not a verified full note. Preserve richer
            # prior fields when a platform supplies only a partial card.
            supplement = not added and not pending and item.get('capture_status') != 'complete'
            if platform == 'bilibili' and 'transcript_status' in metadata:
                if item['transcript_status'] == 'ready' and metadata['transcript_status'] != 'ready':
                    # A forced refresh or transient denial cannot downgrade
                    # the verified recording that the user's note references.
                    metadata = {k: v for k, v in metadata.items()
                                if not k.startswith('transcript_') and k != 'subtitles'}
                else:
                    _replace_track(folder, item, metadata, stage)
            for name, value in metadata.items():
                if name == 'summary' and metadata.get('body_status') != 'ready' and len(value) < len(item['summary']):
                    continue
                if name == 'tags':
                    value = list(dict.fromkeys([*item['tags'], *value]))
                if value not in ('', None, []) or not item.get(name):
                    item[name] = value
            if not candidate:
                item['collected_source'] = platform
        named = bool(title and title != ref and item['title'] == ref)
        if named:
            item['title'] = title
        new_clip = bool(clip and not any(all(old.get(k) == v for k, v in clip.items())
                                        for old in item['clips']))
        if new_clip:
            item['clips'].append(dict(clip, id=uuid4().hex, created_at=now))
        linked = bool(hint and hint != item.get('project_hint'))
        if linked:
            item['project_hint'] = hint
        if added or linked or hydrated or named or enriched:
            item['suggested_uses'] = _suggestions(ctx, item, item.get('project_hint', ''))
        derived.mkdir(exist_ok=True)
        if stage is not None:
            _install_media(folder, item, stage, now)
        if candidate:
            item['synced_at'] = now
            _atomic_write_text(path, json.dumps(item, ensure_ascii=False, indent=2) + '\n')
            return dict(ok=True, added=int(added), skipped=int(not added), promoted=False, exm_file='',
                        asset_dir=str(folder), item={k: v for k, v in item.items() if k != 'xsec_url'})
        day = exm.parent/item['exm_ref']
        if day.parent != exm or not re.fullmatch(r'\d{4}-\d\d-\d\d-收藏与学习轨迹\.md', day.name):
            raise ValueError('经历引用不在收藏目录')
        _inside(day)
        # Finish the human-readable sources before marking a synced item
        # complete. An interrupted collection must be discoverable on retry.
        if hydrated:
            _notes(item, folder, day)
            if supplement:
                extra = '\n\n'.join(['### 原件身份与覆盖实证 · 同步补读', _quote(item['summary']),
                                      _references(item)])
                _append_once(folder/'note.md', '<!-- sync=' + asset_id + ':' + item['capture_status'] + ' -->',
                             extra, '# 收藏原件')
        if added or pending or new_clip or linked or hydrated or named or enriched:
            item['synced_at'] = now
            _atomic_write_text(path, json.dumps(item, ensure_ascii=False, indent=2) + '\n')
        if not hydrated:
            _notes(item, folder, day)
    result = dict(ok=True, added=int(added), skipped=int(not added), excerpt_added=new_clip,
                  asset_dir=str(folder), exm_file=str(day), routed=False, promoted=pending)
    if args.get('route_to_guapi'):
        # A new clipping cannot speak for the coordinator or for the reader.
        # An unavailable recipient must not undo an already saved original.
        summary = args.get('note') or args.get('selection_text') or args.get('excerpt') or item['title']
        payload = dict(id=asset_id, title=item['title'][:100], summary=media.without_access(' '.join(summary.splitlines()))[:250],
                       doc_ref='plugin:' + ctx.spec['id'] + '/' + asset_id)
        try:
            result['routed'] = ctx.offer('route', payload)
        except (OSError, ValueError, RuntimeError) as exc:
            result['route_error'] = '已归档。信息角写入失败，请查看信息角原件。' if extension else str(exc)
        if not result['routed'] and 'route_error' not in result:
            result['route_error'] = '已归档。信息角未启用或没有可用位置。'
    if extension:
        # A previous note may contain private excerpts unrelated to this request.
        public = {k: item[k] for k in ('asset_id', 'platform', 'item_id', 'url', 'title')}
        public['clips'] = [clip] if clip else []
        return dict(result, item=public)
    return dict(result, item={k: v for k, v in item.items() if k != 'xsec_url'})


def _state(ctx):
    root, days = _roots(ctx)
    config = read_json(_settings(ctx))
    items = []
    for platform in SOURCES:
        base = _inside(root/platform)
        if not base.is_dir():
            continue
        for folder in base.iterdir():
            if folder.is_dir() and folder.resolve() == folder and (folder/'asset.json').is_file():
                data = _record(folder)
                summary = {k: v for k, v in data.items() if k not in ('clips', 'derived', 'xsec_url')}
                _image_status(folder, summary)
                summary['clip_count'] = len(data['clips'])
                if data.get('derived'):
                    summary['derived_count'] = len(data['derived'])
                items.append(summary)
    items.sort(key=lambda x: x['synced_at'], reverse=True)
    return dict(ok=True, assets_root=str(root.parent), exm_intake_dir=str(days), projects=_projects(ctx),
                items=items, last_sync_at=config.get('last_sync_at'),
                accounts=dict(bilibili=dict(ctx.accounts['bilibili'],
                                             has_saved_login=bili_access.has_saved_login(ctx),
                                             selected_folders=config.get('bilibili_folders', [])),
                              xiaohongshu=ctx.accounts['xiaohongshu']))


def handle(ctx, method, route, args, *, extension):
    """GET reads the local projection. Only an authenticated desktop may pair."""
    if extension and route == 'state':
        return dict(ok=True, projects=_projects(ctx))
    if method == 'GET':
        if route == 'bilibili/folders':
            return _folders(ctx)
        if route == 'state':
            return _state(ctx)
        if route == 'item':
            return _detail(ctx, args['asset_id'])
        if route == 'cover-preview':
            folder = _folder(_roots(ctx)[0], args['asset_id'])
            item = _record(folder)
            if not item or item['platform'] != 'xiaohongshu':
                raise FileNotFoundError('未找到这份收藏')
            return media.read_preview(folder, item)
        if route == 'media':
            folder = _folder(_roots(ctx)[0], args['asset_id'])
            if not _record(folder):
                raise FileNotFoundError('未找到这份收藏')
            return media.read_image(folder, args['file'])
    elif method == 'POST':
        if route == 'folder':
            if set(args) != {'asset_id'}:
                raise ValueError('请只给出收藏编号')
            folder = _detail(ctx, args['asset_id'])['asset_dir']
            os.startfile(folder)
            return dict(ok=True, asset_dir=folder)
        if route == 'bilibili/qr/start':
            return ctx.qr.start()
        if route == 'bilibili/qr/poll':
            return ctx.qr.poll(ctx, args['login_id'])
        if route in ('login', 'sync', 'hydrate', 'refresh-subtitles', 'refresh-video',
                     'xiaohongshu/confirm', 'xiaohongshu/covers'):
            if not ctx.sync_lock.acquire(blocking=False):
                raise ValueError('正在采集，请稍后再试')
            try:
                # CLI and desktop must not drive the same tab concurrently.
                with ExitStack() as stack:
                    try:
                        stack.enter_context(edit_file(_inside(ctx.data/'intake-collection'), timeout=0))
                    except BusyWriter as exc:
                        raise ValueError('正在采集，请稍后再试') from exc
                    if route == 'login':
                        if args['platform'] == 'bilibili':
                            raise ValueError('请使用桌面上的「扫码登录 B 站」')
                        try:
                            return sync.login(ctx, args['platform'])
                        except OSError as exc:
                            raise ValueError(sync.login_window.NOT_READY) from exc
                    if route == 'xiaohongshu/confirm':
                        if args:
                            raise ValueError('只检查本人专用窗口，不需要传入参数')
                        try:
                            return sync.confirm_xhs(ctx)
                        except sync.PageTimeout as exc:
                            raise ValueError('专用窗口没有响应，请回到原窗口后再检查登录') from exc
                    return _sync(ctx, args, route=route, stack=stack)
            finally:
                ctx.sync_lock.release()
        if route == 'extension-pair':
            token = ctx.pair()
            return dict(ok=True, port=ctx.port, extension_token=token,
                        pairing_uri=f'paoe-clipper://127.0.0.1:{ctx.port}/{token}')
        if route == 'add':
            return _save(ctx, args, extension=extension)
        if route == 'config':
            return _config(ctx, args)
    raise FileNotFoundError


def register(ctx):
    """Account status is local to this process and changes only on explicit checks."""
    ctx.accounts = {name: dict(logged_in=False) for name in PLATFORMS}
    ctx.sync_lock = Lock()
    ctx.qr = bili_access.QRLogin()


def _folders(ctx):
    if ctx.readonly:
        return dict(ok=True, folders=[], needs_login=False, message='只读预览不连接浏览器')
    try:
        result = sync.folders(ctx, read_json(_settings(ctx)).get('bilibili_folders', []))
    except bili_access.RequestBlocked as exc:
        raise ValueError(str(exc)) from exc
    except sync.NeedsLogin as exc:
        ctx.accounts['bilibili'] = dict(logged_in=False, needs_login=True)
        return dict(ok=True, folders=[], needs_login=True, message=str(exc))
    ctx.accounts['bilibili'] = dict(logged_in=True, user=result['user'])
    return result


def list_cards(ctx, platform, folder_id, limit, after_id):
    """CLI only. Share the collection lock, never enter sync or create an asset."""
    if platform not in ('bilibili', 'xiaohongshu') or not 1 <= limit <= 100:
        raise ValueError('请选择平台和 1 到 100 条的读取范围')
    if platform == 'bilibili':
        if not re.fullmatch('[1-9][0-9]*', folder_id or ''):
            raise ValueError('B 站需要一个准确的数字收藏夹 ID')
    elif folder_id is not None:
        raise ValueError('小红书不使用收藏夹 ID')
    rows = []
    found = False
    try:
        # Use the existing data directory for the mutex. A list request must
        # not initialize settings, create a browser profile or launch Edge.
        with edit_file(_inside(ctx.data/'intake-collection'), timeout=0):
            for row in sync.recent(ctx, platform, folder_id, limit):
                if row['id'] == after_id:
                    found = True
                    break
                rows.append(row)
    except BusyWriter as exc:
        raise ValueError('正在采集，请稍后再试') from exc
    return dict(ok=True, items=rows, boundary_found=found if after_id else None,
                limit_reached=len(rows) == limit)


def _sync(ctx, args, *, route, stack):
    """Commit per item. Only a completed scan permits early exit on the next run."""
    platform = 'all' if route != 'sync' else args['platform']
    limit = args.get('limit', 30)
    force = args.get('force', False)
    if platform not in (*PLATFORMS, 'all') or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('请选择同步平台和 1 到 100 条的读取范围')
    if type(force) is not bool:
        raise ValueError('强制刷新需要布尔值')
    root, _ = _roots(ctx)
    settings = read_json(_settings(ctx))
    chosen = settings.get('bilibili_folders', [])
    result = dict(ok=True, added=0, skipped=0, updated=0, items=[], warnings=[], exm_file='',
                  candidates=0, promoted=0, promoted_ids=[], pending_ids=[], already_archived_ids=[],
                  needs_login=False, needs_selection=False, interrupted=False,
                  message='', last_sync_at=settings.get('last_sync_at'))

    def known(source, key, automatic):
        folder = _folder(root, source + ':' + key)
        item = _record(folder)
        if not item:
            return False
        if not automatic:
            return not force or item['intake_stage'] == 'archived'
        if force or item['intake_stage'] == 'candidate' or item.get('capture_status') != 'complete':
            return False
        for file in item.get('derived', []):
            if file.get('kind') in ('cover', 'image', 'transcript', 'subtitle_json'):
                path = folder/file['path']
                if not path.is_relative_to(folder/'derived') or not _inside(path).is_file():
                    return False
        return (folder/'note.md').is_file()

    def commit(url, metadata, stage):
        saved = _save(ctx, dict(input=url), metadata, stage=stage)
        result['added'] += saved['added']
        result['updated'] += saved['skipped']
        item = saved['item']
        result['items'].append(item)
        if item['intake_stage'] == 'candidate':
            result['candidates'] += 1
        if saved['promoted']:
            result['promoted'] += 1
            result['promoted_ids'].append(item['asset_id'])
        if saved['exm_file']:
            result['exm_file'] = saved['exm_file']

    batch = sync.Batch(ctx, root, limit, known, commit, result)
    if route == 'xiaohongshu/covers':
        return _restore_covers(batch, args)
    if route == 'refresh-video':
        return _refresh_video(batch, args, stack)
    if route == 'hydrate':
        return _approve(batch, args, stack)
    if route == 'refresh-subtitles':
        return _refresh(batch, args, stack)
    for name in PLATFORMS if platform == 'all' else [platform]:
        if name == 'bilibili' and not chosen:
            result.update(needs_selection=True, message='请先选择 B 站收藏夹')
            continue
        # E.g. if the fifteenth item was blocked, the first fourteen are
        # already known. Never let those fourteen hide the unfinished tail.
        previous = settings.get('scan', {}).get(name, {})
        selection = sorted(chosen) if name == 'bilibili' else []
        batch.early = (not force and previous.get('complete') and previous.get('limit', 0) >= limit
                       and previous.get('folders') == selection)
        update_preferences(_settings(ctx), dict(scan={name: dict(complete=False)}))
        warnings_before = len(result['warnings'])
        try:
            if name == 'bilibili':
                batch.http = stack.enter_context(bili_access.session(ctx))
                sync.bilibili(batch, chosen)
                if result['needs_selection']:
                    continue
            else:
                sync.resume_profile(ctx, name, stack, result)
                sync.xiaohongshu(batch)
        except sync.NeedsLogin as exc:
            ctx.accounts[name] = dict(logged_in=False, needs_login=True)
            result.update(needs_login=True, interrupted=True, platform=name, message=str(exc))
            return result
        except (ValueError, sync.PageTimeout, bili_access.RequestBlocked) as exc:
            result.update(interrupted=True, platform=name, message=str(exc))
            return result
        if result['interrupted']:
            return result
        result['last_sync_at'] = _now()
        scan = dict(complete=len(result['warnings']) == warnings_before, folders=selection, limit=limit)
        update_preferences(_settings(ctx), dict(last_sync_at=result['last_sync_at'], scan={name: scan}))
    return result


def _selected(args):
    ids = args.get('asset_ids')
    if (set(args) != {'asset_ids'} or not isinstance(ids, list) or not 1 <= len(ids) <= 100
            or any(not isinstance(key, str) for key in ids)):
        raise ValueError('请明确指定 1 到 100 个收藏编号')
    return list(dict.fromkeys(ids))


def _restore_covers(batch, args):
    """Repair selected previews using an already open window. Never save or promote a note."""
    targets = {}
    for asset_id in _selected(args):
        folder = _folder(batch.root, asset_id)
        item = _record(folder)
        if not item or folder.parent.name != 'xiaohongshu':
            raise ValueError('请只选本机已有的小红书收藏')
        _image_status(folder, item)
        if item['image_issues'].get(item['cover_file']) in ('protected', 'missing'):
            targets[folder.name] = (folder, item)
    result = batch.receipt
    result.update(platform='xiaohongshu', restored=0, requested=len(targets))
    try:
        sync.restore_covers(batch, targets)
    except sync.NeedsLogin:
        batch.ctx.accounts['xiaohongshu'] = dict(logged_in=False, needs_login=True)
        result.update(interrupted=True, needs_login=True, message='请打开小红书专窗并确认登录')
    except (sync.PageTimeout, ValueError):
        result.update(interrupted=True, message='请检查小红书专窗中的「我的收藏」是否可用')
    except OSError:
        result.update(interrupted=True, message='请检查本机封面缓存目录是否可写')
    return result


def _approve(batch, args, stack):
    """Only explicit, existing candidates may enter a signed-in detail read."""
    result = batch.receipt
    for asset_id in _selected(args):
        item = _record(_folder(batch.root, asset_id))
        if not item:
            raise FileNotFoundError('未找到指定候选')
        if item['intake_stage'] == 'archived':
            result['already_archived_ids'].append(asset_id)
            result['skipped'] += 1
        elif item['platform'] not in PLATFORMS:
            raise ValueError('无法确认候选来源')
        else:
            result['pending_ids'].append(asset_id)
    opened = set()
    for key in result['pending_ids'].copy():
        item = _record(_folder(batch.root, key))
        if item['intake_stage'] != 'candidate':
            result['pending_ids'].remove(key)
            result['already_archived_ids'].append(key)
            result['skipped'] += 1
            continue
        platform = item['platform']
        try:
            if platform not in opened:
                if platform == 'bilibili':
                    batch.http = stack.enter_context(bili_access.session(batch.ctx))
                    user = sync.bili_account(batch.http)
                    batch.ctx.accounts[platform] = dict(logged_in=True, user=user.get('name', ''))
                else:
                    sync.resume_profile(batch.ctx, platform, stack, result)
                opened.add(platform)
            if platform == 'bilibili':
                sync.bili_detail(batch, dict(item, bvid=item['item_id'], intro=item['summary']), item['folder_name'])
            else:
                card = dict(item, id=item['item_id'], url=item.get('xsec_url') or item['url'])
                if sync.xhs_detail(batch, card):
                    result.update(interrupted=True, message='请返回本人的收藏页再继续')
        except sync.NeedsLogin as exc:
            batch.ctx.accounts[platform] = dict(logged_in=False, needs_login=True)
            result.update(needs_login=True, interrupted=True, platform=platform, message=str(exc))
        except (ValueError, sync.PageTimeout, bili_access.RequestBlocked) as exc:
            result.update(interrupted=True, platform=platform, message=str(exc))
        if key in result['promoted_ids']:
            result['pending_ids'].remove(key)
        if result['interrupted']:
            break
    return result


def _refresh_video(batch, args, stack):
    """Repair only the selected archived media. Never recreate notes or EXM."""
    result = batch.receipt
    result.update(refreshed_ids=[], video_results=[])
    ids = _selected(args)
    authors = {}
    for key in ids:
        folder = _folder(batch.root, key)
        item = _record(folder)
        if not key.startswith('xiaohongshu:') or not item or item['intake_stage'] != 'archived':
            raise ValueError('只可回补已归档的小红书原号')
        authors[key] = item.get('author')
    result['pending_ids'] = ids.copy()
    opened = False
    for key in ids:
        folder = _folder(batch.root, key)
        path = _inside(folder/'asset.json')
        target = _inside(folder/xhs_video.FILE)
        stop = False
        if target.exists():
            # An independently captured original belongs to its owner. A
            # missing decoder is not permission to replace that file.
            if not xhs_video.playable(target):
                batch.warn(key, '本地视频无法核验，请检查文件和 FFmpeg。已保留原件，未联网。')
                result['video_results'].append(dict(asset_id=key, video_status='unavailable', video_file=''))
                continue
            meta = dict(note_type='video', video_status='ready', video_file=xhs_video.FILE)
            stage = None
        else:
            try:
                if not opened:
                    sync.resume_profile(batch.ctx, 'xiaohongshu', stack, result)
                    opened = True
                sync.pause()
                detail = sync._collection(batch.ctx, sync._XHS_NOTE % json.dumps(key.split(':')[1]))
                stop = detail.get('stop', False)
            except (sync.NeedsLogin, sync.PageTimeout, ValueError) as exc:
                result.update(interrupted=True, needs_login=isinstance(exc, sync.NeedsLogin),
                              message=str(exc), platform='xiaohongshu')
                result['video_results'].append(dict(asset_id=key, video_status='unavailable', video_file=''))
                break
            stage = stack.enter_context(sync._staging(batch.root))
            meta = xhs_video.collect(detail, stage, authors[key])
        status = meta['video_status']
        with edit_file(path):
            item = _record(folder)
            if not item or item['intake_stage'] != 'archived' or item.get('author') != authors[key]:
                raise ValueError('原件已变化，请重新确认')
            if meta['note_type'] == 'unknown' and item['note_type'] == 'video':
                meta['note_type'] = 'video'
            if status == 'ready' and stage is None and not any(
                    v['path'] == xhs_video.FILE for v in item['derived']):
                # Resume after a stop between installing bytes and updating the manifest.
                item['derived'].append(dict(path=xhs_video.FILE, kind='video', created_at=_now()))
            if status == 'ready' and stage is not None:
                _install_media(folder, item, stage, _now())
            if status in ('ready','no_video'):
                result['pending_ids'].remove(key)
            meta['capture_status'] = ('complete' if status in ('ready','no_video')
                                      and item['body_status']=='ready' else 'partial')
            # Compare with persisted fields, not defaults projected for legacy cards.
            old = read_json(path)
            if (old.get('derived') != item['derived'] or (stage is not None and status == 'ready')
                    or any(old.get(k) != v for k, v in meta.items())):
                item.update(meta)
                _atomic_write_text(path, json.dumps(item, ensure_ascii=False, indent=2)+'\n')
                result['updated'] += 1
                if status == 'ready':
                    result['refreshed_ids'].append(key)
            elif status == 'ready':
                result['skipped'] += 1
        result['video_results'].append(dict(asset_id=key, **meta))
        if stop or status == 'forbidden':
            result.update(interrupted=True, message='请核对访问权限' if status == 'forbidden'
                          else '请返回本人的收藏页再继续')
            break
    return result


def _refresh(batch, args, stack):
    """Repair the requested archived BVs only. Do not call the note or EXM writers."""
    result = batch.receipt
    result.update(refreshed_ids=[], unverified_ids=[], no_track_ids=[])
    selected = _selected(args)
    for key in selected:
        if not re.fullmatch(r'bilibili:BV[a-zA-Z0-9]{10}', key):
            raise ValueError('刷新字幕只接受已归档的 B 站原号')
        item = _record(_folder(batch.root, key))
        if not item or item['intake_stage'] != 'archived':
            raise ValueError('只能刷新已归档视频，候选需先明确勾选')
    result['pending_ids'] = selected.copy()

    def publish(url, meta, stage):
        _, bv, _ = _identity(url)
        key = 'bilibili:' + bv
        folder = _folder(batch.root, key)
        path = _inside(folder/'asset.json')
        with edit_file(path):
            item = _record(folder)
            if not item or item['intake_stage'] != 'archived':
                raise ValueError('原件已变化，请重新确认')
            old = item.get('pages') or []
            if (old and old[0].get('cid') and meta.get('transcript_source') and
                    old[0]['cid'] != meta['transcript_source']['cid']):
                raise ValueError('第一分 P 已变化，请先核对视频版本')
            status = meta['transcript_status']
            if status != 'ready' and item['transcript_status'] == 'ready':
                batch.warn(bv, '本次未取得可核新轨，保留此前已核轨道')
                return
            _replace_track(folder, item, meta, stage)
            _install_media(folder, item, stage, _now())
            _atomic_write_text(path, json.dumps(item, ensure_ascii=False, indent=2)+'\n')
            result['updated'] += 1
            if status == 'ready':
                result['refreshed_ids'].append(key)
                result['pending_ids'].remove(key)
            elif status == 'none':
                result['no_track_ids'].append(key)
                result['pending_ids'].remove(key)
            else:
                result['unverified_ids'].append(key)

    batch.save = publish
    try:
        batch.http = stack.enter_context(bili_access.session(batch.ctx))
        sync.bili_account(batch.http)
        for key in selected:
            sync.bili_detail(batch, dict(bvid=key.partition(':')[2]), '', only_track=True)
    except sync.NeedsLogin as exc:
        batch.ctx.accounts['bilibili'] = dict(logged_in=False, needs_login=True)
        result.update(needs_login=True, interrupted=True, platform='bilibili', message=str(exc))
    except (ValueError, sync.PageTimeout, bili_access.RequestBlocked) as exc:
        result.update(interrupted=True, platform='bilibili', message=str(exc))
    return result
