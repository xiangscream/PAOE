"""Only the selected note's public playback address may reach the downloader.

URLs are transient. Publish a regular local MP4 only after decoding video
frames. Never treat a poster, audio track or successful HTTP status as video.
"""
from http.client import HTTPException
from pathlib import Path
import shutil
import subprocess
from urllib.error import HTTPError
from urllib.request import Request, HTTPRedirectHandler, build_opener

from .media import public_url

FILE = 'derived/video.mp4'
LIMIT = 512 * 1024 * 1024


class _Direct(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def playable(path: Path) -> bool:
    """Use only a local decoder and local file. Exclude attached cover streams."""
    decoder = shutil.which('ffmpeg')
    # Drive adds a temporary hard link during sync. We decode locally, without
    # serving these bytes to a web client or writing through the link.
    if not decoder or not path.is_file():
        return False
    with path.open('rb') as f:
        head = f.read(12)
    if head[4:8] != b'ftyp' or head[8:] in (b'avif', b'avis', b'heic', b'mif1'):
        return False
    try:
        run = subprocess.run([decoder, '-nostdin', '-v', 'error', '-xerror',
                              '-protocol_whitelist', 'file', '-f', 'mov', '-i', str(path),
                              '-map', '0:V:0', '-frames:v', '2', '-progress', 'pipe:1',
                              '-f', 'null', '-'], capture_output=True, timeout=30,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return run.returncode == 0 and b'frame=2' in run.stdout.splitlines()


def _download(url, dest):
    if url.startswith('http://'):
        url = 'https://' + url[7:]
    address = public_url(url, 'xiaohongshu', signed=True)
    req = Request(address, headers={'Referer': 'https://www.xiaohongshu.com/'})
    with build_opener(_Direct()).open(req, timeout=30) as response:
        size = int(response.headers.get('Content-Length', 0))
        if response.status == 206:
            if not size or response.headers.get('Content-Range') != f'bytes 0-{size-1}/{size}':
                return 'unavailable'
        elif response.status != 200:
            return 'unavailable'
        if size > LIMIT:
            return 'unavailable'
        total = 0
        with dest.open('xb') as f:
            while block := response.read(1024 * 1024):
                total += len(block)
                if total > LIMIT:
                    return 'unavailable'
                f.write(block)
        if size and size != total:
            return 'unavailable'
    return 'ready' if playable(dest) else 'unavailable'


def collect(detail, stage, author):
    """Stage one checked stream. A refusal never triggers another format or URL."""
    kind = detail.get('note_type', 'unknown')
    status = 'no_video' if kind == 'normal' else 'unavailable'
    url = detail.get('video_url')
    if author and detail.get('author') and author.strip() != detail['author'].strip():
        url = ''
        kind = 'unknown'
        status = 'unavailable'
    if kind == 'video' and isinstance(url, str) and url:
        tmp = stage/'video.part'
        try:
            status = _download(url, tmp)
        except HTTPError as exc:
            with exc:
                status = {401: 'forbidden', 403: 'forbidden', 410: 'expired'}.get(exc.code, 'unavailable')
        except (ValueError, OSError, HTTPException):
            # Transport errors may embed the entire signed URL.
            status = 'unavailable'
        if status == 'ready':
            dest = stage/FILE
            dest.parent.mkdir(exist_ok=True)
            tmp.replace(dest)
        else:
            tmp.unlink(missing_ok=True)
    return dict(note_type=kind, video_status=status, video_file=FILE if status == 'ready' else '')
