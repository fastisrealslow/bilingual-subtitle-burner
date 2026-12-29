"""Local readback tests. No accepted output or publication is created."""
from copy import deepcopy
import hashlib
import json
import shutil
import sys
from pathlib import Path
import wave

import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import conversion_readback as conversion
import editorial_policy as editorial
import publishing_experiment as story
import story_gap_input as gap_input


def case(question='您当时拿五万元买入，某公司，每股二十元，那和多少股？',amount='五万元'):
    answer='那我没注意，反正就'+amount+'全部买完了。'
    detail='去年我去了工厂实地看了两次。'
    rows=[]
    for n,text in enumerate((question,answer,detail)):
        base=10+8*n
        rows.append(dict(start=base,end=base+7,text=text,
            caption_chars=[[s,base+k/10,base+(k+1)/10] for k,s in enumerate(text)]))
    text=question+answer+detail
    speech=conversion._plain(text).replace('和多少股','合多少股')
    observations=[dict(i=0,pad=pad,lo=(10-pad)*16000,hi=(33+pad)*16000,hash=str(pad)*64,
                       sv=speech,para=speech) for pad in (1,3)]
    sha='a'*64
    pcm='b'*64
    source=dict(passed=True,speaker='林园',source_sha256=sha,duration_sec=1300)
    candidate=dict(start=0,end=2,score=7,selection_method='source_question_answer_v2',
                   reason='独立问答',gap_origin='event',gap_index=None)
    selector=dict(kind='personal_story',version=story.VERSION,subject_quote=question,event_quote=answer,
                  detail_quote=detail,transcript_sha256=story.digest(text))
    gap=dict(version=1,transcript_sha256=story.digest(rows),picks=[candidate])
    review=dict(selected=[dict(candidate,story_selection=selector)],candidates=[candidate],unresolved=[],
                selection_completed=True,requested_profile=story.TREATMENT,transcript_sha256=story.digest(rows))
    reason='和多少股中的和疑为识别错误'
    issues=[dict(sentence_id=0,quote=question,reason=reason)]
    digest=editorial.text_digest(text)
    proof=dict(version=editorial.VERSION,review_protocol=2,evidence_protocol='source_sentence_ranges_v1',
               automatic_only=True,opening_quote=question,standalone_opening=True,complete_argument=True,
               reasoning_present=True,natural_ending=True,summary='回顾初次买入经历',requires_audio_review=True,
               issues=[question],issue_details=[reason],audio_issues=issues,transcript_sha256=digest,
               review_model='fixture',review_model_digest='c'*64)
    audit=dict(issues=[],passed=True,verdict='clear',model_verdict='clear',speaker='林园',
               method='independent_cpu_text_plausibility',model='fixture',model_digest='c'*64,
               transcript_sha256=digest)
    record=dict(first=proof,independent=audit,issues=issues,decision='unresolved',transcript_sha256=digest,
                source_sha256=sha,observations=dict(sha=sha,pcm=pcm,obs=observations,transcript_sha256=digest))
    batch=dict(slug='ly-story-gap-old',accepted=0,selection_completed=True,retryable=False,
               rejected=[dict(category='asr_transcript',retryable=False,stage='part-quality',part=1,
                              reason='原话存在影响观点的识别歧义，须听辨或更换素材')],
               source_context=dict(source,source_url='https://test.invalid/1'))
    chunks=[dict(source_pcm_sha256=pcm,source_video_sha256=sha)]
    cache=dict(identity=dict(source_sha256=sha,automatic_only=True))
    return dict(zip(conversion.FILES,[batch,rows,review,source,record,chunks,cache])),gap,sha


@pytest.mark.parametrize('question,amount',[
    ('您当时拿五万元买入，某公司，每股二十元，那和多少股？','五万元'),
    ('你最开始八千块钱买了，呃深发展，那时候八十八块钱，那和多少股？','八千块钱'),
    ('您起初用六千元买入星河实业，当时三十元，这和多少股呢？','六千元'),
    ('你一开始两万元买了，嗯，春风科技，每股二十五元，那一共和多少股？','两万元')])
def test_single_character_only_and_no_inferred_share_count(question,amount):
    files,gap,sha=case(question,amount)
    original=deepcopy(files)
    proof=conversion.proposal(files,gap,sha)
    assert files==original
    assert proof['edit']['offset']==question.index('和多少股')
    rows=deepcopy(files['_tmp/cues_raw.json'])
    row=rows[0]
    row['caption_chars'][proof['edit']['offset']][0]='合'
    row['text']=question.replace('和多少股','合多少股')
    assert story.digest(rows)==proof['corrected_sha256']


@pytest.mark.parametrize('question',[
    '您当时拿五万元买入，某公司，每股二十元，那和多少钱？',
    '您当时拿五万元买入，某公司，每股二十元，那和多少手？',
    '您当时拿五万元买入，某公司，每股二十元，那和多少股相比？',
    '您当时拿五万元买入，某公司，每股二十元，那和多少股。',
    '您当时拿五万元卖出，某公司，每股二十元，那和多少股？',
    '您当时拿五万元买入，某公司，那和多少股？'])
