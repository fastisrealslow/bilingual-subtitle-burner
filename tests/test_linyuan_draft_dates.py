import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
from title_rewrite import draft_time_issue

CUTOFF = '最后一次买入是二零一八年底以前买的。'
FORECAST = '老人目前有三千多万，二十五年以后这个数量达能达到现在的十倍三亿多。'


@pytest.mark.parametrize('field', ['title', 'cover_title'])
@pytest.mark.parametrize('copy,source,reason', [
    ('最后买入是 2018 年，之后持有', CUTOFF, '以前'),
    ('最后一次买入是在二零一八年底', CUTOFF, '以前'),
    ('最后一次卖出是2018年', '最后一次卖出一八年以前一一八年二零一八年底以前卖的', '以前'),
    ('最后买入是2018年底', '最后一次买是什么？我应该一八年以前，一一八年。二零一八年底以前买的。', '以前'),
    ('预测2025年后人口达3亿多', '人口在二十五年以后，这个数量达能达到现在的十倍，三亿多。', '年限'),
    ('预测2025年后人口达3亿多', FORECAST, '年限'),
    ('未来十年养老赛道爆发，老人数量将达现在十倍', FORECAST, '年限'),
    ('未来5年人口达3亿', '再过12年后人口达到三亿', '年限'),
    ('毛利率将从百分之一涨到百分之四', '十年前毛利率只有百分之一，现在毛利率是百分之四。', '过去'),
])
def test_retry(field, copy, source, reason):
    assert reason in draft_time_issue({field: copy}, source)


@pytest.mark.parametrize('copy,source', [
    ('最后买入是2018年', '最后一次买入就是2018年。' + CUTOFF),
    ('最后买入是2018年', '2017年第一次买入。' + CUTOFF),
    ('最后买入是2018年', '最后一次买入是一八年底以前买的'),
    ('最后买入是2018年', '去年五月买过。' + CUTOFF),
    ('未来十年人口达3亿', '明年再讨论。' + FORECAST),
    ('最后买入是2018年', '最后一次买入后，二零一八年底以前卖的'),
    ('最后卖出是2018年', CUTOFF),
    ('最后买入是2018年', '最后一次买入是在2018年以前买的'),
    ('最后买入是2018年', '最后一次买入是2018年底买的'),
    ('最后买入是2018年以前', CUTOFF),
    ('最后买入是2018年吗？', CUTOFF),
    ('2018年底后未再买入', CUTOFF),
    ('2018年买入，最后一次买是2019年', CUTOFF),
    ('未来25年，老人达3亿', FORECAST),
    ('25 年后老人数量达十倍', FORECAST),
    ('2025年后人口达3亿', '2025年后人口达3亿。' + FORECAST),
    ('未来十年人口达3亿', '十年后人口增加。' + FORECAST),
    ('未来十年人口达3亿', '25年后人口达3亿'),
    ('未来十年人口达3亿', '十二三年后人口达3亿'),
    ('未来十年收入达3亿', FORECAST),
    ('未来十年人口达3亿', '二十五年后人口达五亿，收入三亿'),
    ('未来十年人口达3亿', '二十五年后人口达三倍'),
    ('未来十年人口达5亿，收入达三亿', FORECAST),
    ('未来十年收入增长，二十五年后人口达3亿', FORECAST),
    ('过去十年人口达3亿', FORECAST),
])
def test_abstain(copy, source):
    assert not draft_time_issue({'title': copy}, source)
