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

@pytest.mark.parametrize('field', ['title', 'cover_title'])
@pytest.mark.parametrize('copy,source,retry', [
    ('投资是艺术不是技术', '您是认为投资是艺术，不是技术，是吧？啊，过后我看我的路都是艺术。', True),
    ('判断靠经验而非运气', '您觉得判断靠经验而非运气对吗？我就看自己熟悉的公司。', True),
    ('判断靠经验而非运气', '您觉得判断靠经验而非运气对吗？对，靠的是经验而非运气。', False),
    ('投资不是技术', '我说的是投资不是技术，而是艺术。', False),
    ('投资是艺术', '您是认为投资是艺术，不是技术，是吧？我看我的路都是艺术。', False),
    ('到水平就该投消费升级', '我们当时投的是消费升级。', True),
    ('现在就该买这家公司', '现在就该买这家公司。', False),
    ('我当年就该买', '我当年就该买。', False),
    ('我投消费升级', '我们当时投的是消费升级。', False),
])
def test_question_and_command(field, copy, source, retry):
    from title_rewrite import draft_attribution_issue
    assert bool(draft_attribution_issue({field:copy}, source)) == retry

@pytest.mark.parametrize('field', ['title','cover_title'])
@pytest.mark.parametrize('copy,source,retry', [
    ('买这只股票亏了，没想着这事', '那时候好像就这个钱亏了，怎么好像没也没想着这事儿。', True),
    ('亏了也没想着这事儿', '当时没想过会亏钱。', True),
    ('赔钱了还没考虑', '当初没考虑过赔钱的可能。', True),
    ('没想过亏钱', '那时候好像就这个钱亏了，怎么好像没也没想着这事儿。', False),
    ('如果亏了呢', '当时没想过会亏钱。', False),
    ('我从没想过亏了怎么办', '当时没想过会亏钱。', False),
    ('我亏了', '没想过会亏钱。后来我真的亏了。', False),
    ('那次买入后亏了', '那次买入后亏了，没想过能回本。', False),
    ('那次亏了', '那次亏了。', False),
    ('有没有亏了钱', '我没考虑过亏损的事。', False)
])
def test_loss_risk_is_not_a_realized_outcome(field, copy, source, retry):
    from title_rewrite import draft_loss_issue
    assert bool(draft_loss_issue({field:copy}, source)) == retry

@pytest.mark.parametrize('field', ['title','cover_title'])
@pytest.mark.parametrize('copy,source,retry', [
    ('重点攻击老年人，人数很多', '重点攻击的就是老年人老年人这个赛道。', True),
    ('我们主要进攻年轻人群', '目前主要进攻年轻人消费市场。', True),
    ('重点攻击老年人消费赛道', '重点攻击的就是老年人这个赛道。', False),
    ('我们关注老年人的消费', '我们主要进攻老年人消费赛道。', False),
    ('我们重点进攻这个市场', '我们主要进攻年轻人消费市场。', False),
    ('不要攻击他人', '不要攻击他人。', False),
    ('不要攻击他人', '不要攻击他人。聊聊消费市场。', False),
    ('这项产品服务老年人', '重点攻击的就是老年人这个赛道。', False)
])
def test_retain_sector(field, copy, source, retry):
    from title_rewrite import draft_sector_issue
    assert bool(draft_sector_issue({field:copy},source)) == retry
