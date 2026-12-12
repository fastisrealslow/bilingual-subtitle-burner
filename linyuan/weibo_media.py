"""Select actual playable MP4, not the misleading 480p 'HD' shortcut."""
import re
from urllib.parse import urlsplit


def best_mp4(media):
    choices=[]
    for row in media.get('playback_list') or []:
        if not isinstance(row,dict):continue
        info=row.get('play_info') or {}
        if not isinstance(info,dict):continue
        url=info.get('url')
        if not isinstance(url,str):continue
        parsed=urlsplit(url)
        if parsed.scheme not in {'http','https'} or not parsed.path.lower().endswith('.mp4'):
            continue
        if info.get('mime') not in (None,'video/mp4'):continue
        try:
            width,height=int(info.get('width') or 0),int(info.get('height') or 0)
            bitrate=int(info.get('bitrate') or 0)
        except (ValueError,TypeError):continue
        if min(width,height)<=0 or min(width,height)>1080 or max(width,height)>1920:
            continue
        choices.append((min(width,height),width*height,bitrate,url))
    if choices:return max(choices)[-1]
    for key in ('mp4_720p_mp4','stream_url_hd','stream_url','mp4_hd_url','mp4_sd_url'):
        url=media.get(key)
        if isinstance(url,str) and urlsplit(url).scheme in {'http','https'}:
            return url
    return ''


# Only the extractor name, status ID and the length of this fixed endpoint
# are needed. Never put the signed media URL in the path manifest or logs.
LEGACY_YOUKU = 'https://api.youku.com/videos/player/file?'
RECEIPT = f'after_move:%(extractor_key)s %(id)s %(url).{len(LEGACY_YOUKU)}s'


class WeiboRejected(RuntimeError):
    """A confirmed mismatch, dead embed or explicit access restriction."""


def access_denied(message):
    return bool(re.search(r'Youku server reported error -6004\b|已限制播放|HTTP Error (?:401|403|412)\b',
                          message, re.I))


def check_download(mid, receipt, html):
    """Use the actual selected format, never a suggested video or banner."""
    fields = receipt.strip().split(' ', 2)
    if len(fields) != 3 or fields[:2] != ['Weibo', mid] or '\n' in receipt.strip():
        raise WeiboRejected('下载器未能确认唯一的微博原帖身份')
    if html:
        if access_denied(html.decode('utf-8', 'ignore')):
            raise WeiboRejected('微博视频访问受限，停止下载')
        if fields[2] == LEGACY_YOUKU and b'g.alicdn.com' in html and '淘宝网'.encode() in html:
            raise WeiboRejected('微博内嵌优酷旧接口返回淘宝错误页，未取得视频')
        raise RuntimeError('微博下载返回 HTML 页面，未取得视频')


def html_prefix(path):
    with path.open('rb') as source:
        prefix = source.read(8192)
    if re.match(br'(?:\xef\xbb\xbf)?\s*(?:<!doctype\s+html\b|<html\b)', prefix, re.I):
        return prefix
    return b''
