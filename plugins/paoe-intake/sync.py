"""Explicit, read-only collection via a private session or dedicated profile.

Only the user logs in. The service can evaluate the fixed collection readers
below on the platform's page. It never exports a browser credential, reads a
default profile, follows a caller-supplied debugger URL or solves a challenge.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import copy
from datetime import datetime
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from time import sleep
from urllib.parse import urlsplit

from paos_desktop_api import chrome_path
from paos_plugin_host import local_path

from . import login_window, bili_access, bili_video, media, xhs_video
from .bili_access import NeedsLogin

PAGES = {'xiaohongshu': 'https://www.xiaohongshu.com/explore'}


class WindowClosed(NeedsLogin):
    """The dedicated window is gone. A new user action may reopen that profile."""


def _browser():
    for key in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
        if os.getenv(key):
            edge = Path(os.environ[key])/'Microsoft/Edge/Application/msedge.exe'
            if edge.is_absolute() and edge.is_file():
                return str(edge)
    chrome = chrome_path()
    if not chrome:
        raise FileNotFoundError('请先安装 Edge 或 Chrome')
    return chrome


def _profile(ctx, platform):
    if platform not in PAGES:
        raise ValueError('请选择哔哩哔哩或小红书')
    return local_path(ctx.data/'runtime/intake-browser'/platform)


def login(ctx, platform, *, background=False):
    """Open a dedicated browser window, without treating launch as authentication."""
    profile = _profile(ctx, platform)
    exe = _browser()
    profile.mkdir(parents=True, exist_ok=True)
    if not background and _release_orphan(ctx, platform, exe, profile) == 'visible':
        return dict(ok=True, platform=platform, launched=True,
                    logged_in=ctx.accounts[platform]['logged_in'],
                    message='专用窗口已打开，请切换到该窗口检查登录。')
    flags = ['--headless=new', login_window.MARKER] if background else ['--new-window']
    process = subprocess.Popen([exe, '--user-data-dir=' + str(profile), '--remote-debugging-port=0',
                                '--no-first-run', '--no-default-browser-check', *flags, PAGES[platform]],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if background:
        return process
    for _ in range(8):
        if login_window.state(exe, profile, PAGES[platform]) == 'visible':
            break
        sleep(0.2)
    else:
        raise ValueError(login_window.NOT_READY)
    return dict(ok=True, platform=platform, launched=True,
                logged_in=ctx.accounts[platform]['logged_in'],
                message='已打开专用窗口。登录后回到收藏页检查状态。')


def _release_orphan(ctx, platform, exe, profile):
    """Never delete profile files. Close only the verified headless listener."""
    state = login_window.state(exe, profile, PAGES[platform])
    if state in ('absent', 'visible'):
        return state
    try:
        port, nonce = _browser_endpoint(ctx, platform)
        if login_window.state(exe, profile, PAGES[platform], port) != 'owned':
            raise ValueError(login_window.BUSY)
        _exchange(port, nonce, None, timeout=4)
    except (OSError, NeedsLogin, PageTimeout) as exc:
        raise ValueError(login_window.BUSY) from exc
    for _ in range(6):
        if login_window.state(exe, profile, PAGES[platform]) == 'absent':
            return
        sleep(0.2)
    raise ValueError(login_window.BUSY)


def _json(port, path):
    conn = HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        conn.request('GET', path)
        response = conn.getresponse()
        if response.status != 200:
            raise NeedsLogin('请重新打开专用登录窗')
        return json.loads(response.read())
    finally:
        conn.close()


def _browser_endpoint(ctx, platform):
    """A stale port file cannot attach the reader to a newly reused port."""
    file = _profile(ctx, platform)/'DevToolsActivePort'
    if file.resolve() != file:
        raise NeedsLogin('请检查专用窗口的配置目录')
    if not file.is_file():
        raise WindowClosed('请先打开对应的登录窗')
    lines = file.read_text('utf-8').splitlines()
    if (len(lines) != 2 or not lines[0].isdigit() or not 0 < int(lines[0]) <= 65535
            or not re.fullmatch(r'/devtools/browser/[\w-]+', lines[1])):
        raise NeedsLogin('请等专用登录窗就绪后再试')
    port = int(lines[0])
    try:
        info = _json(port, '/json/version')
        if urlsplit(info.get('webSocketDebuggerUrl', '')).path != lines[1]:
            raise NeedsLogin('登录窗已变化，请重新打开')
        return port, lines[1]
    except ConnectionRefusedError as exc:
        raise WindowClosed('专用窗口已关闭，请重新打开') from exc
    except (ConnectionError, TimeoutError) as exc:
        raise NeedsLogin('专用窗口没有响应，请检查登录和验证状态') from exc


def _target(ctx, platform, *, previous=None):
    port, _ = _browser_endpoint(ctx, platform)
    try:
        tabs = _json(port, '/json/list')
    except ConnectionRefusedError as exc:
        raise WindowClosed('专用窗口已关闭，请重新打开') from exc
    except (ConnectionError, TimeoutError) as exc:
        raise NeedsLogin('专用窗口没有响应，请检查登录和验证状态') from exc
    for tab in tabs:
        url = urlsplit(tab.get('url', ''))
        if previous and (port, '/devtools/page/' + tab.get('id', '')) != previous:
            continue
        if (tab.get('type') == 'page' and url.scheme == 'https'
                and url.netloc == urlsplit(PAGES[platform]).netloc
                and re.fullmatch(r'[\w-]+', tab.get('id', ''))):
            if previous and not re.fullmatch(r'/user/profile/[\w-]+/?', url.path):
                return None
            return port, '/devtools/page/' + tab['id']
    if previous:
        return None  # The same tab can have an empty URL while its document changes.
    if any(tab.get('type') == 'page' and tab.get('url') not in ('', 'about:blank') for tab in tabs):
        raise NeedsLogin('请在专用窗口完成登录和验证，返回平台首页')
    raise WindowClosed('等待专用窗口打开平台首页')


def resume_profile(ctx, platform, stack, receipt):
    """Only an explicit request may reopen a previously created browser profile.

    The browser owns the login state. Never read its cookie store. In particular
    a mid-batch close, expired login or challenge must not relaunch the window.
    """
    if not local_path(_profile(ctx, platform)/'Default').is_dir():
        return
    try:
        _target(ctx, platform)
        return
    except WindowClosed:
        process = login(ctx, platform, background=True)
    # Even failed startup and an early challenge must release our browser.
    stack.callback(_close_started, ctx, platform, process, receipt)
    for _ in range(32):
        sleep(0.25)
        try:
            _target(ctx, platform)
            return
        except WindowClosed:
            continue
    raise NeedsLogin('专用窗口尚未就绪，请确认登录后再同步')


def _close_started(ctx, platform, process, receipt):
    try:
        # A failed startup can unwind before Edge publishes the port file.
        # Wait for that file only, never for a successful login or page load.
        profile = _profile(ctx, platform)
        file = profile/'DevToolsActivePort'
        # An old port can take seconds to reject a connection on Windows.
        # Do not reconnect to that same endpoint on each readiness check.
        previous = None
        for _ in range(12):
            content = file.read_bytes() if file.is_file() and file.resolve() == file else b''
            if content and content != previous:
                previous = content
                try:
                    port, nonce = _browser_endpoint(ctx, platform)
                    break
                except WindowClosed:
                    continue
            sleep(0.25)
        else:
            raise ValueError(login_window.NOT_READY)
        if login_window.state(_browser(), profile, PAGES[platform], port) != 'owned':
            raise ValueError(login_window.BUSY)
        _finish_background(ctx, platform, process, port, nonce, receipt)
    except (NeedsLogin, OSError, ValueError):
        receipt['warnings'].append(dict(item_id=platform, message='未确认后台窗口退出，请检查专用浏览器'))


def _finish_background(ctx, platform, process, port, nonce, receipt):
    """Close this invocation's headless instance only, never an existing window."""
    try:
        version = _json(port, '/json/version')
        if urlsplit(version.get('webSocketDebuggerUrl', '')).path != nonce:
            return
        _exchange(port, nonce, None, timeout=4)
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired, PageTimeout, NeedsLogin):
        receipt['warnings'].append(dict(item_id=platform, message='未确认后台窗口退出，请检查专用浏览器'))
        return
    if receipt.get('needs_login') and receipt.get('platform') == platform:
        login(ctx, platform)


