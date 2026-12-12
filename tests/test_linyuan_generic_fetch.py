"""Real format selection and media validation for the #706 JPG incident."""
import json
from pathlib import Path
import subprocess
import sys

import pytest
from yt_dlp import YoutubeDL
from yt_dlp.utils import ExtractorError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import ci_fetch_generic as g
import ci_fetch_bilibili as b


def test_timeout_kills_downloader_and_merger_process_group(monkeypatch):
    calls=[]
    class Process:
        pid=4321
        def communicate(self,timeout=None):
            if timeout is not None:raise subprocess.TimeoutExpired('download',timeout)
            calls.append('reaped');return None,''
    def popen(command,**kw):
        assert kw['start_new_session'] is True
        return Process()
    monkeypatch.setattr(g.subprocess,'Popen',popen)
    monkeypatch.setattr(g.os,'killpg',lambda *args:calls.append(args))
    with pytest.raises(TimeoutError,match='预算耗尽'):g.run_download(['download'],timeout=1)
    assert calls==[(4321,g.signal.SIGKILL),'reaped']


def test_download_timeout_retains_partial_and_writes_retryable_source_report(tmp_path,monkeypatch):
    partial=tmp_path/'video.mp4.part';partial.write_bytes(b'partial checkpoint')
    def fail(*a,**kw):
        assert 0<kw['timeout']<=55
        raise TimeoutError('download budget exhausted')
    monkeypatch.setattr(g,'run_download',fail)
    report=tmp_path/'source_quality.json'
    with pytest.raises(TimeoutError):g.fetch('https://example.test/media',tmp_path,report,budget_sec=55)
    r=json.loads(report.read_text())
    assert r['retryable'] is True and r['passed'] is False and r['failure_stage']=='source-fetch'
    assert partial.read_bytes()==b'partial checkpoint'


def test_metadata_time_counts_against_the_download_deadline(tmp_path,monkeypatch):
    clock=iter([100,102]);monkeypatch.setattr(g.time,'monotonic',lambda:next(clock))
    monkeypatch.setattr(g,'run_download',lambda *a,**kw:pytest.fail('No download after budget exhaustion'))
    with pytest.raises(TimeoutError):g.fetch('https://example.test/media',tmp_path,tmp_path/'report.json',budget_sec=1)
    assert json.loads((tmp_path/'report.json').read_text())['retryable']


def select(formats, selector=g.FORMAT):
    with YoutubeDL({'format': selector, 'quiet': True, 'no_warnings': True}) as ydl:
        return ydl.process_ie_result(dict(id='706', title='source', extractor='Weibo',
                                         formats=formats), download=False)


def preview():
    return dict(format_id='scrubber_hd', url='https://example.test/preview.jpg', ext='jpg')


def test_real_selector_rejects_706_preview_that_old_fallback_selected():
    assert select([preview()], 'bv*[height<=1080]+ba/b[height<=1080]/b')['ext'] == 'jpg'
    with pytest.raises(ExtractorError, match='Requested format is not available'):
        select([preview()])


def test_real_selector_preserves_highest_media_and_split_audio():
    formats = [preview(), dict(format_id='720', url='https://example.test/720.mp4',
        ext='mp4', height=720, vcodec='h264', acodec='aac'),
        dict(format_id='1080', url='https://example.test/1080.mp4', ext='mp4',
             height=1080, vcodec='h264', acodec='none'),
        dict(format_id='audio', url='https://example.test/audio.m4a', ext='m4a',
             vcodec='none', acodec='aac')]
    chosen = select(formats)
    assert [f['format_id'] for f in chosen['requested_formats']] == ['1080', 'audio']


def test_actual_download_path_ignores_stale_jpg_and_sidecars(monkeypatch, tmp_path):
    (tmp_path/'video.jpg').write_bytes(b'old cache')
    (tmp_path/'video.mp4.download.json').write_text('{}')
    media = tmp_path/'video.mp4'
    media.write_bytes(b'mocked media; separately validated below')
    def download(*args, **kwargs):
        (tmp_path/'downloaded-path.txt').write_text(str(media)+'\n')
    monkeypatch.setattr(g, 'run_download', download)
    checked = []
    monkeypatch.setattr(g, 'validate_media', lambda path: checked.append(path))
    assert g.fetch('https://example.test/source', tmp_path, tmp_path/'report.json') == media
    assert checked == [media]


def test_small_unpaired_tail_is_trimmed_then_fully_revalidated(tmp_path):
    media=tmp_path/'video.mp4'
    subprocess.run([
        'ffmpeg','-y','-loglevel','error','-f','lavfi','-i',
        'color=size=96x64:rate=5:duration=125','-f','lavfi','-i',
        'sine=frequency=440:sample_rate=8000:duration=121.6',
        '-c:v','libx264','-preset','ultrafast','-c:a','aac',str(media),
    ],check=True)
    with pytest.raises(RuntimeError,match='时长漂移'):
        b.validate_media(media)
    proof=g.normalize_small_unpaired_tail(media)
    result=b.validate_media(media)
    assert 3.0<proof['trimmed_tail_sec']<4.0
    assert 120<result['duration']<123


