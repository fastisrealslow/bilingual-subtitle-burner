"""Replay the automatic edit on arbitrary subjects and real PCM, without a model."""
import copy
import sys
import wave
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as producer
import source_selection as selection


@pytest.fixture(autouse=True)
def daily_policy(monkeypatch):
    monkeypatch.setattr(selection.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(selection.editorial,'MIN_SECONDS',20.0)


def interview(prefix='嗯，', question='您如何看待公园的设计？'):
    return [dict(start=0.,end=.6,text=prefix),
            dict(start=1.,end=4.,text=question),
            dict(start=4.,end=27.,text='我认为先要考虑周围的居民需要什么，再决定用哪些方案。')]


def run(cues, quiet=lambda at:True, **kw):
    pick=dict(start=0,end=len(cues)-1,selection_method='source_question_answer_v2')
    pick.update(kw)
    diag={}
    before=copy.deepcopy((cues,pick))
    after,picks=selection.prepare_question_openings(cues,[pick],diag,quiet)
    assert (cues,pick)==before
    return after,picks[0],diag


@pytest.mark.parametrize('subject',['农业技术','历史博物馆','体育训练','建筑','音乐教育','气象观测'])
def test_independent_topic_keeps_entire_question_and_answer(subject):
    cues=interview(question=f'您如何看待{subject}的发展？')
    picks=selection.select(cues,limit=None,whole_source=True)
    assert len(picks)==1
    out,items=selection.prepare_question_openings(cues,picks,{},lambda t:True)
    assert items[0]==dict(picks[0],start=1)
    assert out[1]==dict(cues[1],start=.84)
    assert out[2]==cues[2]


def aligned():
    _,question,answer=interview()
    chars=[('呃',0,.5),('，',.5,.5)]
    chars.extend((ch,1+i*.2,1+(i+1)*.2) for i,ch in enumerate(question['text']))
    return [dict(start=0.,end=4.,text='呃，'+question['text'],caption_chars=chars),answer]


def test_word_alignment_is_sliced_without_retiming_any_speech():
    cues=aligned()
    out,pick,diag=run(cues)
    assert out[0]['text']==cues[0]['text'][2:]
    assert out[0]['caption_chars']==cues[0]['caption_chars'][2:]
    assert out[0]['start']==.84 and out[1]==cues[1]
    assert diag['opening_changes'][0]['removed']=='呃，'
    entry=producer.cue_caption_entry(out[0],out[0]['start'])
    assert entry['caption_chars'][0][1]==pytest.approx(.16)
    assert pick['start']==0 and pick['end']==1


@pytest.mark.parametrize('prefix',['不，','如果，','对，','嗯，不是，','前几年，','2022年，','百分之五，',
                                   '您说过，','林总，','下一位，','关于养老，','嗯','他问，','好公司，'])
def test_never_remove_premise_name_qualification_or_partial_word(prefix):
    cues=interview(prefix=prefix)
    assert run(cues)[0]==cues


@pytest.mark.parametrize('question',['所以您怎么看？','这个问题您怎么回答？','您还没说。','为什么？','这是真的吗？'])
def test_dont_open_on_broken_question(question):
    cues=interview(question=question)
    assert run(cues)[0]==cues


def test_no_edit_without_original_clock_or_confirmed_pause():
    cues=aligned()
    for index,item in [(0,('嗯',0,.5)),(1,('，',.5,.99)),(2,('您',1,1)),(3,('如',1,1.1))]:
        bad=copy.deepcopy(cues)
        bad[0]['caption_chars'][index]=item
        assert run(bad)[0]==bad
    cues[0].pop('caption_chars')
    assert run(cues)[0]==cues
    cues=interview()
    out,pick,d=run(cues,lambda t:False)
    assert out==cues and pick['start']==0 and d=={'opening_audio_fallback':[0]}
    assert run(cues,selection_method='source_continuous_speech_v1')[0]==cues
    cues[-1]['end']=20.5
    assert run(cues)[0]==cues


def test_overlap_and_existing_boundary_gate_are_respected(monkeypatch):
    cues=interview()
    picks=[dict(start=0,end=2,selection_method='source_question_answer_v2'),dict(start=1,end=2)]
    assert selection.prepare_question_openings(cues,picks,{},lambda t:True)==(cues,picks)
    monkeypatch.setattr(selection,'boundary_error',lambda *_:'speaker')
    assert run(cues)[0]==cues


@pytest.mark.parametrize('sound,expected',[(0,True),(8000,False),(500,False)])
def test_real_audio_at_cut(tmp_path,sound,expected):
    src=tmp_path/'source.wav'
    with wave.open(str(src),'wb') as f:
        f.setparams((1,2,16000,0,'NONE',''))
        f.writeframes(sound.to_bytes(2,'little')*16000+(2000).to_bytes(2,'little')*16000)
    assert producer.quiet_question_cut(src,'',.84)==expected
    assert not producer.quiet_question_cut(src,'',1.8)
    assert not producer.quiet_question_cut(tmp_path/'absent.wav','',.84)


def test_opening_cleanup_cannot_recycle_a_published_or_exhausted_answer():
    from exhausted_stories import exhausted_ranges
    from keynote_proposals import remaining_windows
    from publishing_experiment import TREATMENT
    from story_production_backups import plan

    original=interview()
    # A later independent section must remain discoverable on the same source.
    cues=original+[dict(start=30+i*5,end=34+i*5,text=f'另一场访谈的第{i}段谈行业需求变化。')
                   for i in range(30)]
    raw=selection.select(original,whole_source=True)
    edited,normal=selection.prepare_question_openings(cues,raw,{},lambda t:True)
    assert normal[0]['start']==1 and normal[0]['end']==2
    digest='a'*64
    history={'published':{'prior':dict(bvid='prior',source_sha256=digest,
                                      source_segments=[dict(start=0,end=27)])}}
    meta=dict(source_sha256=digest,segments=[dict(start=edited[1]['start'],end=27)])
    assert '重叠' in selection.editorial.source_reuse_error(meta,'',history)
    selected=[dict(normal[0],story_selection={'approved':True})]
    ordered,start=plan(normal,selected)
    review=dict(selected=selected,candidates=normal,excluded_published=[],
                requested_profile=TREATMENT,selection_completed=True,retryable=False,unresolved=[])
    failures=[dict(stage='part-quality',part=i,reason='原画无法通过真人画面清理门禁',
                   retryable=False) for i in (1,2)]
    blocked=exhausted_ranges(edited,ordered,failures,start,review,TREATMENT,TREATMENT,TREATMENT)
    windows=remaining_windows(edited,blocked)
    assert blocked==((1,2),) and windows
    assert all(group[0]['start']>2 for group in windows)