def test_no_other_units_or_trades(question):
    assert conversion.proposal(*case(question)) is None


@pytest.mark.parametrize('window',[0,1])
@pytest.mark.parametrize('decoder',['sv','para'])
@pytest.mark.parametrize('old,new',[('合多少股','和多少股'),('合多少股','合多少手'),('合多少股','买了多少股'),
                                    ('买入','卖出'),('五万元','三万元'),('二十元','二百元'),
                                    ('没注意','注意'),('买完了','卖完了'),('合多少股','合两千股')])
def test_all_four_readings_must_agree(window,decoder,old,new):
    files,gap,sha=case()
    row=files['_tmp/asr_recheck.json']['observations']['obs'][window]
    row[decoder]=row[decoder].replace(old,new)
    assert not conversion.proposal(files,gap,sha)


@pytest.mark.parametrize('fault',['source','pcm','audit','clock','hash','second','selector','retry','quote',
                                  'wrong_text','accepted','foreign','word_clock','missing','extra','direction'])
def test_incomplete_or_contradictory_archive(fault):
    files,gap,sha=case()
    record=files['_tmp/asr_recheck.json']
    obs=record['observations']['obs']
    if fault=='source':files['_tmp/source_quality.json']['source_sha256']='d'*64
    if fault=='pcm':record['observations']['pcm']='d'*64
    if fault=='audit':record['independent']['passed']=False
    if fault=='clock':obs[0]['lo']+=1
    if fault=='hash':obs[1]['hash']=obs[0]['hash']
    if fault=='second':record['issues']*=2
    if fault=='selector':files['_tmp/story_selection.json']['selection_completed']=False
    if fault=='retry':gap['retry_of']='old'
    if fault=='quote':record['first']['opening_quote']='其他问题'
    if fault=='wrong_text':files['_tmp/cues_raw.json'][0]['text']='更换了问题。'
    if fault=='accepted':files['batch_report.json']['accepted']=1
    if fault=='foreign':files['_tmp/asr_raw_chunks.json'][0]['source_video_sha256']='d'*64
    if fault=='word_clock':
        row=files['_tmp/cues_raw.json'][0]
        row['caption_chars'][row['text'].index('和多少股')][2]=0
        gap['transcript_sha256']=files['_tmp/story_selection.json']['transcript_sha256']=story.digest(files['_tmp/cues_raw.json'])
    if fault=='missing':obs.pop()
    if fault=='extra':gap['picks'].append(dict(gap['picks'][0]))
    if fault=='direction':
        record['issues'][0]['reason']+='，买卖方向矛盾'
        record['first']['issue_details'][0]=record['issues'][0]['reason']
    assert not conversion.proposal(files,gap,sha)


def receipt_fixture(monkeypatch):
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE',story.TREATMENT)
    monkeypatch.setattr(editorial,'MIN_SECONDS',20)
    files,gap,sha=case()
    batch=files['batch_report.json']
    proof=conversion.proposal(files,gap,sha)
    row=dict(slug=batch['slug'],source_url=proof['source_url'],experiment_mother_sha256=sha,
             editorial_profile=story.TREATMENT,production_dispatch_run_id=21,archive_gap=gap)
    retry=dict(row,slug='ly-story-gap-new',recovery_origin_run_id=21,production_dispatch_run_id=22,
               archive_gap=dict(gap,correction=proof,retry_of=row['slug']))
    state=dict(dispatched=[row,retry],published={'prior':dict(bvid='other')})
    return files,state,retry


@pytest.mark.parametrize('fault',['missing','duplicate','published','uploading','wrong_run','wrong_source',
                                  'changed_pick','wrong_url','wrong_type','chain','collision'])
def test_retry_of_only_one_bound_job(monkeypatch,fault):
    files,state,retry=receipt_fixture(monkeypatch)
    old=state['dispatched'][0]
    args=state,retry['slug'],files['_tmp/source_quality.json'],retry['source_url']
    assert gap_input.receipt(*args)
    if fault=='missing':state['dispatched'].pop(0)
    if fault=='duplicate':state['dispatched'].append(deepcopy(old))
    if fault=='published':state['published'][old['slug']]=dict(bvid='receipt')
    if fault=='uploading':old['uploading']=True
    if fault=='wrong_run':retry['recovery_origin_run_id']=22
    if fault=='wrong_source':old['experiment_mother_sha256']='f'*64
    if fault=='changed_pick':old['archive_gap']=dict(old['archive_gap'],picks=[])
    if fault=='wrong_url':old['source_url']='https://test.invalid/2'
    if fault=='wrong_type':old['editorial_profile']=story.BASELINE
    if fault=='chain':old['archive_gap']['retry_of']='another'
    if fault=='collision':retry['archive_gap']['retry_of']=retry['slug']
    with pytest.raises(ValueError):gap_input.receipt(*args)


