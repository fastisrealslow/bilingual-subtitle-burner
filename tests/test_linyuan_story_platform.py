from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
from produce_cn import story_source_platform


def test_recovery_uses_original_page_not_default_label():
    original='https://m.weibo.cn/detail/123456789'
    assert story_source_platform('bilibili', original, 'ly-story-test')=='weibo'
    for url in ('https://www.bilibili.com/video/BV123','https://m.weibo.cn.invalid/', ''):
        assert story_source_platform('bilibili', url, 'ly-story-test')=='bilibili'
    assert story_source_platform('bilibili', original, 'ly-1226-test')=='bilibili'
