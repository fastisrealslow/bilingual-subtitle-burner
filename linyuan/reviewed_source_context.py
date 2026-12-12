"""Source context transcribed from inspected original frames, bound to bytes."""
from copy import deepcopy

CONTEXTS = {
    '64fa677c6235f9121dc444b0d432990e1b49e3fb69cc0d590f851a93c88dea6b': {
        'occasion': '原片画面标注：2024年1月13日，林园深圳演讲',
        'basis': 'original_on_screen_label',
        'evidence_run_id': '35921449354',
        'evidence_frame': 'original-181.50.jpg',
        'evidence_frame_sha256': '70f50c4e70c13dddaaa249942fa9055dde09624f97c6eb1bc0c6f11bfbe7ce8d',
        'scope': '日期来自原片画面标注；未独立核验拍摄日期，不表示当前市场判断。',
    },
}


def context_for(source_sha256):
    return deepcopy(CONTEXTS.get(source_sha256, {}))


# Verified against the original post titles, not recording dates. A repost
# timestamp is never a basis for attributing a market quote to that year.
POST_LABELS = {
    '6c8f7fbcebd167fc440096eafd08e7d3705e45b5927ee1c73107d0a89f05e2cf': ('2025', 'https://www.bilibili.com/video/BV1S9pE6tEuv'),
    '0c8ffd00881f7343b88ac3ee8723e67a79087ff38c50bdca5330bf93cb185c2b': ('2025', 'https://www.bilibili.com/video/BV1S9pE6tEuv'),
    '4ba52d05c2f5aaa7aca084d3e0ea111dd3a55748972dbe8193a0f59f0282fd67': ('2024', 'https://www.bilibili.com/video/BV17w411b7nM'),
    '1ac91815217231367391258d787fb949968bfd120b138930e6b2b0d19931a350':
        ('2021', 'https://m.weibo.cn/detail/5209315329967960'),
    'aaffa443769d492d4cdf5fca529629aec125d0aa4ae5f122e423a6b333a8ccca':
        ('2019', 'https://m.weibo.cn/detail/5095658342849623'),
    '633a42054c29edba900a92d1b3ccca020db584cf6bf50cd45b9e6f0a27110e37':
        ('2007', 'https://m.weibo.cn/detail/4521434925823070'),
}


def historical_tag(source_sha256, speaker):
    record = POST_LABELS.get(source_sha256)
    if speaker == '林园' and record:
        return f'{speaker}｜原帖标注{record[0]}年'
    return None