class PageTimeout(RuntimeError):
    """An inactive document must not block this or subsequent requests."""


def _exchange(port, target, expression, *, timeout=30):
    """Bound even a Windows WebSocket receive stuck after the HTTP upgrade.

    WinHTTP request timeouts and JS timers alone do not bound a frozen page.
    subprocess.run terminates just this disposable I/O worker on timeout.
    """
    wire = Path(__file__).with_name('cdp_wire.py')
    try:
        run = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(wire)],
                             input=json.dumps([port, target, expression]).encode(),
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise PageTimeout('小红书专用页在读取时限内没有响应，请恢复窗口后只继续未完成项') from exc
    if run.returncode:
        raise ConnectionError('专用窗口已断开')
    return json.loads(run.stdout)


_GUARD = r"""
const visible = el => el && el.getClientRects().length > 0 &&
    getComputedStyle(el).visibility !== 'hidden';
const all = (root, selector) => Array.from(root.querySelectorAll(selector)).filter(visible);
const text = el => (el?.innerText || '').trim();
const needs = message => ({needs_login:true, message});
const blocked = () => /安全验证|登录验证|人机验证|验证码|安全检查/.test(document.title) ||
    all(document,'iframe[src*="captcha"],.geetest_panel,.captcha-modal,.login-container,.login-modal,.verify-modal,#captcha,.bili-mini-login').length;
const wait = delay => new Promise(resolve=>setTimeout(resolve,delay));
// A background page can coalesce many 150 ms timers into separate seconds.
// React to changes in the actual page, with one deadline per read instead.
const deadline = performance.now()+20500;
const until = (ready,ms) => new Promise(resolve=>{
    if (ready() || blocked()) return resolve();
    const done = () => { clearTimeout(timer); observer.disconnect(); resolve(); };
    const observer = new MutationObserver(()=>{ if (blocked() || ready()) done(); });
    const timer = setTimeout(done, Math.max(0,Math.min(ms,deadline-performance.now())));
    observer.observe(document,{subtree:true,childList:true,attributes:true,characterData:true});
});
"""


