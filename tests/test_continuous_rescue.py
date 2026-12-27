"""Only structural proposals. No external transcript or inference dependency."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import continuous_rescue as rescue


A = ['我认为企业的利润很重要。', '因为订单稳定，企业的利润就有保障。', '所以我们会观察长期的经营情况。']
B = ['我认为投资要关注行业变化。', '市场需求会影响这家企业的收入。', '产品有竞争力才有长远的发展。']
BAD = '无法核对的句子。'


@pytest.fixture(autouse=True)
def daily(monkeypatch):
    monkeypatch.setattr(rescue.editorial, 'CONTENT_POLICY', 'reference_v1')
    monkeypatch.setattr(rescue.editorial, 'MIN_SECONDS', 20.0)


def sample(lines):
    cues = [dict(text=s, start=i*8, end=i*8+7) for i, s in enumerate(lines)]
    return cues, dict(start=0, end=len(cues)-1, score=10, reason='旧选段', reviewed_title='旧标题',
                      selection_method='manual', story_selection={'approved': True},
                      editorial_review={'passed': True}, title_quality_verified=True)


def ranges(proposals):
    return [(p['start'], p['end']) for p in proposals]


def test_support_first_clean_identity_and_no_input_changes():
    cues, pick = sample(B + [BAD] + A)
    before = deepcopy((cues, pick))
    proposed = rescue.propose(cues, pick, ['无法核对'])
    assert ranges(proposed) == [(4, 6), (0, 2)]
    assert rescue.propose(cues, pick, [BAD], limit=1) == proposed[:1]
    for p in proposed:
        assert set(p) == {'start', 'end', 'score', 'reason', 'selection_method'}
        assert p['score'] == 7 and p['selection_method'] == 'continuous_rescue_v1'
        assert not rescue.selection.boundary_error(cues, p)
        assert rescue.editorial.range_seconds(cues, p) >= 20
    assert before == (cues, pick)


def test_every_occurrence_including_cross_cue_and_cross_sentence():
    cues, pick = sample(A + ['原句中无法，', '核对的句子。'] + B + [BAD] + A)
    assert set(ranges(rescue.propose(cues, pick, ['无 法 核 对']))) == {(0, 2), (5, 7), (9, 11)}
    cues, pick = sample(A + ['这句也有问题。', '下句仍有问题。'] + B)
    assert set(ranges(rescue.propose(cues, pick, ['问题下句']))) == {(0, 2), (5, 7)}


def test_partial_sentence_at_pick_edges_and_full_track_offsets():
    cues, pick = sample(['前半部分，', '我认为公司应该改进管理。'] + A + [BAD] + B + ['未完成的', '尾声。'])
    pick.update(start=1, end=9)
    assert set(ranges(rescue.propose(cues, pick, [BAD]))) == {(2, 4), (6, 8)}


def test_no_splice_or_borrowing_seconds():
    cues, pick = sample(A + [BAD] + B)
    pick.update(start=1, end=5)
    assert rescue.propose(cues, pick, [BAD]) == []
    pick.update(start=0, end=6)
    cues[1]['start'] += 30
    for c in cues[1:]:
        c['end'] += 30
    for c in cues[2:]:
        c['start'] += 30
    assert ranges(rescue.propose(cues, pick, [BAD])) == [(4, 6)]


def test_unanswered_tail_not_retained():
    cues, pick = sample(A + ['请问您怎么看待这个问题？', BAD])
    assert ranges(rescue.propose(cues, pick, [BAD])) == [(0, 2)]


def test_full_track_boundary_veto(monkeypatch):
    cues, pick = sample(A + [BAD] + B)
    check = rescue.selection.boundary_error

    def veto(track, proposal):
        if track is cues:
            return '不能省略前文'
        return check(track, proposal)

    monkeypatch.setattr(rescue.selection, 'boundary_error', veto)
    assert rescue.propose(cues, pick, [BAD]) == []


@pytest.mark.parametrize('issues', [[], None, '无法核对', [''], ['？'], [BAD, '原文没有的话'], [dict(quote=BAD)]])
def test_no_unlocated_or_unstructured_objection(issues):
    cues, pick = sample(A + [BAD] + B)
    assert rescue.propose(cues, pick, issues) == []


@pytest.mark.parametrize('limit', [0, -1, True, None])
def test_invalid_limit(limit):
    cues, pick = sample(A + [BAD] + B)
    assert rescue.propose(cues, pick, [BAD], limit=limit) == []


def test_no_invalid_pick_or_issue_outside_original():
    cues, pick = sample(A + [BAD] + B)
    assert rescue.propose(cues, dict(pick, start=-1), [BAD]) == []
    assert rescue.propose(cues, dict(pick, end=len(cues)), [BAD]) == []
    assert rescue.propose(cues, dict(pick, end=2), [BAD]) == []


SPEECH = ['大家都看到了，市场扩大了。', '因为用户需要时间来学习。', '所以最终才能形成稳定的需求。']


def test_secondary_reader_only_when_no_primary_candidate():
    cues, pick = sample(SPEECH + [BAD])
    assert not rescue.selection.select(cues[:3], limit=None, whole_source=True, prefer_complete=True)
    assert ranges(rescue.propose(cues, pick, [BAD])) == [(0, 2)]
    cues, pick = sample(SPEECH + [BAD] + A)
    assert ranges(rescue.propose(cues, pick, [BAD])) == [(4, 6)]


def test_secondary_reader_retains_full_reported_exchange_and_no_extra_context():
    quoted = [SPEECH[0], '有人问：市场是怎么扩大的？', *SPEECH[1:]]
    cues, pick = sample(quoted + [BAD])
    assert ranges(rescue.propose(cues, pick, [BAD])) == [(0, 3)]
    assert not rescue.propose(cues, dict(pick, start=2), [BAD])


@pytest.mark.parametrize('tail', ['但必须先核对数据。', '其实并不是这样。', '除非价格进一步下降。',
                                  '风险也需要说明。', '百分之三十。', '十万元。', '所以还要看具体条件。'])
def test_secondary_reader_keeps_qualifications_and_quantities(monkeypatch, tail):
    monkeypatch.setattr(rescue.selection, 'select', lambda *a, **kw: [])
    cues, pick = sample(SPEECH + [tail])
    assert not rescue.propose(cues, pick, [tail])


@pytest.mark.parametrize('before', ['如果销售渠道保持稳定。', '请问市场为什么扩大？', '销售额大约为五十。'])
def test_secondary_reader_does_not_take_answer_without_premise(monkeypatch, before):
    monkeypatch.setattr(rescue.selection, 'select', lambda *a, **kw: [])
    cues, pick = sample([before] + SPEECH)
    assert not rescue.propose(cues, pick, [before])


def test_secondary_reader_requires_evidence_not_just_a_conclusion(monkeypatch):
    monkeypatch.setattr(rescue.selection, 'select', lambda *a, **kw: [])
    cues, pick = sample([SPEECH[0], '这件事情十分值得关注。', SPEECH[-1], BAD])
    assert not rescue.propose(cues, pick, [BAD])
    cues, pick = sample([SPEECH[0], '请问市场为什么扩大？', *SPEECH[1:], BAD])
    assert not rescue.propose(cues, pick, [BAD])
    cues, pick = sample(SPEECH + [BAD])
    cues[2]['end'] = 19.99
    assert not rescue.propose(cues, pick, [BAD])


@pytest.mark.parametrize('scores,expected',[
    ([.1,.2,.72,.85],2),([.1,.2,.85,.1],None),([.9,.9,.9,.9],None),
    ([.3,.5,.69,.7,.7],3),([.8,.1,.9,.91],None)])
def test_sustained_corner_change(scores,expected):
    assert rescue._onset(scores)==expected


def test_corner_retry_excludes_whole_sentence_without_approval():
    cues,pick=sample(B+[BAD]+A)
    assert not rescue.corner_sentence(cues,0,6,1)
    assert not rescue.corner_sentence(cues,0,6,23.5)
    q=rescue.corner_sentence(cues,0,6,25)
    assert q==BAD
    assert ranges(rescue.propose(cues,pick,[q]))==[(4,6),(0,2)]


def test_corner_requires_whole_matching_track():
    tracking=dict(passed=True,frames=10,encoded_frames=10,decoded_frames=10,matched_frames=9)
    assert rescue.corner_onset(None,tracking,None) is None