def test_large_or_short_track_mismatch_is_never_trimmed(monkeypatch,tmp_path):
    media=tmp_path/'video.mp4';media.write_bytes(b'media')
    result=subprocess.CompletedProcess([],0,json.dumps(dict(streams=[
        dict(codec_type='video',duration='125'),dict(codec_type='audio',duration='118')])), '')
    monkeypatch.setattr(g.subprocess,'run',lambda *a,**k:result)
    with pytest.raises(RuntimeError,match='不在安全修复范围'):
        g.normalize_small_unpaired_tail(media)


def test_missing_real_format_writes_retryable_report(monkeypatch, tmp_path):
    (tmp_path/'downloaded-path.txt').write_text('stale path\n')
    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, ['yt-dlp'])
    monkeypatch.setattr(g, 'run_download', fail)
    report = tmp_path/'report.json'
    with pytest.raises(subprocess.CalledProcessError):
        g.fetch('https://example.test/source', tmp_path, report)
    result = json.loads(report.read_text())
    assert result['retryable'] and not result['passed']
    assert result['failure_stage'] == 'source-fetch'
    assert not (tmp_path/'downloaded-path.txt').exists()


def test_real_jpg_rejected_by_media_gate_with_report(monkeypatch, tmp_path):
    jpg = tmp_path/'video.jpg'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=size=64x64',
                    '-frames:v','1',str(jpg)], check=True)
    report = tmp_path/'source_quality.json'
    monkeypatch.setattr(sys, 'argv', ['fetch', '--validate-only', str(jpg),
                                      '--failure-report', str(report)])
    with pytest.raises(RuntimeError, match='audio=0'):
        b.main()
    result = json.loads(report.read_text())
    assert result['retryable'] and not result['passed']
    assert 'audio=0' in result['reason']


@pytest.mark.parametrize('stderr, retryable', [
    ('ERROR: Unsupported URL: https://www.163.com/v/video/VA7UULO86.html', False),
    ('WARNING: retrying\nERROR: Unsupported URL: https://example.test/?token=secret', False),
    ('ERROR: HTTP Error 403: Forbidden', True),
    ('ERROR: Requested format is not available', True),
    ('ERROR: timed out', True),
    ('WARNING: Unsupported URL: diagnostic only', True),
])
def test_extractor_support_failure_is_not_a_network_retry(monkeypatch, tmp_path, stderr, retryable):
    def fail(*args, **kwargs):
        assert kwargs['stderr'] is subprocess.PIPE and kwargs['text'] is True
        raise subprocess.CalledProcessError(1, ['yt-dlp'], stderr=stderr)
    monkeypatch.setattr(g, 'run_download', fail)
    report = tmp_path/'report.json'
    with pytest.raises(subprocess.CalledProcessError):
        g.fetch('https://example.test/source', tmp_path, report)
    result = json.loads(report.read_text())
    assert result['retryable'] is retryable
    assert result['failure_stage'] == 'source-fetch' and not result['passed']
    assert 'secret' not in result['reason']
    if not retryable:
        assert '不支持此素材地址' in result['reason']


def test_complete_cache_follows_validation_in_production():
    workflow=(Path(__file__).resolve().parents[1]/'.github/workflows/linyuan-produce-cn.yml').read_text()
    assert workflow.index('name: 素材质量门禁') < workflow.index('name: 保存完整母片')
    assert 'if: steps.source_gate.outcome' in workflow
    assert 'ls _src/video.*' not in workflow


@pytest.mark.parametrize('stderr,broken', [('moov atom not found', True),
    ('Invalid data found when processing input', True), ('Permission denied', False), ('', False)])
def test_weibo_corrupt_final_does_not_block_resume(monkeypatch,tmp_path,stderr,broken):
    media=tmp_path/'video.mp4'
    media.write_bytes(b'error page')
    partial=tmp_path/'video.mp4.part'
    partial.write_bytes(b'checkpoint')
    monkeypatch.setattr(g.subprocess,'run',lambda *a,**kw:
        subprocess.CompletedProcess([],int(bool(stderr)),stderr=stderr))
    g.quarantine_broken_weibo_cache(tmp_path,'https://m.weibo.cn/detail/123',g.time.monotonic()+30)
    assert media.exists() != broken
    assert partial.read_bytes()==b'checkpoint'
    if broken:
        assert next(tmp_path.glob('rejected-*.bin')).read_bytes()==b'error page'
