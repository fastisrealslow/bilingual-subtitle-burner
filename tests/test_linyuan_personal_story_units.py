"""Story title evidence must survive display wrapping, without changing speakers."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import produce_cn as producer
import title_rewrite as editor


def test_market_is_a_literal_guest_subject_only():
    lines = ['您怎么看港股？', '但是不代表我没有持有，我持有美股的量', '还挺大。',
             '我持有可以，我不再买入。']
    units = producer.story_title_units(lines, '林园')
    assert ''.join(units) == ''.join(lines)
    assert units[0] == lines[0] and units[1] == lines[1] + lines[2]
    catalog = editor.subject_catalog(units, allowed_ids=[1, 2])
    assert catalog.get('美股') == [1] and '港股' not in catalog
    assert '美股' not in editor.subject_catalog(units, allowed_ids=[2])


def test_monthly_amount_stays_in_the_answer():
    lines = ['您怎么看？', '但是我今天六十岁，我大概在这上面的消', '费是两千五百',
             '元，一个月。一个月。', '这个零到两千五，这才是飞跃。']
    units = producer.story_title_units(lines, '林园')
    assert ''.join(units) == ''.join(lines)
    assert units[1] == '但是我今天六十岁，我大概在这上面的消费是两千五百元，一个月。'
    assert editor.evidence_usable(units[1])
    assert 1 in editor.subject_catalog(units, allowed_ids=[1])['消费']
