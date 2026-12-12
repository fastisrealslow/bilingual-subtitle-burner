"""高清取源和可恢复下载的回归测试。"""

import importlib.util
import io
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parent.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BILI = _load("ci_fetch_bilibili_hd", ROOT / "linyuan/ci_fetch_bilibili.py")
FC = _load("fc_hd_download", ROOT / "linyuan/fc/index.py")


def test_flat_cookie_dictionary_does_not_silently_become_anonymous(monkeypatch,capsys):
    import json
    monkeypatch.setenv('BILIBILI_COOKIES',json.dumps({'SESSDATA':'test-session',
        'bili_jct':'test-csrf','DedeUserID':'123','non_cookie':7}))
    rows=BILI._configured_cookie_entries()
    assert {r['name']:r['value'] for r in rows}=={
        'SESSDATA':'test-session','bili_jct':'test-csrf','DedeUserID':'123'}
    assert capsys.readouterr().err==''


def test_biliup_cookie_format_is_preserved_and_never_logged(monkeypatch,capsys):
    import json
    for data in ({'cookie_info':{'cookies':[{'name':'SESSDATA','value':'test-private'}]}},
                 {'cookies':[{'name':'SESSDATA','value':'test-private'}]}):
        monkeypatch.setenv('BILIBILI_COOKIES',json.dumps(data))
        assert BILI._configured_cookie_entries()==[{'name':'SESSDATA','value':'test-private'}]
        logs=capsys.readouterr()
        assert not logs.out and not logs.err


def test_malformed_cookie_warning_never_contains_the_value(monkeypatch,capsys):
    monkeypatch.setenv('BILIBILI_COOKIES','SESSDATA=test-private-secret')
    assert BILI._configured_cookie_entries()==[]
    logs=capsys.readouterr()
    assert 'test-private-secret' not in logs.out+logs.err


def test_bilibili_selects_highest_compatible_stream_up_to_1080p():
    info = {"data": {"quality": 80, "dash": {
        "video": [
            {"height": 2160, "codecid": 7, "bandwidth": 999, "baseUrl": "4k"},
            {"height": 1080, "codecid": 13, "bandwidth": 900, "baseUrl": "av1"},
            {"height": 1080, "codecid": 7, "bandwidth": 700,
             "baseUrl": "avc", "backupUrl": ["avc-backup"]},
            {"height": 720, "codecid": 7, "bandwidth": 800, "baseUrl": "720"},
        ],
        "audio": [
            {"bandwidth": 64, "baseUrl": "audio-low"},
            {"bandwidth": 192, "baseUrl": "audio-high"},
        ],
    }}}

    selected = BILI.select_streams(info)

    assert selected["height"] == 1080
    assert selected["video"] == ["avc", "avc-backup"]
    assert selected["audio"] == ["audio-high"]
    assert selected["alternate_video"] == ["av1"]


def test_dash_retry_preserves_page_resolution_deadline_and_actual_manifest(tmp_path, monkeypatch):
    import json
    import urllib.error
    import pytest

    out = tmp_path/'video.mp4'
    calls = []
    def fetch(op, urls, referer, dest, deadline):
        calls.append((urls[0], referer, deadline))
        if urls == ['avc']:
            raise RuntimeError('track unavailable') from urllib.error.HTTPError(
                'avc', status, 'unavailable', {}, None)
        dest.write_bytes(b'track')

    monkeypatch.setattr(BILI, 'download_one', fetch)
    monkeypatch.setattr(BILI.subprocess, 'run', lambda *a, **kw: out.write_bytes(b'mux'))
    monkeypatch.setattr(BILI, 'validate_media', lambda path: dict(duration=85))
    streams = dict(video=['avc'], alternate_video=['av1'], audio=['aac'],
                   width=1280, height=720, expected_duration=85)
    status = 403
    with pytest.raises(RuntimeError):
        BILI.download(None, streams, 'page', out, deadline=123)
    assert calls == [('avc', 'page', 123)]
    calls.clear()
    status = 503
    BILI.download(None, streams, 'page', out, deadline=123)
    assert calls == [(track, 'page', 123) for track in ('avc', 'av1', 'aac')]
    manifest = json.loads((tmp_path/'video.mp4.source.json').read_text())
    assert manifest['identity']['video_paths'] == ['av1']


