"""Nominations cannot replace original media checks or reuse prior verdicts."""
from pathlib import Path
import json
import sys

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import alternate_keynote as alt
import measure_recording as measure
import continuous_rescue as rescue


def test_unique_clock_match_requires_both_edges_and_real_signal():
    pytest.importorskip('scipy.signal')
    x=np.random.default_rng(9).normal(0,150,3100)
    b=np.r_[np.zeros(210),x*.7,np.zeros(320)]
    scores=measure.measure(x,b,50,81,47,rate=100)
    assert len(scores)==36 and alt.correspondence(scores,50,81)==pytest.approx(-.9)
    for invalid in [np.r_[b,b],np.zeros_like(b),np.roll(b,1200),np.r_[b[:1700],b[1740:]]]:
        assert not measure.measure(x,invalid,50,81,47,rate=100)
    for i,j,v in [(1,0,float('nan')),(0,0,51),(3,1,.25),(0,2,.73),(35,2,.73),(13,2,.55)]:
        changed=[list(s) for s in scores]
        changed[i][j]=v
        assert alt.correspondence(changed,50,81) is None


def test_failed_frames_are_bound_by_time_not_position(tmp_path):
    root=tmp_path/'_tmp'
    root.mkdir()
    def save(name,x):
        (root/(name+'.json')).write_text(json.dumps(x))
    save('cues_raw',[dict(text='first',start=5,end=14),dict(text='second',start=15,end=26)])
    save('source_question_answers',[dict(start=0,end=1,selection_method='model_proposed_source_sentences_v1')])
    preflight=dict(source_start=5,duration=21,stage='selected-geometry-preflight',final_quality_approved=False)
    error=dict(part=5,stage='part-quality',category='framing',retryable=False)
    def read(**change):
        return list(measure.failed_spans(tmp_path,dict(rejected=[dict(error,**change)])))
    assert read()==[]
    save('tracked_5-one.preflight',preflight)
    save('tracked_5-two.preflight',preflight)
    assert read()[0]['text']=='firstsecond'
    assert not read(part=3) and not read(category='asr_transcript') and not read(retryable=True)
    save('tracked_5-two.preflight',dict(preflight,duration=20))
    assert not read()


def test_unknown_seed_or_invalid_evidence_never_authorizes_recovery(tmp_path):
    url='https://www.bilibili.com/video/BVabc0123456'
    seed=dict(bvid='BVabc0123456',pages=[{}],direct_dispatch=True,no_reprint=0)
    assert alt.admitted(url,[seed])
    for bad in [[],[dict(seed,direct_dispatch=False)],[dict(seed,no_reprint=1)],[dict(seed,pages=[{},{}])]]:
        assert not alt.admitted(url,bad)
    assert not alt.recover(tmp_path,[],dict(source_sha256='../outside'),url,{})
    assert not alt.recover(tmp_path,[],dict(source_sha256='a'*64),url,{})
    assert not alt.propose([],dict(passed=True,source_sha256='a'*64),url,[{}],
                           dict(published={'a':{}}),dict(artifacts=[{}],updated_at=10),20000)


def test_fallback_examples_keep_original_ending_and_reject_qualifiers(monkeypatch):
    monkeypatch.setattr(rescue.editorial,'MIN_SECONDS',20)
    texts=['这里的录音无法听清。','它是一个很难处理的问题。','比如说我们修了新的铁路，没有人坐车就不能盈利，是吧？',
           '那个机场修好以后没人坐飞机，经营起来也是亏损的。','这个是要有人去坐车的。','另外，我们又谈了别的事情。']
    def make(items):
        return [dict(start=i*9,end=i*9+8,text=t) for i,t in enumerate(items)]
    cues=make(texts)
    old=dict(start=0,end=5)
    result=rescue.propose(cues,old,[texts[0]])
    assert [(x['start'],x['end']) for x in result]==[(2,4)]
    assert not rescue.propose(cues,old,[texts[0],texts[3]])
    for i,t in [(1,'如果我们准备建造车站。'),(5,'另外，还有一个风险。'),(5,'但是这里还有一个例外。')]:
        bad=texts.copy()
        bad[i]=t
        rows=make(bad)
        assert not rescue._paired_examples(rows,rescue.selection.sentence_units(rows)[1:])


def test_both_recordings_rechecked_against_current_stock_and_history(monkeypatch):
    import historical_sections as history
    import keynote_proposals as keynote
    monkeypatch.setattr(alt,'admitted',lambda *a:True)
    monkeypatch.setattr(keynote,'validate',lambda *a:([{}],[]))
    seen=[]
    def track(cues,item,digest,*args):
        seen.append(digest)
        return True
    monkeypatch.setattr(history,'fresh',track)
    origin='https://www.bilibili.com/video/BVabc0123456'
    other='https://www.bilibili.com/video/BVabc0123457'
    source='a'*64
    target='b'*64
    sentence='企业盈利要靠经营效率。'
    cues=[dict(start=50,end=65,text=sentence),dict(start=65,end=81,text='许多公司都是这样。')]
    report=dict(source_sha256=target,passed=True)
    good=dict(alternative=other,url=origin,alternative_sha=target,source_sha=source,category='framing',
              method='model_proposed_source_sentences_v1',start=50,end=81,text=sentence+cues[-1]['text'],
              scores=[[50+i*25/9,0,.95] for i in range(10)])
    def run(**changes):
        return alt.propose(cues,report,other,[dict(good,**changes)],dict(published={'valid':{}}),
                           dict(artifacts=[dict(expires_at='2099',parts=[])],updated_at=100),102)
    assert run()[0]['selection_method']=='aligned_keynote_sentences_v1'
    assert seen==[source,target]
    for mismatch in [dict(alternative_sha=source),dict(source_sha=target),dict(text='别的录制。'),
                     dict(category='asr_transcript'),dict(alternative=origin),dict(scores=[])]:
        assert not run(**mismatch)
    for duplicate in [source,target]:
        monkeypatch.setattr(history,'fresh',lambda cues,item,digest,*args:digest!=duplicate)
        assert not run()
