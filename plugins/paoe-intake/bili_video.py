"""Normalize collection metadata and verify that a track belongs to the first part.

The player can return an unrelated track with a successful status. Only
store the file after checking the response identity, track and all cue times.
"""
import json
import re
from urllib.parse import urlsplit

from . import media
from .bili_access import NeedsLogin


def account(data):
    if not data.get('isLogin'):
        raise NeedsLogin('请在桌面扫码登录 B 站')
    return dict(mid=data['mid'], name=data.get('uname') or '')


def favorites(data):
    return dict(folders=[dict(id=str(row['id']), title=row['title'], media_count=row.get('media_count'))
                         for row in data.get('list') or []])


def later(data):
    rows = data.get('list') or []
    return dict(count=data.get('count', len(rows)),
                rows=[dict(bvid=m.get('bvid'), type=2, title=m.get('title'), intro=m.get('desc'),
                           author=(m.get('owner') or {}).get('name'), cover=m.get('pic'),
                           time=m.get('add_at'), duration=m.get('duration')) for m in rows])


def videos(data):
    return dict(more=data.get('has_more', False),
                rows=[dict(bvid=m.get('bvid') or m.get('bv_id'), type=m.get('type'),
                           title=m.get('title'), author=(m.get('upper') or {}).get('name'),
                           intro=m.get('intro'), cover=m.get('cover'), time=m.get('fav_time'),
                           duration=m.get('duration')) for m in data.get('medias') or []])


def _tracks(rows):
    # A large numeric subtitle ID can be rounded by a web page. Prefer
    # the platform's exact string. IDs never construct the download URL.
    return [dict(id=str(t.get('id_str') or t.get('id') or ''), lan=t.get('lan') or '',
                 lan_doc=t.get('lan_doc') or '', subtitle_url=t.get('subtitle_url') or '')
            for t in rows or []]


def view(data):
    item = data.get('View')
    if not item or item.get('state', 0) < 0:
        raise ValueError('视频已失效或下架')
    pages = [{k: p.get(k) for k in ('cid', 'page', 'part', 'duration')} for p in item.get('pages') or []]
    return dict(bvid=item.get('bvid'), aid=item.get('aid'), cid=item.get('cid'),
                section=item.get('tname'), summary=item.get('desc'), title=item.get('title'),
                author=(item.get('owner') or {}).get('name'), cover=item.get('pic'),
                pubdate=item.get('pubdate'), pages=pages, stat=item.get('stat') or {},
                tags=[t['tag_name'] for t in data.get('Tags') or [] if t.get('tag_name')],
                subtitles=_tracks((item.get('subtitle') or {}).get('list')))


def player(data):
    sub = data.get('subtitle')
    if data.get('need_login_subtitle') or (sub and sub.get('need_login')):
        raise NeedsLogin('B 站需要登录后才能读取字幕，请重新扫码')
    if not isinstance(sub, dict) or not isinstance(sub.get('subtitles', sub.get('list')), list):
        raise ValueError('播放器未返回可核的字幕列表')
    return dict(bvid=data.get('bvid'), aid=data.get('aid'), cid=data.get('cid'),
                subtitles=_tracks(sub.get('subtitles', sub.get('list'))))


def identity(bv, detail):
    """Bind the request to the actual first part, never the whole-video duration."""
    pages = detail.get('pages') or []
    first = pages[0] if pages else {}
    aid, cid, duration = detail.get('aid'), first.get('cid'), first.get('duration')
    if detail.get('bvid') != bv or not re.fullmatch(r'BV[a-zA-Z0-9]{10}', bv):
        raise ValueError('视频详情与请求的 BV 号不一致')
    if (first.get('page') != 1 or any(type(n) is not int or n <= 0 for n in (aid, cid, duration))
            or detail.get('cid') not in (None, cid)):
        raise ValueError('无法确认第一分 P 的编号或时长')
    return dict(bvid=bv, aid=aid, cid=cid, duration=duration)


def _rank(track):
    language = track['lan'].lower()
    if language.startswith(('zh', 'cmn')):
        return 0
    if language.startswith(('ai-zh', 'ai-cmn')):
        return 1
    return 2


def select_track(part, listed, response):
    """Reject mixed player data even when every cue fits inside the requested part."""
    if any(response.get(k) != part[k] for k in ('aid', 'bvid', 'cid')):
        raise ValueError('播放器返回了不同视频或分 P，已停止收录该轨')
    tracks = response['subtitles']
    if not tracks:
        if listed:
            raise ValueError('详情列有字幕，但播放器未返回可核的轨道')
        return None
    chosen = min(tracks, key=_rank)
    lan, track_id = chosen['lan'], chosen['id']
    if (not re.fullmatch(r'[a-zA-Z0-9_-]{1,32}', lan)
            or not re.fullmatch(r'[1-9]\d*', track_id) or not chosen['subtitle_url']):
        raise ValueError('缺少字幕语言、轨号或可读链接')
    url = urlsplit(media.public_url(chosen['subtitle_url'], 'subtitle'))
    matches = [t for t in listed if t.get('lan') == lan]
    if listed and not any(t.get('id') == track_id for t in matches):
        raise ValueError('播放器轨号与视频详情中的同语种轨号不一致')
    if lan.lower().startswith('ai-') or '/ai_subtitle/' in url.path:
        # The public AI media name embeds both decimal identifiers, followed
        # by a fixed-width opaque suffix. Do not infer binding from time alone.
        prefix = f"/bfs/ai_subtitle/prod/{part['aid']}{part['cid']}"
        if not re.fullmatch(re.escape(prefix) + r'[0-9a-fA-F]{32}', url.path):
            raise ValueError('AI 字幕资源没有对应本视频和分 P 的标识')
    elif not matches:
        raise ValueError('人工字幕无法从视频详情核对轨号')
    return chosen


def write_track(stage, part, track, raw):
    """Validate before publishing either representation. No coverage guesses."""
    try:
        payload = json.loads(raw.decode('utf-8-sig'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('字幕文件无法解析') from exc
    cues = payload.get('body') if isinstance(payload, dict) else None
    if not isinstance(cues, list) or not cues:
        raise ValueError('字幕轨没有可读正文')
    lines = []
    previous = 0
    for cue in cues:
        if not isinstance(cue, dict) or not isinstance(cue.get('content'), str):
            raise ValueError('字幕内容格式无效')
        start, end = cue.get('from'), cue.get('to')
        # The platform reports the part length in whole seconds. The last
        # cue's subsecond remainder must fit that same final second.
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not previous <= start < end < part['duration'] + 1):
            raise ValueError('字幕时间码倒序或超出第一分 P 时长')
        previous = start
        minutes, seconds = divmod(int(start), 60)
        lines.append(f'[{minutes:02}:{seconds:02}] ' + ' '.join(cue['content'].splitlines()))
    if not any(cue['content'].strip() for cue in cues):
        raise ValueError('字幕正文为空')
    directory = stage/'derived'
    directory.mkdir(exist_ok=True)
    name = 'subtitles.' + track['lan']
    (directory/(name+'.json')).write_bytes(raw)
    (directory/(name+'.txt')).write_text('\n'.join(lines)+'\n', encoding='utf8', newline='\n')
    return dict(transcript_status='ready', transcript_file='derived/'+name+'.txt',
                transcript_cid=part['cid'], transcript_source=dict(part, track_id=track['id'], lan=track['lan']),
                subtitles=[{k: track[k] for k in ('id', 'lan', 'lan_doc')}])