def _read(ctx, platform, code, *, previous=None):
    """Read from the dedicated window. Do not log the script or any supplied link."""
    if previous:
        # Only observe the original tab. A redirect or a second open page
        # is not a reason to repeat a click or try a different account.
        for _ in range(24):
            if _target(ctx, platform, previous=previous):
                break
            sleep(0.25)
        else:
            raise ValueError('专用页未进入本人主页，请点“我”确认收藏页后继续')
        port, target = previous
    else:
        port, target = _target(ctx, platform)
    site = 'https://' + urlsplit(PAGES[platform]).netloc
    script = """(async () => {
      %s
      if (location.origin !== %s || blocked()) return needs();
      const value = await (async()=>{%s})();
      return blocked() ? needs() : value;
    })()""" % (_GUARD, json.dumps(site), code)
    try:
        result = _exchange(port, target, script)
    except OSError as exc:
        raise NeedsLogin('专用窗口已断开，请重新打开并确认登录') from exc
    # Runtime.evaluate can return a thrown exception as value={} alongside
    # exceptionDetails. Never confuse it with an empty collection, or echo
    # the description/stack, which can contain a private URL.
    if result.get('resume_failed'):
        raise PageTimeout('专用页未能恢复运行，请重新打开小红书登录窗口后再继续')
    evaluation = result.get('result', {})
    if 'error' in result or 'exceptionDetails' in evaluation:
        raise ValueError('读取平台页面时脚本未完成，已收录的内容仍保留。请检查专用窗口后再同步')
    data = evaluation.get('result', {}).get('value')
    if not isinstance(data, dict):
        raise ValueError('未读到平台结果，请检查专用窗口是否仍在原站点')
    if data.get('needs_login'):
        raise NeedsLogin(data.get('message') or '请在专用窗口完成登录或安全验证')
    if data.get('error'):
        raise ValueError(data['error'])
    if data.get('entering'):
        data['tab'] = (port, target)
    return data


def _bili(source, path, projection):
    """Only a QR-authorized HTTP session can read Bilibili. No browser retry."""
    raw, _ = source.json(path)
    try:
        return projection(raw)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError('B 站返回的资料缺少必要字段') from exc


def bili_account(source):
    """A public video page may still load after the user's login expires."""
    return _bili(source, '/x/web-interface/nav', bili_video.account)


def _favorites(source, selected):
    user = bili_account(source)
    mid = int(user['mid'])
    result = _bili(source, f'/x/v3/fav/folder/created/list-all?up_mid={mid}', bili_video.favorites)
    lists = [dict(id=str(row['id']), title=row['title'], media_count=row['media_count'],
                  selected=str(row['id']) in selected) for row in result['folders']]
    return dict(ok=True, folders=lists, user=user.get('name', ''), needs_login=False)


def _later(source):
    return _bili(source, '/x/v2/history/toview/web', bili_video.later)


def folders(ctx, selected):
    """Show Watch Later as an optional list. Never add or remove a video there."""
    with bili_access.session(ctx) as http:
        result = _favorites(http, selected)
        later = _later(http)
    result['folders'].append(dict(id='toview', title='稍后再看', media_count=later['count'],
                                  selected='toview' in selected))
    return result


def _date(value):
    return datetime.fromtimestamp(value).astimezone().isoformat(timespec='seconds') if value else ''


def pause():
    """Pace interactive detail and image reads. No retry on a platform refusal."""
    sleep(0.36)


@contextmanager
def _staging(root):
    """Keep partial media on the destination volume, outside the visible asset."""
    # A rejected first item must leave even a new Assets directory absent.
    parent = next(p for p in (root, *root.parents) if p.is_dir())
    with tempfile.TemporaryDirectory(dir=parent, prefix='.incoming-') as path:
        yield Path(path)


class Batch:
    """One explicit sync. A completed item is handed back to storage immediately."""

    def __init__(self, ctx, root, limit, known, save, receipt):
        self.ctx = ctx
        self.root = root
        self.limit = limit
        self.known = known
        self.save = save
        self.receipt = receipt
        self.early = False
        self.http = None

    def warn(self, key, message):
        self.receipt['warnings'].append(dict(item_id=key, message=str(message)))

    def skip(self, key, message=''):
        self.receipt['skipped'] += 1
        if message:
            self.warn(key, message)

    def resource(self, platform, url, kind):
        if platform == 'bilibili':
            return self.http.resource(url, kind)
        return media.fetch(lambda code: _read(self.ctx, platform, code), url, kind)

    def images(self, platform, key, urls, stage, metadata):
        """Keep the first verified image as the cover and cache the supplied gallery."""
        images = {}
        for index, url in enumerate(dict.fromkeys(urls), 1):
            if not url:
                continue
            try:
                public = media.public_url(url, platform)
                if public in images:
                    continue
                images[public] = None
                if platform != 'bilibili':
                    pause()
                data = self.resource(platform, url, platform)
                if platform == 'xiaohongshu':
                    media.store_image(stage, f'images/{index:03}', data)
                if not metadata.get('cover_file'):
                    metadata['cover_file'] = media.store_image(stage, 'cover', data)
                    metadata['cover'] = public
            except PageTimeout as exc:
                raise PageTimeout(f'读取第 {index} 张图片时中断。{exc}') from exc
            except ValueError as exc:
                metadata['capture_status'] = 'partial'
                self.warn(key, f'图片 {index} · {exc}')
        if images:
            metadata.setdefault('cover', next(iter(images)))
            if platform == 'xiaohongshu':
                metadata['images'] = list(images)