def test_bilibili_falls_back_to_single_file_stream():
    selected = BILI.select_streams({"data": {
        "quality": 32,
        "durl": [{"url": "main", "backup_url": ["backup"]}],
    }})
    assert selected["video"] == ["main", "backup"]
    assert selected["audio"] == []


def test_requested_page_duration_rejects_valid_but_wrong_short_asset():
    import pytest
    with pytest.raises(BILI.SourceMediaMismatch, match='1347.00s'):
        BILI.validate_expected_duration(20, 1347)
    BILI.validate_expected_duration(1339.5, 1347)


def test_portrait_hd_is_not_discarded_by_landscape_height_limit():
    streams = [dict(width=w, height=h, codecid=7, baseUrl=f'{w}x{h}')
               for w, h in [(428,854),(720,1440),(1080,2160),(1440,2880)]]
    selected = BILI.select_streams({'data': {'dash': {'video': streams}}})
    assert selected['video'] == ['1080x2160']
    assert (selected['width'], selected['height']) == (1080,2160)


def test_low_resolution_is_rejected_before_downloading_long_source(monkeypatch,tmp_path):
    import json
    import sys
    import pytest
    monkeypatch.setattr(BILI,'opener',lambda:None)
    monkeypatch.setattr(BILI,'via_view',lambda *a:123)
    monkeypatch.setattr(BILI,'playurl',lambda *a:dict(width=428,height=854,video=['low']))
    def forbidden(*args,**kwargs):raise AssertionError('87-minute low-res source must not download')
    monkeypatch.setattr(BILI,'download',forbidden)
    report=tmp_path/'quality.json'
    monkeypatch.setattr(sys,'argv',['fetch','--url','https://www.bilibili.com/video/BV1PcNh6rErV',
        '--out',str(tmp_path/'video.mp4'),'--failure-report',str(report)])
    with pytest.raises(SystemExit,match='428x854'):BILI.main()
    row=json.loads(report.read_text())
    assert row['retryable'] is False and row['failure_stage']=='source-quality'


def test_bilibili_large_download_resumes_partial_file(tmp_path):
    body = b'x' * 30000

    class Response(io.BytesIO):
        def __init__(self, data, status, headers):
            super().__init__(data)
            self.status = status
            self.headers = headers
        def getcode(self):
            return self.status

    class Opener:
        def __init__(self):
            self.calls = []
        def open(self, request, timeout):
            requested = request.headers.get('Range') or request.headers.get('range')
            self.calls.append(requested)
            if requested is None:
                return Response(body[:15000], 200, {'Content-Length': str(len(body))})
            assert requested == 'bytes=15000-'
            return Response(body[15000:], 206, {
                'Content-Length': '15000', 'Content-Range': 'bytes 15000-29999/30000'})

    opener = Opener()
    output = tmp_path / 'large.m4s'
    BILI.download_one(opener, ['https://cdn.example/video'], 'https://example.com',
                      output, attempts=2)
    assert output.read_bytes() == body
    assert opener.calls == [None, 'bytes=15000-']


def test_fc_direct_download_is_resumable_and_retried(monkeypatch, tmp_path):
    dest = tmp_path / "source.mp4"
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"x" * 12000)

    monkeypatch.setattr(FC.subprocess, "run", fake_run)
    FC._curl_download("https://cdn.example/video.mp4", dest,
                      "https://example.com/", "test-agent")

    assert dest.stat().st_size == 12000
    assert "--continue-at" in seen["cmd"]
    assert seen["cmd"][seen["cmd"].index("--continue-at") + 1] == "-"
    assert seen["cmd"][seen["cmd"].index("--retry") + 1] == "5"
    assert seen["cmd"][seen["cmd"].index("--max-time") + 1] == "900"
    assert seen["kwargs"]["timeout"] == 960


