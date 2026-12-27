import json
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as pc
import publishing_experiment as story
import story_answer_retry as retry


@pytest.fixture(autouse=True)
def daily(monkeypatch):
    monkeypatch.setattr(pc.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(pc.editorial,'MIN_SECONDS',20)


def example():
    lines=['请问您当初是怎么认识茅台的？','我第一次了解茅台是在朋友的介绍会上。',
           '我后来走访了当地经销商，了解了他们几年的销量。','后来又去调研了，是吧？对对，去了两次。']
    cues=[dict(start=12*i,end=12*i+11,text=t) for i,t in enumerate(lines)]
    p=dict(start=0,end=3,selection_method='source_question_answer_v2',score=7,reason='原始问答')
    selected=story.validate_choices(cues,[p],{'candidate_0':dict(kind='company_case',
        subject_sentence=0,event_sentence=1,detail_sentence=2)})[0]
    return cues,selected


def test_requires_original_event_detail_and_new_independent_selection(tmp_path):
    c,p=example()
    q=retry.candidate(c,p)
    assert (q['start'],q['end'])==(1,2) and 'story_selection' not in q
    def read(subject=0, event=0, detail=1, kind='company_case'):
        return retry.reselect(c,q,p,lambda *a:{'candidate_0':dict(kind=kind,
            subject_sentence=subject,event_sentence=event,detail_sentence=detail)},tmp_path/'reader.json')
    selected=read()['story_selection']
    assert selected['subject_quote']==c[1]['text']
    assert selected['transcript_sha256']==story.digest(c[1]['text']+c[2]['text'])
    assert not read(kind='skip') and not read(subject=1) and not read(detail=0)


@pytest.mark.parametrize('case',['digest','wrong_subject','warning','unfinished','gap','short','ambiguous','correction',
                                 'cutaway','holding','repeat','different_role','missing_detail'])
def test_no_shortcut_for_incomplete_or_changed_evidence(case):
    c,p=example()
    old=p['story_selection']
    if case=='wrong_subject':
        c[1]['text']=old['event_quote']=c[1]['text'].replace('茅台','腾讯')
    if case=='correction': c[3]['text']='后来是这样，是吧？不是的，我从没去过。'
    if case=='warning': c[3]['text']+='但有风险。'
    if case=='unfinished': c[2]['text']=old['detail_quote']=c[2]['text'][:-1]+'，'
    if case=='gap': c[1]['start']=c[0]['end']
    if case=='short': c[2]['end']=30
    if case=='ambiguous': c[3]['text']='然后我又去走访了一年。'
    if case=='cutaway':p['field_dialogue']={'approved':True}
    if case=='holding':old['company_holding_evidence_version']=1
    if case=='repeat':c[3]['text']+=c[1]['text']
    if case=='different_role':p['selection_method']='story_complete_answer_v1'
    if case=='missing_detail':old['detail_quote']='我非常谨慎。'
    old['transcript_sha256']=story.digest(''.join(x['text'] for x in c)) if case!='digest' else 'bad'
    assert not retry.candidate(c,p)


def test_only_specific_measured_failures():
    guest='该镜头未核实林园，不能切换到其他人'
    assert retry.picture_blocked(ValueError(guest),0,10)
    assert not retry.picture_blocked(RuntimeError(guest),0,10)
    for message in ('标题审核失败','封面生成/人物/角标复检失败：'+guest,'ASR超时','原话存在影响观点的识别歧义'):
        assert not retry.picture_blocked(ValueError(message),0,10)
    failure=ValueError('整段取景预检：源 5.12s，逐帧取景：来源角标无法避开且保留完整人脸')
    assert retry.picture_blocked(failure,0,10) and not retry.picture_blocked(failure,7,10)


def test_late_append_is_atomic_bounded_and_preserves_prior_turn_indices():
    items=[(0,7,[]),(0,7,[{'retry':1}]),(0,7,[])]
    prior=items[:]
    pending=[({},dict(start=i,end=i+1)) for i in [1,3,5]]
    def fail_second(_,p):
        if p['start']==3:raise ValueError('no decision')
        return p
    with pytest.raises(ValueError):retry.append_retries(items,pending,fail_second)
    assert items==prior
    assert retry.append_retries(items,pending,lambda _,p:p)=={3,4}
    assert items[:3]==prior and items[3]==(1,2,[dict(start=0,end=1)])
    assert retry.append_retries(items,pending,lambda _,p:p)==set()


def test_history_stock_and_expiration_are_mandatory():
    c,p=example()
    q=retry.candidate(c,p)
    state=dict(published={'x':dict(bvid='x',source_sha256='f'*64)})
    inv=dict(artifacts=[],updated_at=500)
    def test(now=510,ranges=(),preflight=pc.story_selection_inputs):
        return retry.unpublished(c,q,dict(source_sha256='a'*64,duration_sec=1300,passed=True),
            'https://test.invalid/1',state,inv,ranges,preflight,now)
    assert test() and not test(now=20000) and not test(ranges=[[(12,35)]])
    assert not test(preflight=lambda *a:([],[{}]))
    inv['artifacts']=[dict(expires_at='2099-01-01',parts=[dict(status='verified',source_sha256='a'*64,
        segments=[dict(start=12,end=35)])])]
    assert not test()
    inv['artifacts']=[]
    state['published']={}
    assert not test()


@pytest.mark.parametrize('baseline_ok,reader_skip',[(True,False),(False,True),(False,False)])
def test_actual_queue_keeps_baseline_first_and_does_not_recurse(tmp_path,monkeypatch,baseline_ok,reader_skip):
    import source_selection,visual_selection,story_event_proposals
    c,p=example()
    for key,value in dict(LINYUAN_AUTOMATIC_ONLY='true',SOURCE_EDITORIAL_FIRST='true',
                          LINYUAN_EDITORIAL_PROFILE=story.TREATMENT,SOURCE_ORIGIN_URL='https://test.invalid/one',
                          PUBLICATION_STATE_PATH=str(tmp_path/'state.json')).items():
        monkeypatch.setenv(key,value)
    for key in ('SOURCE_VISUAL_CHAPTERS','REPAIR_BVID'):
        monkeypatch.delenv(key,raising=False)
    (tmp_path/'state.json').write_text(json.dumps(dict(dispatched=[],published={'x':dict(bvid='x',source_sha256='f'*64)})))
    (tmp_path/'.automation').mkdir()
    (tmp_path/'.automation/source_inventory.json').write_text(json.dumps(dict(artifacts=[],updated_at=time.time())))
    video=tmp_path/'input.mp4'
    video.write_bytes(b'fixture')
    report=dict(passed=True,source_sha256='a'*64,duration_sec=1400,visual_identity={},resolution=dict(width=1576,height=886))
    for key,value in dict(BASE=tmp_path,TEXT_BACKEND='local',load_key=lambda:None,
                          run_source_quality_gate=lambda *a:report,transcribe=lambda *a:c,
                          _download_speaker_reference=lambda *a:None,_local_face_models=lambda:None,
                          _ocr=lambda:None).items():
        monkeypatch.setattr(pc,key,value)
    ordinary={k:v for k,v in p.items() if k!='story_selection'}
    monkeypatch.setattr(source_selection,'select',lambda *a,**kw:[ordinary])
    monkeypatch.setattr(visual_selection,'rank',lambda s,c,p,*a:p)
    monkeypatch.setattr(story_event_proposals,'additional',lambda *a:[])
    reads=[]
    def classify(*a,**kw):
        reads.append(True)
        i=len(reads)==1
        return {'candidate_0':dict(kind='company_case' if i or not reader_skip else 'skip',
            subject_sentence=0,event_sentence=int(i),detail_sentence=1+int(i))}
    monkeypatch.setattr(pc,'llm',classify)
    calls=[]
    def render(src,work,out,seg,*a,**kw):
        calls.append((story.profile(),seg[0]['start'],seg[-1]['end']))
        if story.profile()==story.BASELINE and baseline_ok:
            return dict(final='fixture.mp4',title='标题',editorial_profile=story.BASELINE,
                        render_mode='live_video_card',resolution=dict(width=720,height=1280),duration_sec=35)
        raise ValueError('该镜头未核实林园，不能切换到其他人')
    monkeypatch.setattr(pc,'produce_part_with_budget',render)
    monkeypatch.setattr(sys,'argv',['produce_cn','--source',str(video),'--slug','answer',
                                    '--split-highlights','--require-live-video'])
    assert pc.main()==(0 if baseline_ok else 2)
    expected=[(story.TREATMENT,0,47),(story.BASELINE,0,47)]
    if not baseline_ok and not reader_skip:expected.append((story.TREATMENT,12,35))
    assert calls==expected
    assert len(reads)==(1 if baseline_ok else 2)
