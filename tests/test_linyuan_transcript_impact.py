from pathlib import Path
import json,sys,pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from transcript_impact import assess, text_digest, sentences


def evidence(text,quote,reason='这里的说法有些不通顺。'):
    return dict(passed=False,verdict='needs_audio',transcript_sha256=text_digest(text),
                method='independent_cpu_text_plausibility',issues=[
        dict(sentence_id=0,quote=sentences(text)[0],suspect_quote=quote,reason=reason,kind='unintelligible_term')])


def answer(level='minor',index=1):
    return lambda *_:json.dumps(dict(item_0=dict(impact=level,evidence=index,reason='后句已完整重述前一句。')))


def test_context_preserves_original_negative_and_requires_bound_evidence():
    s='这件事，呃，我正想。后来我去上海看过。'
    audit=evidence(s,'我正想')
    result=assess(s,audit,answer())
    assert result['passed'] and result['minor_issues'][0]['suspect_quote']=='我正想'
    assert audit['issues'] and not audit['passed']
    for call in (answer('material'),answer(index=2),lambda *_:'{}'):
        assert assess(s,audit,call)==audit
    for change in (dict(occurrences={'x':'uncertain'}),dict(invalid_issue_evidence=[1]),dict(transcript_sha256='new')):
        assert not assess(s,dict(audit,**change),answer())['passed']


@pytest.mark.parametrize('q',['六十岁','十五亿','一百万股','不买入','减持','百分之七十','一零八年'])
def test_material_values_and_directions_do_not_get_a_style_waiver(q):
    s='原来的说法是'+q+'。后面还有一句解释。'
    assert not assess(s,evidence(s,q),answer())['passed']


def test_false_start_needs_consistent_abbreviated_and_expanded_year():
    for year,expected in [('二零一八',True),('二零一九',False)]:
        s='一八年以前，一零年。'+year+'年底以前有过交易。'
        assert not assess(s,evidence(s,'一零年'),answer())['passed']
        s='一八年以前，一一八年。'+year+'年底以前有过交易。'
        assert assess(s,evidence(s,'一一八年'),answer())['passed']==expected


def test_only_parallel_industry_age_comparisons_are_contextually_harmless():
    s='金融行业是十五岁，科技板块像十八岁。'
    audit=evidence(s,'十五岁','两者年龄的比喻逻辑可疑。')
    assert assess(s,audit,answer('material'))['passed']
    for text in ('他今年十五岁，明年十六岁。','行业只有十五岁。','投保年龄是十五岁，保险应该在十八岁。'):
        assert not assess(text,evidence(text,'十五岁','疑似比喻'),answer())['passed']


def test_extra_sound_at_handoff_needs_the_same_question_and_answer():
    def trial(text,why='疑似将“料”识别为“了”，开头一个字不通顺。'):
        audit=evidence(text,'了谁',why)
        audit['issues'][0].update(sentence_id=1,quote=sentences(text)[1])
        before=json.dumps(audit,ensure_ascii=False)
        result=assess(text,audit,answer('material'))
        assert json.dumps(audit,ensure_ascii=False)==before
        return result
    s='您怎么看原材料过剩？了谁说过剩？我一直认为产能没有过剩。'
    got=trial(s)
    assert got['passed'] and got['minor_issues'][0]['context_sentence']==2
    assert got['minor_issues'][0]['previous_question']==sentences(s)[0]
    assert got['transcript_sha256']==text_digest(s)
    for text in (s.replace('没有过剩','足够'),s.replace('原材料','原油'),
                 s.replace('过剩','不够'),s.replace('过剩','买入'),s.replace('过剩','十倍'),
                 s.replace('过剩？我','过剩？另一个问题？我')):
        assert not trial(text)['passed']
    assert not trial(s,'疑似将“料”识别为“了”，可能涉及公司名错认。')['passed']
    assert not trial(s,'可能有误。')['passed']


def test_metaphor_in_same_line_does_not_waive_unrelated_age():
    s='他已经六十岁，医药是十五岁，保险是二十岁。'
    assert not assess(s,evidence(s,'六十岁','年龄比喻不一致'),answer())['passed']