def _sync_videos(batch, selected):
    listings = _favorites(batch.http, selected)
    batch.ctx.accounts['bilibili'] = dict(logged_in=True, user=listings['user'])
    groups = [row for row in listings['folders'] if row['selected']]
    if 'toview' in selected:
        groups.append(dict(id='toview', title='稍后再看'))
    if not groups:
        batch.receipt.update(needs_selection=True, message='请重新选择当前账号下的收藏夹')
        return []
    return _list_videos(batch.http, groups, batch.limit, batch.known if batch.early else None)


def _list_videos(http, groups, limit, known=None):
    """List cards from already selected folders. No detail requests or writes."""
    videos = {}
    for folder in groups:
        page, consecutive = 1, 0
        while True:
            if folder['id'] == 'toview':
                data = _later(http)
            else:
                media_id = int(folder['id'])
                data = _bili(http,
                             f'/x/v3/fav/resource/list?media_id={media_id}&pn={page}&ps=20&order=mtime',
                             bili_video.videos)
            for row in data['rows'][:limit]:
                bv = row.get('bvid') or ''
                if row.get('type') != 2 or not re.fullmatch('BV[A-Za-z0-9]{10}', bv):
                    continue
                # Explicitly authorized food wins even if the same BV also
                # appears in an ordinary folder or Watch Later.
                automatic = folder['id'] != 'toview' and folder['title'] == '吃的'
                if automatic or bv not in videos:
                    videos[bv] = (row, folder['title'])
                consecutive = consecutive+1 if known and known('bilibili', bv, automatic) else 0
                if consecutive >= 2:
                    break
            if consecutive >= 2 or not data.get('more') or not data['rows'] or page*20 >= limit:
                break
            page += 1
    return sorted(videos.values(), key=lambda x: x[0].get('time') or 0, reverse=True)[:limit]


def _subtitles(batch, bv, detail, stage, metadata):
    """Keep a missing or unverified track separate from a verified transcript."""
    metadata.update(transcript_status='none', subtitles=[])
    try:
        part = bili_video.identity(bv, detail)
        path = f"/x/player/wbi/v2?aid={part['aid']}&bvid={bv}&cid={part['cid']}"
        player = _bili(batch.http, path, bili_video.player)
        track = bili_video.select_track(part, detail.get('subtitles', []), player)
        if track:
            raw = batch.resource('bilibili', track['subtitle_url'], 'subtitle')
            metadata.update(bili_video.write_track(stage, part, track, raw))
    except ValueError as exc:
        metadata.update(transcript_status='unverified', transcript_reason=str(exc),
                        capture_status='partial')
        batch.warn(bv, '字幕待核 · ' + str(exc))


def _candidate(batch, platform, key, card, folder, stage):
    """Cache only the card and at most its thumbnail. Never open a note here."""
    url = ('https://www.bilibili.com/video/' if platform == 'bilibili'
           else 'https://www.xiaohongshu.com/explore/') + key
    summary = card.get('summary') or card.get('intro') or ''
    meta = dict(intake_stage='candidate', title=card.get('title') or key, folder_name=folder,
                author=card.get('author') or '', tags=card.get('tags', []), summary=summary,
                capture_status='card', body_status='excerpt' if summary else 'missing')
    if platform == 'xiaohongshu':
        meta['xsec_url'] = media.open_link(card.get('url') or url, url)
    if card.get('time'):
        meta['collected_at'] = _date(card['time'])
    if card.get('duration'):
        meta['duration'] = card['duration']
    covers = card.get('images') or [card.get('cover')]
    if covers[0]:
        try:
            meta['cover'] = media.public_url(covers[0], platform)
            if platform != 'bilibili':
                pause()
            data = batch.resource(platform, covers[0], platform)
            meta['cover_file'] = media.store_image(stage, 'cover', data)
        except ValueError as exc:
            batch.warn(key, f'封面 · {exc}')
    return url, meta


def _view(batch, bv):
    data = _bili(batch.http, f'/x/web-interface/view/detail?bvid={bv}', bili_video.view)
    if data.get('bvid') != bv:
        raise ValueError('视频详情与收藏的 BV 号不一致')
    return data


