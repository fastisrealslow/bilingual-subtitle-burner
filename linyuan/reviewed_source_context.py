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
    '70e7f2948a657d33e6e391610f0be02ae2fd33b5c92332ecfbd011c67f18a200': ('2020', 'https://m.weibo.cn/detail/5216165372627243'),
    'c43be0d394cec8eddb95ca276605def2c2bca3571f8c39d693a5767a5260cfed': ('2026', 'https://m.weibo.cn/detail/5261213442512287'),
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
