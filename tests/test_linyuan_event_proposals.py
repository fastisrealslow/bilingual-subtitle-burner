import sys
import pytest
from pathlib import Path
from copy import deepcopy

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as pc
import publishing_experiment as experiment
from story_event_proposals import additional


@pytest.fixture(autouse=True)
def daily_policy(monkeypatch):
    # conftest defaults to the legacy two-minute archive contract.
    import editorial_policy
    monkeypatch.setattr(editorial_policy,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(editorial_policy,'MIN_SECONDS',editorial_policy.DURATION_POLICIES['reference_v1'])


def rows():
    return [dict(start=i*6,end=i*6+5.8,text=s) for i,s in enumerate([
        '大家好。','我为了研究消费，去了几家商店。','我去年买了三','辆车。',
        '我去开了几天。','后来我发现差距很大。','下面我们谈谈市场。'])]


def test_proposals_keep_contiguous_words_and_source_boundaries():
    cues=rows()
    before=deepcopy(cues)
    p,=additional(cues,[])
    assert (p['start'],p['end'])==(1,5)
    assert not p.get('story_selection') and cues==before
    assert not additional(cues,[p])
    assert not additional(cues,rows_as_existing())


def rows_as_existing():
    return [dict(start=1,end=6)]


def test_no_incomplete_claim_or_host_hypothesis():
    assert not additional(rows()[:4],[])
    r=rows()
    r[1]['text']='如果我去年去了几家商店。'
    r[2]['text']='您去年买了三'
    r[3]['text']='辆车吗？'
    assert not additional(r,[])


def test_history_and_classifier_can_each_veto_a_recovered_event(monkeypatch,tmp_path):
    cues=rows()
    picks=additional(cues,[])
    assert picks
    monkeypatch.setattr(pc,'published_transcript_error',lambda *args:'duplicate')
    allowed,excluded=pc.story_selection_inputs(cues,picks,
        dict(duration_sec=1800,source_sha256='a'*64),'https://m.weibo.cn/detail/123456',{'published':{}})
    assert not allowed and excluded[0]['reason']=='duplicate'
    def skip(*args):
        return {'candidate_0':dict(kind='skip',subject_sentence=0,event_sentence=0,detail_sentence=1)}
    result=experiment.choose_stories(cues,picks,skip,tmp_path/'story.json')
    assert not result['selected'] and result['rejected']