def _prepare(batch, row, folder, stage, *, only_track=False):
    """Do network work in a private stage. Only the coordinator publishes files."""
    bv = row['bvid']
    detail = _view(batch, bv)
    meta = dict(title=detail.get('title') or row.get('title') or bv,
                author=detail.get('author') or row.get('author') or '', folder_name=folder,
                tags=detail.get('tags', []), summary=detail.get('summary') or row.get('intro') or '',
                section=detail.get('section') or '', pages=detail.get('pages', []), stat=detail.get('stat', {}),
                pubdate=detail.get('pubdate'), duration=row.get('duration'), capture_status='complete',
                body_status='excerpt' if detail.get('summary') or row.get('intro') else 'missing')
    if row.get('time'):
        meta['collected_at'] = _date(row['time'])
    _subtitles(batch, bv, detail, stage, meta)
    if not only_track:
        batch.images('bilibili', bv, [detail.get('cover') or row.get('cover')], stage, meta)
    return 'https://www.bilibili.com/video/' + bv, meta


def bili_detail(batch, row, folder, *, only_track=False):
    """Explicit approvals and repairs are always one exact ID at a time."""
    with _staging(batch.root) as stage:
        try:
            url, meta = _prepare(batch, row, folder, stage, only_track=only_track)
        except ValueError as exc:
            batch.skip(row['bvid'], str(exc))
            return
        batch.save(url, meta, stage)


def _fetch_one(batch, row, folder, stage):
    # No shared counters or business writes in workers. Each can signal a
    # challenge immediately, before the next window of requests is issued.
    job = copy(batch)
    job.receipt = dict(warnings=[])
    try:
        if folder == '吃的':
            url, meta = _prepare(job, row, folder, stage)
        else:
            url, meta = _candidate(job, 'bilibili', row['bvid'], row, folder, stage)
    except NeedsLogin:
        batch.http.stop.set()
        raise
    return url, meta, job.receipt['warnings']


def bilibili(batch, chosen):
    """At most four HTTP reads in flight. Keep ordered, per-item commits."""
    upcoming = []
    for row, folder in _sync_videos(batch, chosen):
        if batch.known('bilibili', row['bvid'], folder == '吃的'):
            batch.skip(row['bvid'])
        else:
            upcoming.append((row, folder))
    if not upcoming:
        return
    width = 4
    work = iter(upcoming)
    jobs = deque()
    with _staging(batch.root) as temp, ThreadPoolExecutor(max_workers=width) as pool:
        def enqueue():
            if batch.http.stop.is_set():
                return
            pair = next(work, None)
            if pair:
                row, folder = pair
                stage = temp/row['bvid']
                stage.mkdir()
                jobs.append((row['bvid'], stage, pool.submit(_fetch_one, batch, row, folder, stage)))

        for _ in range(width):
            enqueue()
        while jobs:
            bv, stage, future = jobs.popleft()
            try:
                url, meta, warnings = future.result()
            except ValueError as exc:
                batch.skip(bv, str(exc))
            else:
                batch.receipt['warnings'].extend(warnings)
                batch.save(url, meta, stage)
            enqueue()


# Follow the same visible "我" and "收藏" controls as the signed-in user.
# A link in somebody else's post or an arbitrary profile URL is not identity.
_XHS_IDENTITY = r"""
const profile = path => /^\/user\/profile\/[\w-]+\/?$/.test(path);
const myLink = () => all(document,
    'li.user.side-bar-component a.link-wrapper, .bottom-menu-component a.bottom-channel[href], nav a[href], aside a[href], .side-bar a[href], [role="navigation"] a[href]'
).find(a => {
    if (!a.href || a.closest('section.note-item,.note-container')) return false;
    const url=new URL(a.href);
    return url.origin===location.origin && profile(url.pathname) &&
        /^(我|我的|我的主页)$/.test(text(a.querySelector('.channel')) || text(a));
});
const ownPage = () => {
    if (!profile(location.pathname)) return false;
    const mine=myLink();
    if (mine) return new URL(mine.href).pathname.replace(/\/$/,'')===location.pathname.replace(/\/$/,'');
    return all(document,'button, .edit-profile, [role="button"]').some(b => text(b)==='编辑资料');
};
await until(()=>ownPage() || myLink(),4800);
if (blocked()) return needs();
if (!ownPage() && !myLink()) return needs('未找到本人入口，请在小红书专用窗口确认登录');
"""


def confirm_xhs(ctx):
    """Check only the open dedicated tab. No navigation, collection or profile data."""
    try:
        result = _read(ctx, 'xiaohongshu', _XHS_IDENTITY + 'return {logged_in:true};')
        if result.get('logged_in') is not True:
            raise ValueError('专用窗口未返回登录确认，请重新检查')
    except NeedsLogin:
        return dict(ok=True, platform='xiaohongshu', confirmed=False, needs_login=False,
                    logged_in=ctx.accounts['xiaohongshu']['logged_in'],
                    message='未确认小红书登录，请在专用窗口检查本人入口或安全验证')
    account = dict(logged_in=True, needs_login=False)
    ctx.accounts['xiaohongshu'] = account
    return dict(ok=True, platform='xiaohongshu', confirmed=True,
                message='小红书已登录，可以同步收藏', **account)