@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='local PCM decode needs ffmpeg')
def test_real_pcm_replay_and_changed_window_never_mutate_raw(tmp_path):
    files,gap,_sha=case()
    src=tmp_path/'source.wav'
    pcm=bytes(range(256))*5000
    with wave.open(str(src),'wb') as w:
        w.setparams((1,2,16000,0,'NONE','not compressed'))
        w.writeframes(pcm)
    sha=hashlib.sha256(src.read_bytes()).hexdigest()
    raw=json.dumps(files,ensure_ascii=False).replace('a'*64,sha).replace('b'*64,hashlib.sha256(pcm).hexdigest())
    files=json.loads(raw)
    raw=files['_tmp/cues_raw.json']
    original=deepcopy(raw)
    (tmp_path/'asr_raw_chunks.json').write_text(json.dumps(files['_tmp/asr_raw_chunks.json']))
    obs=files['_tmp/asr_recheck.json']['observations']['obs']
    for row in obs:row['hash']=hashlib.sha256(pcm[2*row['lo']:2*row['hi']]).hexdigest()
    proof=conversion.proposal(files,gap,sha)
    receipt=dict(gap,retry_of=proof['retry_of'],correction=proof)
    revised=conversion.apply(src,tmp_path,raw,receipt,sha,proof['source_url'])
    assert raw==original and story.digest(revised)==proof['corrected_sha256']
    obs[0]['hash']='f'*64
    with pytest.raises(ValueError,match='复听时窗'):
        conversion.apply(src,tmp_path,raw,receipt,sha,proof['source_url'])


@pytest.mark.parametrize('block',['original','corrected','new_selection','media'])
def test_cli_rechecks_both_versions_and_never_carries_an_old_verdict(monkeypatch,tmp_path,block):
    import time
    import produce_cn as pc
    files,state,retry=receipt_fixture(monkeypatch)
    monkeypatch.setattr(editorial,'CONTENT_POLICY','reference_v1')
    source=dict(files['_tmp/source_quality.json'],visual_identity={},resolution=dict(width=1920,height=1080))
    raw=files['_tmp/cues_raw.json']
    snapshot=deepcopy(raw)
    (tmp_path/'state.json').write_text(json.dumps(state))
    (tmp_path/'.automation').mkdir()
    (tmp_path/'.automation/source_inventory.json').write_text(json.dumps(dict(artifacts=[],updated_at=time.time())))
    for key,value in dict(LINYUAN_AUTOMATIC_ONLY='true',SOURCE_EDITORIAL_FIRST='true',
                          PUBLICATION_STATE_PATH=str(tmp_path/'state.json'),
                          SOURCE_ORIGIN_URL=retry['source_url']).items():
        monkeypatch.setenv(key,value)
    monkeypatch.delenv('REPAIR_BVID',raising=False)
    def transcribe(src,work,api):
        (work/'asr_raw_chunks.json').write_text(json.dumps(files['_tmp/asr_raw_chunks.json']))
        return raw
    observed=[]
    checks=[]
    def preflight(cues,picks,*args):
        version='corrected' if '合多少股' in cues[0]['text'] else 'original'
        checks.append(version)
        return ([],[dict(reason='重复')]) if version==block else (picks,[])
    def classify(messages,*args,**kwargs):
        observed.append('reader')
        assert kwargs['read_cache'] is False
        assert '合多少股' in messages[0]['content'] and '和多少股' not in messages[0]['content']
        return dict(candidate_0=dict(kind='skip' if block=='new_selection' else 'personal_story',
                                     subject_sentence=0,event_sentence=1,detail_sentence=2))
    def render(src,work,out,rows,*args,**kwargs):
        observed.append('render')
        assert '合多少股' in rows[0]['text']
        assert kwargs['preselected_picks'][0]['story_selection']['subject_quote']==rows[0]['text']
        raise pc.VisualQualityError('画面门禁不通过')
    monkeypatch.setattr(conversion,'_verify_pcm',lambda *a:observed.append('pcm'))
    for key,value in dict(BASE=tmp_path,TEXT_BACKEND='local',load_key=lambda:None,
                          run_source_quality_gate=lambda *a:source,transcribe=transcribe,
                          llm=classify,story_selection_inputs=preflight,produce_part_with_budget=render).items():
        monkeypatch.setattr(pc,key,value)
    video=tmp_path/'input.mp4'
    video.write_bytes(b'fixture')
    monkeypatch.setattr(sys,'argv',['produce_cn','--source',str(video),'--slug',retry['slug'],
                                    '--split-highlights','--require-live-video'])
    if block=='media':
        assert pc.main()==2
    else:
        with pytest.raises((ValueError,pc.VisualQualityError)):
            pc.main()
    assert checks==(['original'] if block=='original' else ['original','corrected'])
    assert observed=={'original':[],'corrected':['pcm'],'new_selection':['pcm','reader'],
                      'media':['pcm','reader','render']}[block]
    assert raw==snapshot
    assert not (tmp_path/'deliver'/retry['slug']/'meta.json').exists()
