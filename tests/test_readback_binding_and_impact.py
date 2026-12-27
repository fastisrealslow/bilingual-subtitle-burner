import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import source_readback as sr
from transcript_impact import assess, text_digest


def check_impact(term, reason, kind='unintelligible_term', waiver='前一句已经完整说明原意。'):
    text = '刚才说您自己是不会失败了，因为你从来不买贵的东西啊。' + term + '。'
    issue = dict(sentence_id=1, quote=term+'。', suspect_quote=term, reason=reason, kind=kind)
    audit = dict(passed=False, verdict='needs_audio', transcript_sha256=text_digest(text),
                 method='independent_cpu_text_plausibility', issues=[issue])
    def minor(*args):
        return json.dumps(dict(item_0=dict(impact='minor', evidence=0, reason=waiver)))
    result = assess(text, audit, minor)
    assert not audit['passed'] and audit['issues'] == [issue]
    if not result['passed']:
        assert result == audit
    return result['passed']


@pytest.mark.parametrize('term,reason', [
    ('我买贵的东西，这绝对你不会失败', '与第28句逻辑矛盾，疑为否定词识别错误，需复核原音。'),
    ('我买贵的东西', '疑似漏掉了一个“不”字。'),
    ('当时就要做这个', '可能遗漏了否定词。'),
    ('我买的', '买卖方向可能颠倒。'),
    ('我买贵的东西', '疑似将“卖”识别为“买”。'),
    ('他说应该卖出股票', '原文不清楚。'),
    ('片名的读法', '两处均为专名/剂型名异常'),
])
def test_material_objection_survives_generic_label_and_minor_vote(term, reason):
    assert not check_impact(term, reason)


def test_numeric_and_negative_label_and_waiver_conflicts():
    for term in ('我不会这么做', '只剩十五亿了'):
        assert not check_impact(term, '歧义', 'ambiguous_number_or_negation')
    assert not check_impact('他说的话', '含义不清', waiver='否定词可能缺失，仍可猜到原意。')


@pytest.mark.parametrize('term', ['这个这个意思', '我不不太记得了', '通讯工具不是了吗'])
def test_ordinary_stumbles_are_still_eligible(term):
    assert check_impact(term, '口语停顿，前后重述了同一个意思。')


Q = '买累积身负小的。'
ROWS = [dict(text=t) for t in ('再说一次，', Q, '听清了吗？！', Q)]
ISSUE = dict(quote=Q, suspect_quote='累积身负', reason='疑为术语误识', sentence_id=2)


def test_numbered_sentence_can_also_be_the_previous_sentence_suffix():
    end = sum(len(row['text']) for row in ROWS)
    assert sr._spans(ROWS, [ISSUE]) == [(end-len(Q), end)]
    assert list(sr.windows(ROWS, [ISSUE])) == [3]
    unnumbered = {k:v for k,v in ISSUE.items() if k != 'sentence_id'}
    assert not list(sr.windows(ROWS, [unnumbered]))
    assert not list(sr.windows([dict(text='哈哈哈')], [dict(quote='哈哈', reason='重复')]))


@pytest.mark.parametrize('bad', [True, -1, 0, 1, 3, None, '2'])
def test_bad_id_cannot_fall_back_to_text_search(bad):
    assert not list(sr.windows(ROWS, [dict(ISSUE, sentence_id=bad)]))


def test_binding_failure_keeps_other_windows_and_blocks_all_decisions(monkeypatch):
    missing = dict(quote='原文中没有这句话。', reason='另一个疑点')
    issues = [missing, ISSUE]
    def fake_windows(src, rows, indices, work, sha, release):
        assert indices == [(3,4,False)]
        return dict(obs=[dict(i=3)])
    monkeypatch.setattr(sr, '_observe_windows', fake_windows)
    result = sr.observe(None, ROWS, issues, None, 'a'*64, None)
    assert result == dict(obs=[dict(i=3)], unresolved_issue_indices=[0])
    obs = result['obs']
    assert not sr.corroborated(ROWS, issues, obs)
    monkeypatch.setattr(sr, 'correct', lambda *args: pytest.fail('unresolved correction'))
    assert sr.repairs(ROWS, issues, obs) == (ROWS, [])
    proof = dict(audio_issues=issues, issues=[x['quote'] for x in issues],
                 model_requires_audio_review=False)
    audit = dict(passed=True, verdict='clear', model_verdict='clear', issues=[])
    assert not sr.confirmed_restarts(ROWS, proof, audit, obs)
    with pytest.raises(ValueError, match='Unbound audio windows'):
        sr.observe(None, ROWS, [missing], None, 'a'*64, None)


@pytest.mark.parametrize('quote,why',[
    ('这家公司','专名被识别为另一公司，与前文不一致'),
    ('园林的时候','疑为过去某年份的误转写，具体所指不明。'),
    ('某某高速','公司名疑为同音误识别')])
def test_repeated_wrong_classification_can_only_request_audio(tmp_path,quote,why):
    import json
    import transcript_audit as ta
    import transcript_impact as impact
    import source_readback as sr
    text='我当时讲的是'+quote+'。'
    reply=dict(verdict='needs_audio',issues=[dict(sentence_id=0,suspect_quote=quote,
        kind='ambiguous_number_or_negation',reason=why)],explanation='须复核')
    calls=[]
    proof=ta.review(text,'林园','model',lambda *a:calls.append(a) or json.dumps(reply),tmp_path/'a.json')
    assert len(calls)==2 and not proof['passed'] and proof['verdict']=='needs_audio'
    item=proof['issues'][0]
    assert item['quote']==text and item['kind_binding']=='mislabelled_fact_negative_only'
    assert impact.assess(text,proof,lambda *a:pytest.fail('material issue waived')) is proof
    assert sr._critical(item)