_XHS_OWNER = _XHS_IDENTITY + r"""
const favorite = () => all(document,'[role="tab"], .reds-tab-item, .tab-item, .tabs-item').find(el =>
    /^收藏(?:\s*\d+)?$/.test(text(el)));
const selected = tab => tab && (tab.getAttribute('aria-selected') === 'true' ||
    /(?:^|\s|-)active(?:$|\s)|(?:^|\s|-)selected(?:$|\s)/.test(tab.className));
const collection = () => all(document,'#userCollectFeeds, #userCollectedFeeds, [data-type="collect"] .feeds-container')[0];
if (step==='start' && !ownPage()) {
    // The site's own link performs a client-side transition. A full reload
    // of the same path can redirect to 404 after the URL first looks right.
    const me=myLink();
    if (!me || (me.target && me.target!=='_self'))
        return {error:'请在专用窗口点“我”进入本人主页后继续'};
    me.click();
    return {entering:'profile'};
}
await until(()=>ownPage() && (collection() || (step==='favorites' ? selected(favorite()) : favorite())),6000);
if (blocked()) return needs();
if (!ownPage()) return {error:'没有进入本人主页，请在专用窗口确认“我”后继续'};
if (step!=='favorites' && !selected(favorite()) && !collection() && favorite()) {
    favorite().click();
    return {entering:'favorites'};
}
if (blocked()) return needs();
if (!ownPage() || !(selected(favorite()) || collection()))
    return {error:'未能打开本人的收藏标签，请检查专用窗口'};
// An active tab often has no named feed. Document has no closest() or
// innerText, so use an Element in both the named and the unnamed layout.
const root = collection() || document.body;
const cards = () => all(root,'section.note-item, .feeds-container .note-item').filter(card=>
    !card.closest('#userPostedFeeds, #userLikedFeeds'));
const empty = () => /暂无收藏|还没有收藏|还没有内容/.test(text(root));
await until(()=>cards().length || empty(),6000);
if (blocked() || !ownPage() || !(selected(favorite()) || collection())) return needs();
// querySelector with a selector list uses DOM order. A hidden permalink
// before the cover can have the same ID, but no in-page click handler.
const linkOf = card => all(card,'a.cover[href]')[0] ||
    all(card,'a[href*="/explore/"], a[href*="/discovery/item/"]')[0];
const noteID = link => {
    if (!link) return '';
    const url=new URL(link.href);
    if (url.origin !== location.origin) return '';
    const m=url.pathname.match(/^\/(?:explore|discovery\/item|user\/profile\/[\w-]+)\/([\w-]{6,64})\/?$/);
    return m ? m[1] : '';
};
const images = (node,selector) => Array.from(node.querySelectorAll(selector))
    .map(i=>i.currentSrc || i.getAttribute('data-src') || i.src)
    .filter(url=>url && /^(https:)?\/\//.test(url));
const tags = node => all(node,'.tag,.hashtag,a[href*="/search_result"]').map(text).filter(Boolean);
const nextPage = async () => {
    const last=cards().at(-1);
    if (last) last.scrollIntoView({block:'end',behavior:'instant'});
    const host=last?.closest('.user-page, .scroll-container, main');
    if (host && host.scrollHeight>host.clientHeight) host.scrollTop=host.scrollHeight;
    else window.scrollTo(0,document.documentElement.scrollHeight);
    await wait(900);
    return !blocked() && ownPage() && !!(selected(favorite()) || collection());
};
"""

_XHS_CARD_START = _XHS_OWNER + r"""
if (%s) {
    if (!await nextPage()) return needs();
}
const rows=[];
for (const card of cards()) {
    const link=linkOf(card), id=noteID(link);
    if (!id) continue;
    const title=text(card.querySelector('.title, .note-title'));
"""
_XHS_CARD_DETAILS = r"""
    rows.push({id,url:link.href,title,
        author:text(card.querySelector('.author .name, .author-name, .nickname')),
        summary:text(card.querySelector('.desc, .note-desc, .content')), tags:tags(card),
        images:images(card,'.cover img,.note-image,.swiper img')});
"""
_XHS_CARD_END = r"""
}
if (!rows.length && !empty()) return {error:'未找到可确认的收藏卡片，请等我的收藏加载完成后再试'};
return {rows,user:text(document.querySelector('.user-name, .user-nickname')),empty:empty()};
"""

_XHS_CARDS = _XHS_CARD_START + _XHS_CARD_DETAILS + _XHS_CARD_END
_XHS_LIST = _XHS_CARD_START + 'rows.push({id,title});' + _XHS_CARD_END
_XHS_COVERS = _XHS_CARD_START + """rows.push({id,
    cover:images(card,'.cover img,.note-image,.swiper img')[0]});""" + _XHS_CARD_END

