"""Bounded public media for one collection item. No arbitrary URL proxy.

Only the signed-in platform reader fetches media. An extension can submit
public references but cannot direct the server to load them. Local previews
are restricted to regular images belonging to the requested asset.
"""
import base64
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import NAMESPACE_URL, uuid5

from paos_plugin_host import local_path

MAX_BYTES = 5 * 1024 * 1024
HOSTS = {
    'bilibili': ('hdslb.com', 'biliimg.com'),
    'xiaohongshu': ('xhscdn.com',),
    'subtitle': ('hdslb.com', 'subtitle.bilibili.com'),
}
IMAGES = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}


def without_access(text):
    """Never copy a note's access query into Markdown, previews or an extension reply."""
    return re.sub(r'(?i)\bxsec_(?:token|source)=[^\s&#<>()\]]+', '（链接参数已省略）', text)


def open_link(url, canonical):
    """Keep a public note's own navigation parameters in its local asset only."""
    args = parse_qs(urlsplit(url).query)
    params = {k: args[k][0] for k in ('xsec_token', 'xsec_source') if args.get(k)}
    if 'xsec_token' not in params:
        return ''
    return canonical + '?' + urlencode(params)


def public_url(raw, kind, *, signed=False):
    """Accept only HTTPS endpoints on the platform's named public CDNs."""
    if not isinstance(raw, str) or len(raw) > 8192 or re.search(r'[\s\\\x00-\x1f]', raw):
        raise ValueError('媒体链接格式无效')
    url = urlsplit('https:' + raw if raw.startswith('//') else raw)
    host = url.hostname or ''
    if (url.scheme != 'https' or url.netloc.lower() != host or not url.path
            or not re.fullmatch('[a-z0-9.-]+', host)
            or not any(host == domain or host.endswith('.' + domain) for domain in HOSTS.get(kind, ()))):
        raise ValueError('请使用对应平台的 HTTPS 公共媒体链接')
    return url._replace(query=url.query if signed else '', fragment='').geturl()


def image_type(data):
    """A response header or filename alone cannot identify the image."""
    if len(data) > MAX_BYTES:
        raise ValueError('图片超过 5 MiB')
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    raise ValueError('图片需使用 JPEG、PNG 或 WebP')


def _image_path(folder, name):
    """Check the local image boundary without opening the image."""
    if not isinstance(name, str) or not re.fullmatch(
            r'derived/(?:[\w-]+/)*[\w-]+\.(?:jpg|jpeg|png|webp)', name, re.I):
        raise ValueError('只读本份收藏衍生目录中的图片')
    return _regular_image(folder/name)


def _regular_image(path):
    path = local_path(path)
    metadata = path.stat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise PermissionError('只读普通图片文件')
    return path


def image_issues(folder, cover, files=()):
    """Report current preview restrictions, never persist them in the asset."""
    names = [name for name in files if name.startswith('derived/images/')]
    if cover:
        names.append(cover)
    issues = {}
    for name in names:
        try:
            _image_path(folder, name)
        except PermissionError:
            issues[name] = 'protected'
        except (FileNotFoundError, NotADirectoryError):
            issues[name] = 'missing'
        except ValueError:
            issues[name] = 'unsupported'
    return issues


def _image_bytes(path):
    with path.open('rb') as source:
        data = source.read(MAX_BYTES+1)
    return IMAGES[image_type(data)], data


def read_image(folder, name):
    """Recheck on every request. A sync client can add a hard link after listing."""
    path = _image_path(folder, name)
    mime, data = _image_bytes(path)
    if mime != IMAGES[path.suffix.lower()[1:]]:
        raise ValueError('图片内容与扩展名不一致')
    return mime, data


def _preview_path(folder, item):
    """Keep card previews outside both the synchronized Assets and Data trees."""
    key = uuid5(NAMESPACE_URL, folder.as_uri() + '#' + item['synced_at'])
    return local_path(Path(os.environ['LOCALAPPDATA'])/'PAOE/Cache/intake'/f'{key.hex}.img')


def has_preview(folder, item):
    try:
        _regular_image(_preview_path(folder, item))
    except (FileNotFoundError, PermissionError):
        return False
    return True


def read_preview(folder, item):
    return _image_bytes(_regular_image(_preview_path(folder, item)))


def cache_preview(folder, item, data):
    """Publish only bytes freshly obtained from the user's own collection card."""
    image_type(data)
    path = _preview_path(folder, item)
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as workspace:
        temp = Path(workspace)/'cover'
        temp.write_bytes(data)
        temp.replace(path)


# The authenticated page is checked by the same reader before and after
# fetch. Use no cookies, no redirects, and cap the decompressed stream too.
_FETCH = """
const response = await fetch(%s, {credentials:'omit', redirect:'error',
                       referrerPolicy:'no-referrer', signal:AbortSignal.timeout(15000)});
if ([401,403,412,429].includes(response.status)) return {needs_login:true};
if (!response.ok) return {error:'媒体读取失败 HTTP ' + response.status};
const max=%d;
if (Number(response.headers.get('content-length'))>max) return {error:'媒体超过 5 MiB'};
const reader=response.body.getReader(), parts=[];
let length=0;
while (true) {
    const {value, done}=await reader.read();
    if (done) break;
    length+=value.length;
    if (length>max) {await reader.cancel();return {error:'媒体超过 5 MiB'};}
    parts.push(value);
}
const data=await new Promise((resolve,reject)=>{
    const file=new FileReader();
    file.onload=()=>resolve(file.result.split(',')[1]);
    file.onerror=()=>reject(file.error);
    file.readAsDataURL(new Blob(parts));
});
return {data};
"""


def fetch(read, raw, kind):
    """Read a recognized resource in the user's dedicated browser, into memory once."""
    address = public_url(raw, kind, signed=True)
    result = read(_FETCH % (json.dumps(address), MAX_BYTES))
    if not result.get('data'):
        raise ValueError('没有读到媒体正文')
    data = base64.b64decode(result['data'], validate=True)
    if len(data) > MAX_BYTES:
        raise ValueError('媒体超过 5 MiB')
    return data


def store_image(stage, stem, data):
    """Choose a suffix from verified bytes, not from a URL."""
    relative = 'derived/' + stem + '.' + image_type(data)
    target = stage/relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return relative
