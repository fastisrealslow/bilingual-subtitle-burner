"""Dispatch-bound story gap ingestion, without a network or media upload."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import editorial_policy as editorial
import publishing_experiment as story
import story_gap_input as gap


@pytest.fixture
def sample(monkeypatch):
    monkeypatch.setattr(editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(editorial,'MIN_SECONDS',20)
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE',story.TREATMENT)
    lines=['另外一段无关回答。','请问您当初是怎么认识茅台的？','去年我去了茅台的工厂。',
           '我后来走访了当地经销商，了解了他们几年的销量。','下一题是什么？']
    cues=[dict(start=i*9,end=i*9+8,text=t) for i,t in enumerate(lines)]
    pick=dict(start=1,end=3,score=7.0,reason='待全新选题',gap_origin='event',gap_index=None,
              selection_method='source_question_answer_v2')
    source=dict(passed=True,source_sha256='a'*64,duration_sec=1400,visual_identity={},
                resolution=dict(width=1576,height=886))
    url='https://test.invalid/1'
    slug='ly-story-gap-sample'
    dispatch=dict(slug=slug,source_url=url,experiment_mother_sha256=source['source_sha256'],
                  editorial_profile=story.TREATMENT,archive_gap=dict(version=1,
                  transcript_sha256=story.digest(cues),picks=[pick]))
    state=dict(dispatched=[dispatch],published={'x':dict(bvid='BV-other',source_sha256='f'*64)})
    return dict(state=state,slug=slug,source=source,url=url,cues=cues,raw_digest=story.digest(cues),
                inventory=dict(updated_at=100,artifacts=[]),now=102)


@pytest.mark.parametrize('origin,index,method',[('event',None,'personal_event_proposal_v1'),
    ('event',None,'source_question_answer_v2'),('budget',34,'source_question_answer_v2')])
def test_only_receipt_ranges_reach_reader(sample,origin,index,method):
    pick=sample['state']['dispatched'][0]['archive_gap']['picks'][0]
    pick.update(gap_origin=origin,gap_index=index,selection_method=method)
    original=deepcopy(sample)
    selected=gap.candidates(**sample)
    assert selected==[pick] and selected[0] is not pick and original==sample


@pytest.mark.parametrize('fault',['missing','duplicate','foreign','sha','profile','baseline','history',
    'version','clock','raw','range','type','stale','overlap','duplicate_text','unreviewed_source',
    'fields','origin','budget','unknown','empty','repeat','wrong_slug','missing_span','nonfinite'])
def test_reject_invalid_evidence_or_reuse(sample,monkeypatch,fault):
    state=sample['state']
    row=state['dispatched'][0]
    data=row['archive_gap']
    pick=data['picks'][0]
    if fault=='missing':state['dispatched']=[]
    if fault=='duplicate':state['dispatched'].append(dict(row,source_url='foreign'))
    if fault=='foreign':row['source_url']='https://test.invalid/other'
    if fault=='sha':row['experiment_mother_sha256']='d'*64
    if fault=='profile':row['editorial_profile']=story.BASELINE
    if fault=='baseline':monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE',story.BASELINE)
    if fault=='history':state['published']={}
    if fault=='version':data['version']=True
    if fault=='clock':sample['cues'][0]['start']+=.01
    if fault=='raw':sample['raw_digest']='e'*64
    if fault=='range':pick['end']=30
    if fault=='type':pick['start']=True
    if fault=='stale':sample['now']+=10800
    if fault=='unreviewed_source':sample['source']['passed']=False
    if fault=='fields':pick['story_selection']={'approved':True}
    if fault=='origin':pick['gap_origin']='replay'
    if fault=='budget':pick.update(gap_origin='budget',gap_index=False)
    if fault=='unknown':pick['selection_method']='manual'
    if fault=='empty':data['picks']=[]
    if fault=='repeat':data['picks'].append(dict(pick))
    if fault=='wrong_slug':sample['slug']='other'
    if fault=='nonfinite':pick['score']=float('nan')
    if fault in ('overlap','duplicate_text','missing_span'):
        part=dict(status='verified',source_sha256='a'*64)
        if fault=='overlap':part['segments']=[dict(start=10,end=18)]
        if fault=='duplicate_text':
            part['source_sha256']='b'*64
            part['fingerprints']=gap.fingerprint(''.join(r['text'] for r in sample['cues'][1:4]))
        sample['inventory']['artifacts']=[dict(parts=[part])]
    with pytest.raises(ValueError):
        gap.candidates(**sample)


@pytest.mark.parametrize('fault',['skip','changed_after_asr','history','unrelated','render','baseline'])
def test_cli_does_not_fall_back_or_expand_questions(tmp_path,monkeypatch,sample,fault):
    import produce_cn as pc
    import source_selection,story_event_proposals
    state=tmp_path/'publication.json'
    state.write_text(json.dumps(sample['state']))
    (tmp_path/'.automation').mkdir()
    stock=tmp_path/'.automation/source_inventory.json'
    stock.write_text(json.dumps(dict(sample['inventory'],updated_at=time.time())))
    for k,v in dict(LINYUAN_AUTOMATIC_ONLY='true',SOURCE_EDITORIAL_FIRST='true',
                    PUBLICATION_STATE_PATH=str(state),SOURCE_ORIGIN_URL=sample['url']).items():
        monkeypatch.setenv(k,v)
    monkeypatch.delenv('REPAIR_BVID',raising=False)
    def never(*args,**kwargs):
        pytest.fail('ordinary candidate discovery or question edits must not run')
    monkeypatch.setattr(source_selection,'select',never)
    monkeypatch.setattr(source_selection,'prepare_question_openings',never)
    monkeypatch.setattr(story_event_proposals,'additional',never)
    def transcribe(*args):
        if fault=='changed_after_asr':
            state.write_text(json.dumps(dict(sample['state'],dispatched=[])))
        return sample['cues']
    def decide(*args,**kwargs):
        return {'candidate_0':dict(kind='skip' if fault=='skip' else 'company_case',
                                    subject_sentence=0,event_sentence=1,detail_sentence=2)}
    calls=[]
    def render(src,work,out,rows,*args,**kwargs):
        import os
        assert os.environ['LINYUAN_SPOKEN_VERIFIED']=='1'
        assert kwargs['source_report']['measure_close_up'] is True
        calls.append((story.profile(),rows))
        if fault=='baseline':return dict(editorial_profile=story.BASELINE)
        raise pc.VisualQualityError('封面质检拒绝，不能回退常规版')
    for key,value in dict(BASE=tmp_path,TEXT_BACKEND='local',load_key=lambda:None,
                          run_source_quality_gate=lambda *a:sample['source'],transcribe=transcribe,
                          llm=decide,produce_part_with_budget=render).items():
        monkeypatch.setattr(pc,key,value)
    if fault=='history':
        monkeypatch.setattr(pc,'story_selection_inputs',lambda *a:([],[{'reason':'重复'}]))
    if fault=='unrelated':
        original=story.choose_stories
        def changed(*args):
            result=original(*args)
            result['selected'][0]['end']=4
            return result
        monkeypatch.setattr(story,'choose_stories',changed)
    video=tmp_path/'fixture.mp4'
    video.write_bytes(b'fixture')
    monkeypatch.setattr(sys,'argv',['produce_cn','--source',str(video),'--slug',sample['slug'],
                                    '--split-highlights','--require-live-video'])
    if fault in ('render','baseline'):
        assert pc.main()==2
        assert calls==[(story.TREATMENT,sample['cues'][1:4])]
    else:
        with pytest.raises((ValueError,pc.VisualQualityError)):
            pc.main()
        assert not calls
        if fault=='skip':
            report=json.loads((tmp_path/'deliver'/sample['slug']/'batch_report.json').read_text())
            assert report['accepted']==0 and report['selection_completed'] and not report['retryable']
            assert report['rejected'][0]['error_type']=='NoGroundedStory'
    assert not (tmp_path/'deliver'/sample['slug']/'meta.json').exists()
    assert story.profile()==story.TREATMENT


def test_dispatcher_fingerprints_and_prior_gap_are_rechecked(sample):
    row=sample['state']['dispatched'][0]
    fp=gap.fingerprint(''.join(r['text'] for r in sample['cues'][1:4]))
    row['archive_gap']['fingerprints']=[fp]
    assert gap.candidates(**sample)
    row['archive_gap']['fingerprints']=[]
    with pytest.raises(ValueError,match='指纹'):
        gap.candidates(**sample)
    row['archive_gap']['fingerprints']=[fp]
    sample['state']['dispatched'].append(dict(row,slug='ly-story-gap-prior'))
    with pytest.raises(ValueError,match='其他补选'):
        gap.candidates(**sample)


@pytest.mark.parametrize('change',[{'unresolved':[{'error':'timeout'}]},{'selection_completed':False},
        {'rejected':[]},{'rejected':[dict(index=0,reason='timeout')]},
        {'rejected':[dict(index=2,reason='no_grounded_story')]},{'selected':[{}]},
        {'transcript_sha256':'other'},{'candidates':[]},{'requested_profile':'baseline'}])
def test_broken_reviews_keep_runtime_recovery(change):
    cues=[{'text':'访谈'}]
    picks=[{'start':0,'end':0}]
    valid=dict(unresolved=[],selection_completed=True,selected=[],transcript_sha256=story.digest(cues),
        requested_profile=story.TREATMENT,candidates=picks,rejected=[dict(index=0,reason='no_grounded_story')])
    assert gap.completed_skip(valid,picks,cues)
    assert not gap.completed_skip(dict(valid,**change),picks,cues)


@pytest.mark.parametrize('change',['none','sha','run','source','parent','origin','upload','stock','changed','mixed'])
def test_measured_review_preserves_original_dispatch_and_exclusions(sample,change):
    state=sample['state']
    row=state['dispatched'][0]
    row.update(experiment_parent_slug='primary',recovery_origin_run_id=21,output_layout='landscape')
    prior=deepcopy(row)
    prior.update(slug='ly-story-gap-before',production_dispatch_run_id=32)
    state['dispatched'].append(prior)
    row['archive_gap'].update(retry_of=prior['slug'],recheck_run_id=32)
    if change=='sha':prior['experiment_mother_sha256']='b'*64
    if change=='run':prior['production_dispatch_run_id']=33
    if change=='source':prior['source_url']+='0'
    if change=='parent':prior['experiment_parent_slug']='other'
    if change=='origin':row['recovery_origin_run_id']=31
    if change=='upload':prior['uploading']=True
    if change=='stock':
        sample['inventory']['artifacts']=[dict(slug=prior['slug'],parts=[dict(status='verified')])]
    if change=='changed':row['archive_gap']['picks'][0]['score']=9
    if change=='mixed':row['archive_gap']['correction']={}
    if change=='none':
        assert gap.candidates(**sample)==prior['archive_gap']['picks']
    else:
        with pytest.raises(ValueError):
            gap.candidates(**sample)


@pytest.mark.parametrize('slug',['ly-story-gap-a','ly-spoken-b'])
def test_completed_decline_is_terminal_for_both_automatic_routes(sample,slug):
    cues=sample['cues']
    picks=sample['state']['dispatched'][0]['archive_gap']['picks']
    valid=dict(unresolved=[],selection_completed=True,selected=[],transcript_sha256=story.digest(cues),
        requested_profile=story.TREATMENT,candidates=picks,rejected=[dict(index=0,reason='no_grounded_story')])
    def check(review):
        return gap.no_story_report(slug,sample['source'],sample['url'],review,picks,cues)
    assert check(valid)['retryable'] is False
    assert check(valid)['source_context']['source_url']==sample['url']
    assert check(valid)['accepted']==0
    assert not check(dict(valid,unresolved=[{'error':'timeout'}]))
    assert not check(dict(valid,selection_completed=False))
    assert not check(dict(valid,selected=picks))
    assert not check(dict(valid,transcript_sha256='mismatch'))
