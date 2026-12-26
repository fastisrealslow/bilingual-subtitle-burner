"""阿里 FC 投稿器的成本与幂等架构测试；全部离线，不会真实投稿。"""

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "fc_uploader_architecture", ROOT / "linyuan/fc/index.py")
FC = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FC)


def _utc_timestamp(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp()


def test_regular_publish_windows_are_beijing_hours():
    # Exercise every hour, including the previous UTC day boundary.
    actual = {((hour + 8) % 24) for hour in range(24)
              if FC.is_regular_publish_hour(_utc_timestamp(f"2026-09-05T{hour:02}:15:00"))}
    assert actual == {10, 14, 16, 21}


def test_recent_upload_lease_blocks_competing_invocation():
    now = _utc_timestamp("2026-09-05T01:15:00")
    candidate = {"uploading": True, "uploading_ts": now - 30}
    assert FC.has_active_upload_lease(candidate, now)
    candidate["uploading_ts"] = now - FC.UPLOAD_LEASE_SECONDS - 1
    assert not FC.has_active_upload_lease(candidate, now)


def test_delivery_release_url_is_direct_and_predictable():
    asset = FC.delivery_release_asset("ly-test.final_2.mp4")
    assert asset["browser_download_url"].endswith(
        "/releases/download/deliver/ly-test.final_2.mp4")


def test_download_release_part_fetches_only_selected_video(monkeypatch, tmp_path):
    slug = "ly-test"
    downloaded = []

    def fake_download(asset, dest, max_time=1620):
        dest = Path(dest)
        downloaded.append(dest.name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.name == "meta.json":
            dest.write_text(json.dumps([
                {"final": "final_1.mp4", "cover": "cover_1.jpg"},
                {"final": "final_2.mp4", "cover": "cover_2.jpg",
                 "subtitle_files": ["subtitles_2-1.ass"]},
            ]), encoding="utf-8")
        else:
            dest.write_bytes(b"media")
        return True

    monkeypatch.setattr(FC, "download_release_asset", fake_download)
    assert FC.download_release_part(slug, 1, tmp_path)
    assert downloaded == ["meta.json", "cover_2.jpg", "subtitles_2-1.ass", "final_2.mp4"]
    assert not (tmp_path / "final_1.mp4").exists()


def test_missing_subtitle_stops_release_transfer_before_large_video(monkeypatch, tmp_path):
    downloaded = []
    def fake_download(asset, dest, max_time=1620):
        downloaded.append(Path(dest).name)
        if Path(dest).name == 'meta.json':
            Path(dest).write_text(json.dumps({'final':'final_3.mp4',
                'subtitle_files':['subtitles_3-1.ass']}))
            return True
        return False
    monkeypatch.setattr(FC, 'download_release_asset', fake_download)
    assert FC.download_release_part('ly-sparse', 0, tmp_path) is False
    assert downloaded == ['meta.json', 'subtitles_3-1.ass']


def test_workflows_publish_one_part_and_release_covers(tmp_path):
    batch = (ROOT / ".github/workflows/linyuan-publish-batch.yml").read_text()
    produce = (ROOT / ".github/workflows/linyuan-produce-cn.yml").read_text()
    assert '"batch_remaining": 1' in batch
    assert "take = min(3, remaining)" not in batch
    assert "为旧批次补齐逐条封面" in batch
    assert "config.read_timeout = 120000" in batch
    assert "io.BytesIO(payload)" in batch
    assert "m.InvokeRequest" not in batch
    assert "for attempt in range(1, 6)" in batch
    assert "time.sleep(wait_seconds)" in batch
    assert 'm.InvokeFunctionHeaders(common_headers={' in batch
    assert '"x-fc-invocation-type": "Async"' in batch
    assert "client.invoke_function_with_options(" in batch
    assert "expected = 200 if sync_target else 202" in batch
    assert "if status != expected:" in batch
    assert "def published_parts()" in batch
    assert "current >= target" in batch
    assert "time.time() + 45 * 60" in batch
    assert 'from batch_delivery import archive_accepted' in produce
    assert 'files: linyuan/deliver/${{ env.RUN_SLUG }}/_accepted/${{ env.RUN_SLUG }}.*' in produce
    batch_spec = importlib.util.spec_from_file_location("batch_delivery", ROOT / "linyuan/batch_delivery.py")
    delivery = importlib.util.module_from_spec(batch_spec)
    batch_spec.loader.exec_module(delivery)
    assets = dict(final='final.mp4', cover='cover_16x9.jpg',
                  preview_30s='preview.mp4', contact_sheet_6='contact.jpg')
    row = dict(assets, subtitle_files=['subtitles.ass'])
    (tmp_path / 'meta.json').write_text(json.dumps(row))
    for name in [*assets.values(), 'subtitles.ass']:
        (tmp_path / name).write_bytes(name.encode())
    delivery.archive_accepted(tmp_path, 'ly-demo')
    for name in [assets['cover'], 'subtitles.ass']:
        assert (tmp_path / '_accepted' / ('ly-demo.' + name)).read_bytes() == name.encode()


def test_named_batch_skips_global_artifact_inventory_scan():
    source = (ROOT / "linyuan/fc/index.py").read_text()
    assert "if batch_slug:" in source
    assert "arts[batch_slug] = None" in source
    assert "else:\n        runs = gh(\"GET\"" in source
