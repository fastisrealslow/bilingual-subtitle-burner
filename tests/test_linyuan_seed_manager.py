"""跨渠道种子归一化和去重。"""

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "linyuan_seed_manager", ROOT / "linyuan/seed_manager.py")
SEEDS = importlib.util.module_from_spec(spec)
spec.loader.exec_module(SEEDS)


def test_normalize_all_supported_seed_formats():
    assert SEEDS.normalize_douyin("https://www.douyin.com/video/7526178531999583551") == \
        "https://www.douyin.com/video/7526178531999583551"
    assert SEEDS.normalize_haokan("https://haokan.baidu.com/v?vid=1508795756322186890") == \
        "1508795756322186890"
    assert SEEDS.normalize_netease("https://www.163.com/v/video/VFABC1234.html") == \
        "VFABC1234"
    assert SEEDS.normalize_netease("vfabc1234") == "VFABC1234"
    assert SEEDS.normalize_yicai("https://www.yicai.com/video/103329354.html") == \
        "103329354"


def test_publisher_census_requires_video_evidence_and_deduplicates_article_aliases():
    row = dict(url='https://news.qq.com/rain/a/20260605V028SX00', title='林园访谈',
               media_id='u1271ffvify', metadata_verified=True, duration_sec=108,
               evidence='tencent_getWebVideo_exact_article_vid')
    config = dict(type='tencent_live', seeds=[
        row, dict(row, url='https://news.qq.com/rain/a/20260606V028SX00'),
        dict(row, media_id='a1271ffvify', source_role='reference'),
        dict(row, media_id='b1271ffvify', metadata_verified=False),
        dict(row, media_id='c1271ffvify', duration_sec=0),
        dict(row, media_id='d1271ffvify', url='https://example.com'),
    ])
    assert SEEDS.publisher_counts([config]) == {'tencent': 1}


def test_netease_add_is_idempotent(monkeypatch, tmp_path):
    path = tmp_path / "netease_seeds.json"
    path.write_text(json.dumps({"vcodes": ["VA141983Q"]}), encoding="utf-8")
    monkeypatch.setattr(SEEDS, "NETEASE_SEEDS", path)

    result = SEEDS.add_seeds(
        "netease", ["va141983q", "https://www.163.com/v/video/VFABC1234.html", "bad!"])

    assert result["added"] == ["VFABC1234"]
    assert result["skipped"] == 1
    assert result["invalid"] == 1
    assert json.loads(path.read_text())["vcodes"] == ["VA141983Q", "VFABC1234"]


def test_archive_requires_independent_media_and_stays_catalogue_only():
    row = dict(source='sina_video', title='林园访谈', url='https://video.sina.com.cn/p/finance/clip.html',
               id='123456', media_id='123456', duration_sec=120, metadata_verified=True,
               evidence='publisher API and original page', author='新浪财经',
               source_role='catalog_only', direct_dispatch=False)
    config = dict(type='publisher_catalog', seeds=[
        row, dict(row, url='https://finance.sina.com.cn/article.html'),
        dict(row, media_id='223456', direct_dispatch=True),
        dict(row, media_id='323456', metadata_verified=False),
        dict(row, media_id='423456', url='https://example.com/article'),
        dict(row, media_id='523456', duration_sec=12),
    ])
    assert list(SEEDS.archive_seeds(config)) == [row]
    assert SEEDS.publisher_counts([config]) == {'sina': 1}