_XHS_NOTE = _XHS_OWNER + r"""
const key=%s;
const panel=()=>all(document,'#noteContainer, .note-detail-mask .note-container, .note-detail-mask')[0];
if (panel()) return {error:'请先关闭已打开的笔记，再从收藏页同步'};
// A new login window starts at page one, even for an approved page-two
// candidate. Compare identifiers only. Never open any neighbouring note.
const seen=new Set();
let card;
for (let page=1; page<=5; page++) {
    const before=seen.size;
    const visibleCards=cards();
    card=visibleCards.find(node=>noteID(linkOf(node))===key);
    if (card) break;
    for (const node of visibleCards) seen.add(noteID(linkOf(node)));
    if (seen.size===before || seen.size>=100 || page===5) break;
    if (!await nextPage()) return needs();
}
if (!card) return {unavailable:'近期收藏中未找到这条笔记，仍保留候选'};
if (performance.now()>=deadline) return {error:'等待收藏页过久，保留勾选'};
const before=location.href;
const link=linkOf(card);
if (link.target==='_blank') return {unavailable:'此笔记要求另开窗口，仍保留收藏卡片'};
const authorOf = el => text(el.querySelector('.author-wrapper .name,.author .name,.author-name,.nickname,.user-name'));
const cardAuthor=authorOf(card);
const started=performance.now();
link.click();
// The shell and the comments can arrive before the post. Wait for the
// post's own text, not an empty element or a comment with the same class.
// Use only the open note. A live photo in imageList is not a video post.
const videoInfo = el => {
    const map = window.__INITIAL_STATE__?.note?.noteDetailMap;
    const item = (map?.[key] || map?._value?.[key])?.note;
    const players = [...el.querySelectorAll('video')];
    const player = players[0];
    if (item && item.noteId !== key) return {note_type:'unknown'};
    if (item?.type==='normal' && !item.video) return {note_type:'normal'};
    const streams = item?.video?.media?.stream;
    const stream = ['h264','h265','av1'].flatMap(c=>streams?.[c] || []).find(v=>v.masterUrl);
    if (item?.type==='video' || item?.video || player) {
        const video = {note_type:'video'};
        if (cardAuthor && authorOf(el)!==cardAuthor) return video;
        if (stream) return {...video, video_url:stream.masterUrl};
        // A blob player can have frames but no currentSrc. Accept only a
        // single fresh playback URL while this exact detail owns the route.
        if (currentID()!==key || players.length!==1 || player.readyState<2) return video;
        const src = player.currentSrc || player.src;
        if (src?.startsWith('https://')) return {...video, video_url:src};
        const urls = new Set();
        for (const e of performance.getEntriesByType('resource')) {
            if (e.startTime < started || e.responseStatus!==206 ||
                !['video','fetch','xmlhttprequest'].includes(e.initiatorType)) continue;
            const u=new URL(e.name);
            if (u.hostname.endsWith('.xhscdn.com') && /\.mp4$/i.test(u.pathname)) urls.add(e.name);
        }
        if (urls.size===1) video.video_url=[...urls][0];
        return video;
    }
    return {note_type:'unknown'};
};
const currentID=()=>location.pathname.split('/').filter(Boolean).at(-1);
const description = el => {
    if (!el) return;
    const node = all(el,'#detail-desc')[0] || all(el,'.note-content .desc')[0] ||
        all(el,'.note-content .note-text')[0];
    return text(node) ? node : undefined;
};
const gallery = el => images(el,'.media-container .swiper-slide img,.note-slider img,.swiper-wrapper img,.note-images img');
await until(()=>{
    const el=panel();
    if (!el) return false;
    // A second stream or a late player can appear after the poster.
    // Wait to classify network-only playback until the detail interval ends.
    if (el.querySelector('video') || videoInfo(el).note_type==='video') return false;
    if (!description(el)) return false;
    // A gallery is populated independently of the text. Video and plain
    // text posts do not need image URLs to finish.
    return !el.querySelector('.media-container,.note-slider,.swiper-wrapper,.note-images') ||
        gallery(el).length;
},6000);
if (blocked()) return needs();
const note=panel();
if (!note) return {error:'未读到笔记详情，仍保留收藏卡片'};
const current=location.pathname.split('/').filter(Boolean).at(-1);
if (location.href!==before && current!==key && current!==new URL(before).pathname.split('/').at(-1))
    return {error:'笔记已切换，停止读取当前详情'};
const body=description(note);
const stamp=note.querySelector('time,.bottom-container .date,.date');
const result={title:text(note.querySelector('#detail-title,.note-content .title')),
    desc:text(body),tags:tags(body || note),pubdate:stamp?.dateTime || text(stamp),
    author:authorOf(note),
    images:gallery(note), ...videoInfo(note)};
if (blocked()) return needs();
const close=all(document,'.note-detail-mask .close-circle,.note-detail-mask .close,'+
    '#noteContainer [aria-label="关闭"], .note-detail-mask [aria-label="关闭"]')[0];
if (close) close.click();
else if (location.href!==before && current===key) history.back();
// Closing the overlay can precede the return to the profile route.
const returned=()=>!panel() && ownPage() && (selected(favorite()) || collection());
await until(returned,2000);
if (blocked()) return needs();
if (!returned()) result.stop=true;
return result;
"""


def _collection(ctx, code):
    """End each click before a replaced document can destroy its evaluation.

    A site route can replace the entire page or only its DOM. Re-read identity
    and the activated tab in the current document. Never repeat either click.
    """
    def run(step, **kwargs):
        return _read(ctx, 'xiaohongshu', f"const step='{step}';"+code, **kwargs)

    data = run('start')
    if data.get('entering') == 'profile':
        data = run('profile', previous=data['tab'])
    if data.get('entering') == 'favorites':
        data = run('favorites', previous=data['tab'])
    return data


