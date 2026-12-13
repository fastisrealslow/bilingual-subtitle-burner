"""The extra cue only orders accepted ties. It is not a rewrite or release gate."""
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
import title_rewrite as tr


@pytest.mark.parametrize('body', [
    '熊市里的港股，我只买打折资产',
    '核心资产太贵不敢买，只敢买可转债',
    '回款收不回，再便宜的企业我也不买',
    '六十岁不用杠杆，年轻时还能翻身',
    'A股供大于求，只选现金多负债少的公司',
    '我不买生物制药，因为好坏说不清楚',
])
def test_only_same_answer_supported_choices_get_credit(body):
    assert tr.decision_context('林园：'+body)
    assert tr.decision_context(body, [body])
    assert not tr.decision_context(body, ['很多企业都在谈投资。'])


@pytest.mark.parametrize('body', [
    '白酒股息率达到百分之四', '熊市里港股要不要买', '港股太贵我该不该卖？',
    '大跌后不要买股票', '我只投医药股', '太贵我就不买了', '老龄化趋势明确',
    '短期内会有许多公司涨幅超过茅台，包括人工智能和新能源',
])
def test_headlines_need_context_action_and_object(body):
    assert not tr.decision_context(body)


def test_same_review_only_with_no_hype_override_or_missing_source():
    evidence=['港股太贵我不买。一直持有基金。']
    items=[dict(title='林园：基金一直持有',evidence=evidence),
           dict(title='林园：港股太贵我不买',evidence=evidence)]
    def choose(*scores):
        accepted=[dict(index=i,appeal=value) for i,value in enumerate(scores) if value]
        return tr.select_reviewed_candidate(accepted,items)['index']
    assert choose(4,4)==1 and choose(5,4)==0 and choose(3,None)==0
    assert not tr.decision_context(items[1]['title'], ['港股太贵我不','买的是别的'])
    items[1]['evidence']=['太贵了','港股我已经买入']
    assert choose(4,4)==0
    items[1].update(title='林园：大灾后只投龙头，必创新高',evidence=['大灾后只投龙头，必创新高'])
    assert choose(4,5)==0


def test_normal_prompt_offers_one_conditional_angle_without_example_facts(monkeypatch):
    from produce_cn import _title_style_prompt
    monkeypatch.delenv('LINYUAN_EDITORIAL_PROFILE', raising=False)
    prompt='最后在c_candidates写标题。每条标题必须明确说出讨论对象。原话保持不变。'
    text=_title_style_prompt(prompt,{'properties':{'c_candidates':{}}},'林园')
    assert '同一回答明确给出了处境' in text and '没有取舍时保留原判断' in text
    assert '垄断' not in text and text.endswith('原话保持不变。')
