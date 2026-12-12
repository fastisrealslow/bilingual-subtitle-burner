"""Download actual media, never a preview image or a stale glob match."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from urllib.parse import urlsplit

from ci_fetch_bilibili import validate_media
import weibo_media

# Some extractors expose scrubber images as playable formats (#706).
# Keep the existing resolution preference, excluding image formats in every branch.
FORMAT = ('(bv*[width<=?1920][height<=1920]+ba/b[width<=?1920][height<=1920]/b)'
          '[ext!=jpg][ext!=jpeg][ext!=png][ext!=webp][ext!=gif][ext!=mhtml]')
IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.mhtml'}


def run_download(command, *, timeout, check=True, stdout=None, stderr=subprocess.PIPE, text=True):
    """Stop the whole downloader/merger group before the workflow timeout."""
    process=subprocess.Popen(command,start_new_session=True,stdout=stdout,stderr=stderr,text=text)
    try:
        output,error=process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        process.communicate()
        raise TimeoutError('下载预算耗尽，保留未完成下载供后续续传') from None
    if check and process.returncode:
        raise subprocess.CalledProcessError(process.returncode,command,output=output,stderr=error)
    return subprocess.CompletedProcess(command,process.returncode,output,error)


def _paired_packet_proof(path, *, limit=125):
    """Prove continuity and bind every compressed audio packet to its clock."""
    import math
    result=subprocess.run(['ffprobe','-v','error','-show_packets','-show_streams',
        '-show_entries','stream=index,codec_type,start_time,duration:packet=stream_index,pts_time,duration_time,data_hash',
        '-show_data_hash','sha256','-of','json',str(path)],
        capture_output=True,text=True,timeout=80,check=True)
    doc=json.loads(result.stdout)
    streams=doc.get('streams') or []
    if len(streams)!=2 or {t.get('codec_type') for t in streams}!={'audio','video'}:
        raise RuntimeError('短片必须是唯一一对音视频轨')
    evidence={}
    for stream in streams:
        kind=stream['codec_type']
        start=float(stream['start_time']);duration=float(stream['duration'])
        packets=[(float(p['pts_time']),float(p['duration_time']),p['data_hash'])
                 for p in doc['packets'] if p['stream_index']==stream['index']]
        if kind=='video':
            evidence['decode_pts']=[packet[0] for packet in packets]
        packets.sort()
        if (start!=0 or not 20<=duration<=limit or not packets
                or not -.15<=packets[0][0]<=.002
                or not all(math.isfinite(t) and 0<length<=.15 and re.fullmatch('SHA256:[a-f0-9]{64}',digest)
                           for t,length,digest in packets)
                or any(abs(a+length-b)>.002 for (a,length,_),(b,_,_) in zip(packets,packets[1:]))
                or abs(packets[-1][0]+packets[-1][1]-duration)>.01):
            raise RuntimeError('短片首尾或中间音画包不连续，拒绝裁切')
        evidence[kind]=packets
    return evidence


def _verify_silent_slate(path, kept, proof, count):
    """Reject moving video, gaps, short reads and new scenes after the audio."""
    tail=[t for t,length,_ in proof['video'] if t>=kept]
    if not 60<=len(tail)<=1600:
        raise RuntimeError('无声片尾缺少可核验画面')
    # Decode every remaining frame. No sampling: even one scene invalidates it.
    pixels=192*108
    stream=subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-ss',str(kept),'-i',str(path),
        '-map','0:v:0','-an','-vf','scale=192:108:flags=area,format=gray',
        '-fps_mode','passthrough','-frames:v',str(len(tail)+1),'-f','rawvideo','-'],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=90).stdout
    if len(stream)!=len(tail)*pixels:
        raise RuntimeError('无声片尾帧数与原片时间轴不一致')
    # Frames retained for decoder dependencies stay in the source, even
    # when a corner logo fades at the cut. Verify every discarded frame.
    offset=count-(len(proof['video'])-len(tail))
    if not 0<=offset<len(tail):raise RuntimeError('无法定位无声尾卡边界')
    stream=stream[offset*pixels:]
    tail=tail[offset:]
    first=stream[:pixels]
    if sum(v>32 for v in first)>.14*pixels:
        raise RuntimeError('无声片尾不是暗底静态尾卡')
    reference=first
    for index,t in enumerate(tail):
        frame=stream[index*pixels:(index+1)*pixels]
        if frame==reference:continue
        if max(abs(v-w) for v,w in zip(frame,reference))<=5:continue
        # A fixed logo may disappear during the final second. No added
        # pixels or movement are allowed before or after this one change.
        if (reference is first and t-kept>=5 and tail[-1]-t<=1
                and sum(v>32 for v in frame)<.04*pixels
                and sum(frame)<sum(first)*.5
                and all(v<=w+5 for v,w in zip(frame,first))):
            reference=frame
            continue
        raise RuntimeError('无声片尾存在变化画面，拒绝裁切')
    return len(tail)


def normalize_small_unpaired_tail(media, max_trim=5.0, minimum_kept=120.0, *, verified_weibo=False):
    """Drop a small unmatched A/V tail without padding or re-encoding.

    Some single-file social-media MP4s legitimately end one track a few
    seconds before the other.  Rejecting before packet-tail validation makes
    those sources unrecoverable.  We only repair a bounded tail on an otherwise
    long source. Short verified Weibo files additionally require gap-free
    clocks and exact audio and video packet comparisons after remuxing.
    """
    media=Path(media)
    probe=subprocess.run([
        'ffprobe','-v','error','-show_entries','stream=codec_type,duration',
        '-of','json',str(media),
    ],capture_output=True,text=True,timeout=60,check=True)
    streams=json.loads(probe.stdout).get('streams') or []
    durations={}
    for row in streams:
        if row.get('codec_type') not in ('video','audio') or row.get('codec_type') in durations:
            continue
        try:durations[row['codec_type']]=float(row.get('duration') or 0)
        except (TypeError,ValueError):pass
    if set(durations)!= {'video','audio'}:
        raise RuntimeError('无法核对待修复文件的音视频时长')
    kept=min(durations.values());trim=abs(durations['video']-durations['audio'])
    # Only a receipt-bound, fully downloaded Weibo video with an unpaired
    # picture tail can qualify below the long-form threshold. Never drop audio.
    short=(verified_weibo and 20<=kept<minimum_kept and durations['video']>durations['audio']
           and 3.25<=trim<=3.55 and trim<=max_trim)
    slate=(verified_weibo and max_trim==5.0 and minimum_kept==120.0 and
           600<=kept and durations['video']<=1200 and durations['video']>durations['audio']
           and 5<trim<=min(25,kept*.025))
    if not slate and ((kept<minimum_kept and not short) or not 0<trim<=max_trim):
        raise RuntimeError(f'音视频尾部差异不在安全修复范围：保留{kept:.2f}s，裁切{trim:.2f}s')
    limit=1200 if slate else 125
    proof=_paired_packet_proof(media,limit=limit) if short or slate else None
    # With reordered frames the next complete decode prefix may include
    # a few verified static frames. Retain all original presentation times.
    upper=kept+(.30 if slate else .20)
    temp=media.with_name(media.stem+'.tail-normalized.mp4')
    temp.unlink(missing_ok=True)
    video_only=media.with_name(media.stem+'.video-prefix.mp4')
    count=None
    try:
        if proof:
            # A B-frame can be decoded after its future reference picture.
            # End on a complete prefix in both presentation and decode order.
            latest=-1.
            for i,pts in enumerate(proof['decode_pts']):
                latest=max(latest,pts)
                end,length,_=proof['video'][i]
                if latest==end and kept<=end+length<=upper:
                    if not slate:
                        count=i+1
                        break
                    count=i+1
                if end>upper:break
        if slate:
            if count is None:raise RuntimeError('无连续完整的画面前缀，拒绝裁切')
            slate_frames=_verify_silent_slate(media,kept,proof,count)
        # A muxer may instead find a complete prefix within the final
        # packet rounding tolerance. Require exactly the same evidence.
        if count is not None:
            subprocess.run(['ffmpeg','-y','-loglevel','error','-i',str(media),
                '-map','0:v:0','-c:v','copy','-frames:v',str(count),str(video_only)],
                check=True,timeout=90)
            args=['-i',str(video_only),'-i',str(media),'-map','0:v:0','-map','1:a:0','-c','copy']
        else:
            args=['-i',str(media),'-map','0:v:0','-map','0:a:0','-c','copy','-shortest']
        subprocess.run(['ffmpeg','-y','-loglevel','error',*args,
            '-movflags','+faststart',str(temp)],check=True,timeout=300)
        validate_media(temp)
        if proof:
            new=_paired_packet_proof(temp,limit=limit)
            video=new['video']
            if ((slate and len(video)!=count) or proof['audio']!=new['audio'] or video!=proof['video'][:len(video)]
                    or not (kept if slate else kept-.01)<=video[-1][0]+video[-1][1]<=upper):
                raise RuntimeError(f"短片复核：音频={proof['audio']==new['audio']} 画面={video==proof['video'][:len(video)]} "
                                   f"尾差={video[-1][0]+video[-1][1]-kept:.6f}")
        temp.replace(media)
    finally:
        temp.unlink(missing_ok=True)
        if count is not None:video_only.unlink(missing_ok=True)
    result=dict(original_durations=durations,trimmed_tail_sec=trim,kept_duration_sec=kept)
    if proof:
        result.update(preserved_audio_packets=len(proof['audio']),
                      trimmed_tail_sec=round(durations['video']-video[-1][0]-video[-1][1],6))
    if slate:result['checked_silent_slate_frames']=slate_frames
    return result


def quarantine_broken_weibo_cache(directory, url, deadline):
    """yt-dlp skips an existing final path, even a 1.95 KiB error page."""
    if urlsplit(url).hostname != 'm.weibo.cn':
        return
    path = directory / 'video.mp4'
    if not path.is_file() or path.is_symlink():
        return
    html = weibo_media.html_prefix(path)
    if html:
        # The failure cache is uploaded by CI. Don't retain error-page content.
        path.unlink()
        if weibo_media.access_denied(html.decode('utf-8', 'ignore')):
            raise weibo_media.WeiboRejected('微博视频访问受限，停止下载')
        print('[取源修复] 已清除误存为微博视频的 HTML 页面', flush=True)
        return
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('缓存核验前下载预算已耗尽')
    check = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
        'format=duration', '-of', 'json', str(path)], capture_output=True,
        text=True, timeout=min(30, remaining))
    if check.returncode and ('moov atom not found' in check.stderr or
                             'Invalid data found when processing input' in check.stderr):
        path.rename(directory / f'rejected-{time.time_ns()}.bin')
        print('[取源修复] 已隔离无法解析的微博缓存，按同一原始链接重新下载', flush=True)


def fetch(url, directory, failure_report, *, budget_sec=3300):
    if not 1<=budget_sec<=3600:raise ValueError('Expected a bounded download budget')
    deadline=time.monotonic()+budget_sec
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / 'downloaded-path.txt'
    manifest.unlink(missing_ok=True)
    weibo = False
    try:
        parsed = urlsplit(url)
        weibo = parsed.hostname == 'm.weibo.cn'
        status = re.fullmatch(r'/(?:status|detail)/([0-9]{10,25})/?', parsed.path) if weibo else None
        quarantine_broken_weibo_cache(directory, url, deadline)
        origin = None
        download_url, extra_args = url, []
        retries = ['--retries', '10', '--fragment-retries', '10']
        if status:
            # Retain normal transient transfer retries. A final HTML response
            # is checked below and never submitted again as a playable file.
            retries += ['--extractor-retries', '0']
            extra_args = ['--ignore-config', '--print', weibo_media.RECEIPT]
        if urlsplit(url).hostname=='www.p5w.net':
            from p5w_source import resolve
            origin=resolve(url)
            download_url=origin['media_url']
            extra_args=['--referer',url]
        from ci_fetch_ifeng import ARTICLE_HOSTS
        if urlsplit(url).hostname in ARTICLE_HOSTS:
            from ci_fetch_ifeng import fetch as fetch_ifeng
            media=fetch_ifeng(url,directory/'video.mp4')
            origin=Path(failure_report).parent/'source_origin.json'
            origin.parent.mkdir(parents=True,exist_ok=True)
            origin.write_text(media.with_suffix('.origin.json').read_text())
            return media
        from ci_fetch_netease import PAGE_HOSTS
        if urlsplit(url).hostname in PAGE_HOSTS:
            from ci_fetch_netease import resolve
            origin = resolve(url)
            download_url = origin['media_url']
            extra_args = ['--referer', url]
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('取源元数据已耗尽下载预算，未启动媒体下载')
        result = run_download([
            sys.executable, '-m', 'yt_dlp', '--no-playlist', '--continue',
            '--socket-timeout', '120', *retries,
            '--concurrent-fragments', '4', '-f', FORMAT, '--merge-output-format', 'mp4',
            '--format-sort', 'res:1080',
            '--print-to-file', 'after_move:filepath', str(manifest),
            '-o', str(directory / 'video.%(ext)s'), *extra_args, download_url,
        ], check=True, stdout=subprocess.PIPE if status else None,
           stderr=subprocess.PIPE, text=True, timeout=remaining)
        paths = manifest.read_text().splitlines()
        if len(paths) != 1:
            raise ValueError('下载器没有返回唯一的实际媒体路径')
        media = Path(paths[0]).resolve()
        if media.parent != directory or media.suffix.lower() in IMAGE_EXTENSIONS:
            raise ValueError('下载结果不是本次目录中的音视频文件，拒绝预览图')
        if status:
            html = weibo_media.html_prefix(media)
            try:
                weibo_media.check_download(status[1], result.stdout or '', html)
            except RuntimeError:
                manifest.unlink(missing_ok=True)
                if html:
                    media.unlink()
                else:
                    media.rename(directory / f'rejected-{time.time_ns()}.bin')
                raise
        try:
            valid = validate_media(media)
        except RuntimeError as exc:
            if not re.search(r'合流后音视频时长漂移 [0-9.]+s',str(exc)):
                raise
            proof=normalize_small_unpaired_tail(media,verified_weibo=bool(status))
            print('[取源修复] 已裁去无配对尾部：'+json.dumps(proof,ensure_ascii=False),flush=True)
            valid = validate_media(media)
        if origin:
            if abs(valid['duration'] - origin['declared_duration']) > 3:
                provider='全景网' if origin.get('provider')=='p5w' else '网易'
                raise ValueError(provider+'实际媒体时长与正文完整清单不符')
            from ci_fetch_bilibili import sha256_file
            with media.open('rb') as handle:
                origin['sha256'] = sha256_file(handle)
            report = Path(failure_report).parent/'source_origin.json'
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps(origin, ensure_ascii=False, indent=2)+'\n')
        return media
    except Exception as exc:
        report = Path(failure_report)
        report.parent.mkdir(parents=True, exist_ok=True)
        # Unsupported extractors cannot recover by retrying the identical URL.
        # Keep unknown/HTTP failures retryable; never infer a permanent ban from
        # a timeout or missing format. Persist a fixed reason, not signed URLs
        # or potentially credential-bearing downloader stderr.
        unsupported = (isinstance(exc, subprocess.CalledProcessError)
                       and re.search(r'(?im)^ERROR:\s*Unsupported URL:',
                                     exc.stderr or '') is not None)
        reason = ('下载器不支持此素材地址，需更换来源或接通专用下载器'
                  if unsupported else f'取源未完成：{type(exc).__name__}: {exc}')
        retryable = not (unsupported or isinstance(exc, weibo_media.WeiboRejected))
        if weibo and isinstance(exc, subprocess.CalledProcessError) and not unsupported:
            if weibo_media.access_denied(exc.stderr or ''):
                reason = '微博视频访问受限，停止下载'
                retryable = False
            else:
                reason = '微博下载器未能取得媒体'
        public_url = 'https://m.weibo.cn' + parsed.path if weibo else url
        report.write_text(json.dumps(dict(passed=False, retryable=retryable,
            failure_stage='source-fetch', source_url=public_url,
            reason=reason), ensure_ascii=False, indent=2))
        if weibo and isinstance(exc, subprocess.CalledProcessError):
            raise RuntimeError(reason) from None
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', required=True)
    parser.add_argument('--directory', required=True)
    parser.add_argument('--failure-report', required=True)
    parser.add_argument('--github-output', required=True)
    parser.add_argument('--budget-seconds',type=int,default=3300)
    args = parser.parse_args()
    media = fetch(args.url, args.directory, args.failure_report,budget_sec=args.budget_seconds)
    with open(args.github_output, 'a') as output:
        output.write(f'path={media}\n')


if __name__ == '__main__':
    main()