def xhs_detail(batch, card):
    key = card['id']
    url = 'https://www.xiaohongshu.com/explore/' + key
    link = media.open_link(card.get('url') or url, url)
    pause()
    # A missing card affects one item. Losing the page invalidates the
    # shared collection for every remaining ID. Let the batch stop once.
    try:
        detail = _collection(batch.ctx, _XHS_NOTE % json.dumps(key))
    except PageTimeout as exc:
        raise PageTimeout(f'打开笔记详情或返回收藏页时中断。{exc}') from exc
    if detail.get('unavailable'):
        batch.skip(key, detail['unavailable'])
        return False
    desc = detail.get('desc', '').strip()
    if not desc and detail.get('note_type') != 'video':
        message = '详情有图片，未读到正文' if detail.get('images') else '没有读到完整正文'
        batch.skip(key, message+'，保留为候选')
        return detail.get('stop', False)
    tags = card.get('tags', []) + detail.get('tags', []) + re.findall(r'#([^\s#]+)', desc)
    meta = dict(title=detail.get('title') or card.get('title') or key,
                author=detail.get('author') or card.get('author', ''), summary=desc,
                tags=list(dict.fromkeys(t.strip().lstrip('#') for t in tags if t.strip().lstrip('#'))),
                folder_name='我的收藏', pubdate=detail.get('pubdate', ''), images=[],
                capture_status='complete', body_status='ready', transcript_status='text_ready')
    if link:
        meta['xsec_url'] = link
    urls = detail.get('images') or card.get('images', [])
    if len(urls) > 64:
        batch.warn(key, '单条笔记最多缓存 64 张图片')
    with _staging(batch.root) as stage:
        batch.images('xiaohongshu', key, urls[:64], stage, meta)
        meta.update(xhs_video.collect(detail, stage, card.get('author')))
        if not desc:
            meta.update(body_status='missing', transcript_status='none')
        if not desc or meta['video_status'] not in ('ready', 'no_video'):
            meta['capture_status'] = 'partial'
            batch.warn(key, '笔记未完整收录，视频状态 ' + meta['video_status'])
        batch.save(url, meta, stage)
    return detail.get('stop', False)


def _xhs_rows(ctx, limit, script):
    """Keep the platform order and skip repeated cards across scrolls."""
    seen = set()
    for page in range(limit):
        data = _collection(ctx, script % ('true' if page else 'false'))
        if not isinstance(data.get('rows'), list):
            raise ValueError('小红书没有返回收藏列表')
        ctx.accounts['xiaohongshu'] = dict(logged_in=True, user=data.get('user', ''))
        previous = len(seen)
        for row in data['rows']:
            key = row.get('id', '')
            if key in seen or not re.fullmatch('[a-zA-Z0-9_-]{6,64}', key):
                continue
            seen.add(key)
            yield row
            if len(seen) >= limit:
                return
        if len(seen) == previous:
            return


def restore_covers(batch, targets):
    """Only fetch a requested ID's current thumbnail, never a stored or caller-supplied URL."""
    if not targets:
        return
    for row in _xhs_rows(batch.ctx, 100, _XHS_COVERS):
        target = targets.pop(row['id'], None)
        if not target:
            continue
        if row.get('cover'):
            pause()
            try:
                data = batch.resource('xiaohongshu', row['cover'], 'xiaohongshu')
                media.cache_preview(*target, data)
                batch.receipt['restored'] += 1
            except ValueError:
                batch.warn(row['id'], '未取得有效的收藏卡片图片')
        if not targets:
            return


def xiaohongshu(batch):
    """Finish each card before the next scroll, preserving progress on verification."""
    consecutive = 0
    for row in _xhs_rows(batch.ctx, batch.limit, _XHS_CARDS):
        key = row['id']
        if batch.known('xiaohongshu', key, False):
            batch.skip(key)
            consecutive += 1
            if batch.early and consecutive >= 2:
                return
        else:
            consecutive = 0
            with _staging(batch.root) as stage:
                url, meta = _candidate(batch, 'xiaohongshu', key, row, '我的收藏', stage)
                batch.save(url, meta, stage)


def recent(ctx, platform, folder_id, limit):
    if platform == 'bilibili':
        with bili_access.session(ctx) as http:
            folders = _favorites(http, [folder_id])['folders']
            chosen = [f for f in folders if f['selected']]
            if not chosen:
                raise ValueError('当前账号没有这个收藏夹，请核对收藏夹 ID')
            rows = _list_videos(http, chosen, limit)
        for row, title in rows:
            bv = row['bvid']
            yield dict(platform=platform, id=bv, title=row['title'], folder=title,
                       folder_id=folder_id, time=_date(row['time']) or None,
                       url='https://www.bilibili.com/video/'+bv)
    else:
        # No credential or signed URL leaves the dedicated browser.
        for row in _xhs_rows(ctx, limit, _XHS_LIST):
            yield dict(platform=platform, id=row['id'], title=row.get('title') or '',
                       folder='我的收藏', time=None,
                       url='https://www.xiaohongshu.com/explore/'+row['id'])