def test_netease_prefers_highest_hls_and_keeps_mp4_fallback(monkeypatch,
                                                            tmp_path):
    dest = tmp_path / "netease.mp4"
    calls = []

    def fake_hls(url, output, referer, user_agent):
        calls.append(("hls", url))
        Path(output).write_bytes(b"x" * 12000)

    monkeypatch.setattr(FC, "_hls_download", fake_hls)
    monkeypatch.setattr(
        FC, "_curl_download",
        lambda *args: calls.append(("mp4", args[0])))
    monkeypatch.setattr(FC, "mp4_duration", lambda path: 120)

    duration = FC._download_inner({
        "source": "netease_video",
        "video_url": "https://cdn.163.com/SD/video-mobile.mp4",
        "extra": {"m3u8_url": "https://cdn.163.com/master.m3u8"},
    }, dest)

    assert duration == 120
    assert calls == [("hls", "https://cdn.163.com/master.m3u8")]


def test_workflow_and_downloaders_request_hd_without_relaxing_duration():
    workflow = (ROOT / ".github/workflows/linyuan-produce-cn.yml").read_text()
    ci_fetch = (ROOT / "linyuan/ci_fetch_bilibili.py").read_text()
    local_fetch = (ROOT / "linyuan/fetch_bilibili.py").read_text()
    fc_source = (ROOT / "linyuan/fc/index.py").read_text()

    assert "qn=80" in ci_fetch and "fnval=4048" in ci_fetch
    assert "qn=80" in local_fetch and "fnval=4048" in local_fetch
    assert "qn=32" not in ci_fetch + local_fetch + fc_source
    assert "BILIBILI_COOKIES: ${{ secrets.BILIBILI_COOKIES }}" in workflow
    generic_fetch = (ROOT / "linyuan/ci_fetch_generic.py").read_text()
    assert "'--fragment-retries', '10'" in generic_fetch
    assert 'ci_fetch_bilibili.py --validate-only "${{ steps.src.outputs.path }}"' in workflow
    assert "defn=shd" in fc_source
    assert FC.MIN_DUR == 120


def test_real_dash_merge_has_audio_video_and_decodable_tail(tmp_path):
    """用真实 ffmpeg 封装和解码走完合流校验，不只 mock 命令行。"""
    src = tmp_path / "source.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
        "testsrc2=size=1280x720:rate=30:duration=3", "-f", "lavfi", "-i",
        "sine=frequency=880:sample_rate=48000:duration=3", "-c:v", "libx264",
        "-c:a", "aac", "-shortest", str(src),
    ], check=True)

    report = BILI.validate_media(src)

    assert report["video_streams"] == 1
    assert report["audio_streams"] == 1
    assert 2.5 < report["duration"] < 3.5


def test_merge_validation_rejects_video_without_audio(tmp_path):
    src = tmp_path / "silent.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
        "color=size=640x360:duration=2", "-c:v", "libx264", str(src),
    ], check=True)

    try:
        BILI.validate_media(src)
    except RuntimeError as exc:
        assert "轨道不完整" in str(exc)
    else:
        raise AssertionError("缺音轨文件不应通过合流校验")


def test_merge_validation_rejects_audio_track_that_ends_early(tmp_path):
    """即使放宽元数据时长差，最后一个真实音频包也必须接近文件结尾。"""
    src = tmp_path / "early-audio.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
        "testsrc2=size=640x360:rate=30:duration=8", "-f", "lavfi", "-i",
        "sine=frequency=880:sample_rate=48000:duration=1", "-c:v", "libx264",
        "-c:a", "aac", str(src),
    ], check=True)

    try:
        BILI.validate_media(src, max_track_drift=100, max_tail_gap=3)
    except RuntimeError as exc:
        assert "音频" in str(exc) and ("提前" in str(exc) or "缺少" in str(exc))
    else:
        raise AssertionError("音轨提前结束不应通过真实 packet 尾部校验")
