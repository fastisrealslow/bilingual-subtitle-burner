import copy
import json
from pathlib import Path
import sys

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'linyuan'),str(ROOT/'linyuan'/'fc')]
import spoken_dispatch as dispatch
import spoken_recovery as sr
import spoken_impact as impact
import editorial_policy as editorial


def approval_case():
    q='假如一出错，那就耽误大家了。'
    text='操作前先检查。'+q+'所以还要再核对。'
    rows=[dict(text=text,start=40.,end=54.)]
    why='“假如一出错”里“一”可能是口吃，影响风险描述'
    issue=dict(quote=q,sentence_id=1,reason=why)
    digest=editorial.text_digest(text)
    proof=dict(automatic_only=True,version=editorial.VERSION,review_protocol=2,
        evidence_protocol='source_sentence_ranges_v1',requires_audio_review=True,
        model_requires_audio_review=True,transcript_sha256=digest,review_model='cpu',
        review_model_digest='m',issues=[q],audio_issues=[issue],issue_details=[why],
        standalone_opening=True,complete_argument=True,reasoning_present=True,natural_ending=True,
        claim_quote='操作前先检查。',reasoning_quote=q,conclusion_quote='所以还要再核对。',summary='操作要先检查')
    audit=dict(method='independent_cpu_text_plausibility',model='cpu',model_digest='m',
               transcript_sha256=digest,issues=[],passed=True,verdict='clear',model_verdict='clear')
    observations=[dict(i=0,pad=p,hash=str(p)*64,lo=(40-p)*16000,hi=(54+p)*16000,
                       sv=text,para=text) for p in (1,3)]
    return rows,proof,audit,observations


def test_exact_whole_quote_is_eligible_for_review_not_approval():
    case=approval_case()
    assert not impact.prepare(*case)
    notes=impact.prepare(*case,conversational=True)
    assert notes and notes[0]['exact']==4 and notes[0]['speech_pattern']=='condition'
    def call(verdict):
        return lambda *a:json.dumps(dict(item_0=dict(impact=verdict,evidence=1,reason='原话写明出错会耽误大家')))
    assert not impact.assess(*case,call('material'),conversational=True)
    assert not impact.assess(*case,call('uncertain'),conversational=True)
    assert impact.assess(*case,call('minor'),conversational=True)
    assert case[1]['requires_audio_review'] and case[1]['audio_issues']


@pytest.mark.parametrize('fault',['sha','alignment','ending','number','incorrect','missing','hash','model',
                                  'negated','conflict','omit','second','term','entity','audit'])
def test_unresolved_never_waived(fault):
    rows,proof,audit,obs=approval_case()
    issue=proof['audio_issues'][0]
    if fault=='sha':audit['transcript_sha256']='x'
    if fault=='alignment':obs[0]['lo']+=1
    if fault=='ending':proof['natural_ending']=False
    if fault=='number':issue['reason']+='金额不明'
    if fault=='incorrect':obs[0]['sv']=obs[0]['sv'].replace('耽误','方便')
    if fault=='missing':obs.pop()
    if fault=='hash':obs[1]['hash']=obs[0]['hash']
    if fault=='model':audit['model']='different'
    if fault=='negated':obs[0]['para']=obs[0]['para'].replace('出错','不出错')
    if fault=='conflict':issue['reason']+='疑似漏掉否定词'
    if fault=='omit':issue['reason']+='疑似漏字'
    if fault=='second':proof['audio_issues'].append(dict(quote='别的句子'))
    if fault=='term':issue['reason']='“假如一出售”可能是口吃'
    if fault=='entity':issue['reason']+='公司名不确定'
    if fault=='audit':audit.update(passed=False,issues=[issue])
    assert not impact.prepare(rows,proof,audit,obs,conversational=True)


def market():
    text='股票的收盘价和开盘价，看周开线。'
    cues=[dict(text=text,start=10,end=20,caption_chars=[[t,10+i*.2,10+i*.2+.1] for i,t in enumerate(text)])]
    proof=dict(sha='c'*64,pcm='d'*64,transcript_sha256=editorial.text_digest(text),
               obs=[dict(i=0,sentence_end=1,lo=(10-p)*16000,hi=(20+p)*16000,pad=p,
                    hash=str(p)*64,sv='看周 K 线',para='看周开线') for p in (1,3)])
    return cues,proof


def test_spelling_preserves_raw_alignment():
    cues,proof=market()
    snapshot=copy.deepcopy(cues)
    new,notes=sr.propose_spelling(cues,list(sr.spellings(cues)),proof,'c'*64)
    assert len(notes)==1 and '周K线' in new[0]['text'] and cues==snapshot
    assert ''.join(c[0] for c in new[0]['caption_chars'])==new[0]['text']
    assert [c[1:] for c in new[0]['caption_chars']]==[c[1:] for c in cues[0]['caption_chars']]


@pytest.mark.parametrize('fault',['clock','source','missing','mixed','altered','ambiguous','other_topic'])
def test_no_guess_on_incomplete_evidence(fault):
    c,p=market()
    if fault=='clock':c[0]['caption_chars'][0][0]='改'
    if fault=='source':p['sha']='f'*64
    if fault=='missing':p['obs'].pop()
    if fault=='mixed':p['obs'][0]['sv']='看月K线'
    if fault=='altered':c[0]['text']='前面'+c[0]['text']
    if fault=='ambiguous':p['obs'][0]['para']='周开线周开线'
    if fault=='other_topic':c[0]['text']='公交车周开线。'
    assert not sr.propose_spelling(c,list(sr.spellings(c)),p,'c'*64)[1]


def test_complete_event_and_no_hard_coded_cues(monkeypatch,tmp_path):
    monkeypatch.setattr(editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(editorial,'MIN_SECONDS',20.)
    rows=[dict(text=t,start=10*i,end=10*i+9) for i,t in enumerate((
        '我去年去了一家工厂。','负责人给我看了生产线。','我发现订单全来自本地。','谢谢大家。'))]
    pick,context=sr.episodes(rows,[])[0]
    assert (pick['start'],pick['end'])==(0,2)
    assert not sr.episodes(rows,[pick])
    log=tmp_path/'extra.json'
    picks=sr.proposals(rows,[],log)
    assert picks==[pick] and 'story_selection' not in pick
    assert json.loads(log.read_text())[0]['approved_for_delivery'] is False
    from publishing_experiment import choose_stories, selection_request
    assert '亲自走访' in selection_request(rows,picks)[0]
    assert '亲自走访' not in selection_request(rows,[dict(start=0,end=2)])[0]
    def skip(prompt,schema):
        return json.dumps(dict(candidate_0=dict(kind='skip',subject_sentence=0,event_sentence=0,detail_sentence=1)))
    result=choose_stories(rows,picks,skip,tmp_path/'story.json')
    assert result['selected']==[] and result['rejected']
    rows[3]['text']='但还有一个前提。'
    assert not sr.episodes(rows,[])
    rows[0]['text']='我假如去年去了一家工厂。'
    assert not sr.episodes(rows,[])


def receipt():
    url='https://m.weibo.cn/detail/12345678912345'
    row=dict(slug='old',latest_run=11,source_sha256='a'*64)
    parent=dict(slug='old',failed=True,source_quality_rejected=True,production_dispatch_run_id=11,
        failure_stage='editorial-or-render',editorial_profile='field-story-v1',source_url=url,
        production_failure_summary=dict(slug='old',accepted=0,artifact_id=55,run_id=11,
            source_context=dict(passed=True,source_sha256='a'*64,source_url=url)))
    return dict(published={'x':{}},dispatched=[parent]),row,parent


def test_only_failed_portrait_shots_can_try_a_native_wide_slot():
    sha='a'*64
    task=dict(spoken_discovery_only=True,failed=True,experiment_mother_sha256=sha,
              production_dispatch_run_id=17,output_layout='portrait',
              production_failure_summary=dict(run_id=17,accepted=0))
    selected=dict(selection_method='continuous_experience_v1',story_selection={'version':1})
    batch=dict(source_context=dict(passed=True,source_sha256=sha,resolution=dict(width=1920,height=1080)),
               accepted=0,rejected=[dict(category='framing')])
    def check(n=1):
        return dispatch.wide_retry([task],sha,dict(landscape=n),lambda row,i:
            dict(batch_report=batch,story_selection=dict(selected=[selected])))
    assert check() and not check(0)
    task['failed']=False
    assert not check()
    task.update(failed=True,output_layout='landscape')
    assert not check()
    task['output_layout']='portrait'
    batch['accepted']=1
    assert not check()
    batch.update(accepted=0,rejected=[dict(category='asr_transcript')])
    assert not check()


def test_trial_never_changes_parent():
    state,row,parent=receipt()
    assert dispatch.original(state,row,[],set())==parent
    assert parent['failed'] and parent['source_quality_rejected']
    assert not sr.enabled(state,'old',parent['production_failure_summary']['source_context'],parent['source_url'])
    with pytest.raises(ValueError):dispatch.original(state,row,[],{'12345678912345'})


def test_daily_audio_check_does_not_enable_archive_discovery():
    state,_,parent=receipt()
    ctx=parent['production_failure_summary']['source_context']
    url=parent['source_url']
    row=dict(slug='regular',source_url=url)
    state['dispatched']=[row]
    assert sr.enabled(state,'regular',ctx,url)
    assert not sr.discovery_only(state,'regular')
    assert not sr.enabled(dict(state,published={}),'regular',ctx,url)
    assert not sr.enabled(state,'regular',dict(ctx,source_url='other'),url)
    row['publication_quarantined']=True
    assert not sr.enabled(state,'regular',ctx,url)


def test_daily_still_requires_current_dispatch_and_verified_audio(monkeypatch):
    state,_,parent=receipt()
    ctx=parent['production_failure_summary']['source_context']
    url=parent['source_url']
    row=dict(slug='regular',source_url=url)
    state['dispatched']=[row]
    monkeypatch.setattr(sr,'DAILY',False)
    assert not sr.enabled(state,'regular',ctx,url)
    monkeypatch.setattr(sr,'DAILY',True)
    assert sr.enabled(state,'regular',ctx,url)
    assert not sr.enabled(state,'regular',dict(ctx,passed=False),url)
    assert not sr.enabled(state,'regular',dict(ctx,source_sha256=''),url)
    assert not sr.enabled(state,'regular',ctx,url+'2')
    slug=dispatch.digest_slug('a'*64)
    row.update(slug=slug,experiment_mother_sha256='a'*64)
    assert not sr.enabled(state,slug,ctx,url)
    row.update(spoken_recovery_revision=sr.REVISION)
    assert not sr.discovery_only(state,slug)
    row.update(spoken_discovery_only=True)
    assert sr.discovery_only(state,slug)
    assert not sr.discovery_only(state,'regular')
    assert sr.enabled(state,slug,ctx,url)
    assert not sr.enabled(state,slug,dict(ctx,source_sha256='b'*64),url)
    state['dispatched'].append(row.copy())
    assert not sr.enabled(state,slug,ctx,url)


def test_existing_service_retry_requires_the_actual_receipt():
    from publishing_experiment import digest
    revision=sr.REVISION-1
    sha='f'*64
    slug='ly-spoken-'+digest([revision,sha])[:16]
    row=dict(slug=slug,source_url='origin',experiment_mother_sha256=sha,
             spoken_recovery_revision=revision,spoken_discovery_only=True)
    state=dict(published={'r':{}},dispatched=[row])
    source=dict(passed=True,source_sha256=sha)
    assert sr.enabled(state,slug,source,'origin') and sr.discovery_only(state,slug)
    row.update(spoken_recovery_revision=sr.REVISION)
    assert not sr.enabled(state,slug,source,'origin')
    row['spoken_recovery_revision']=revision
    row['experiment_mother_sha256']='d'*64
    assert not sr.enabled(state,slug,dict(source,source_sha256='d'*64),'origin')


def test_repeated_reference_needs_four_matching_antecedents_and_actions():
    intro='我昨天去了一家玩具公司，'
    tail='他们请我去这个这个企业看看生产线。'
    why='「这个这个企业」重复，未说明是哪家公司'
    obs=approval_case()[-1]
    def verify(q):
        for o in obs:o.update(sv=q,para=q)
        return sr.colloquial([dict(start=40.,end=54.,text=q)],(0,len(q)),
            dict(quote=q,reason=why,sentence_id=0),obs)
    assert not verify(intro+tail.replace('我去','我到另一家'))
    assert not verify(intro+tail.replace('看看','不要看'))
    assert not verify(intro.replace('公司','餐厅')+tail)
    q=intro+tail.replace('请我去','请我')
    assert verify(q)['antecedent']==intro
    obs[0]['para']=q.replace('玩具','模具')
    assert not sr.colloquial([dict(start=40.,end=54.,text=q)],(0,len(q)),
            dict(quote=q,reason=why,sentence_id=0),obs)


def test_topic_resumes_after_parenthetical_only_with_object_and_action():
    q='我之前那个行李箱，朋友去找找东西的时候，大家都看见这个行李箱，我又把它搬运回去。'
    why='「我之前那个行李箱」缺少谓语；「找找东西」存在叠词，疑为「找东西」，涉及「大家都看见这个行李箱」。'
    obs=approval_case()[-1]
    def route(sentence=q,reason=why,alternate=None):
        for o in obs:o.update(sv=sentence,para=sentence)
        if alternate:obs[1]['para']=alternate
        return sr.colloquial([dict(start=40.,end=54.,text=sentence)],(0,len(sentence)),
            dict(quote=sentence,reason=reason,sentence_id=0),obs)
    found=route()
    assert found and found['speech_pattern']=='resumed_topic' and len(found['anchors'])==4
    assert not route(q.replace('这个行李箱','这个电脑'))
    assert not route(q.replace('搬运','卖掉'))
    assert not route(q.replace('搬运','没有运'))
    assert not route(alternate=q.replace('搬运','扔掉'))
    assert not route(alternate=q.replace('大家都看见','大家没看见'))
    assert not route(alternate=q.replace('找找','买买'))
    assert not route(reason=why+'金额有问题')


def test_split_condition_only_supplements_the_same_recording(monkeypatch):
    import source_readback
    issue=dict(sentence_id=0,quote='假如一出错，那就耽误大家了。',
               reason='「假如一出错」的「一」可能是「一旦出错」或「万一出错」的口语省略')
    rows=[dict(start=i*2,end=i*2+2,text=t) for i,t in enumerate(('假如','一','出错，','那就耽误大家了。'))]
    assert sr.condition_terms(issue)
    assert not sr.condition_terms(dict(issue,reason=issue['reason']+'或「没有出错」'))
    original=dict(sha='a'*64,pcm='b'*64,transcript_sha256='c'*64,obs=[])
    def read(src,cues,indices,*args):
        assert indices==[(0,4,True)]
        return dict(original,obs=['extra'])
    monkeypatch.setattr(source_readback,'_observe_windows',read)
    assert sr.joint_windows(None,rows,[issue],None,'a'*64,None,original)==['extra']
    assert not sr.joint_windows(None,rows,[issue],None,'a'*64,None,dict(original,pcm='d'*64))
    assert original['obs']==[]


def test_speaker_alternatives_must_remain_audible_and_undecided():
    q='我记得是城东还是城西的那家餐馆。'
    why='「城东还是城西」是本人不确定，不影响整体论述。'
    issue=dict(quote=q,reason=why,sentence_id=0)
    rows=[dict(start=40.,end=54.,text=q)]
    obs=approval_case()[-1]
    for row in obs:
        row.update(sv=q,para=q)
    def route(reason=why):
        return sr.colloquial(rows,(0,len(q)),dict(issue,reason=reason),obs)
    assert route()['speech_pattern']=='explicit_alternatives'
    assert not route(why+'可能识别成另一个地名')
    assert not route(why.replace('不影响整体论述','影响事实归属'))
    obs[1]['sv']='我记得是城东的那家餐馆。'
    assert not route()


def test_use_full_sentence_when_display_cue_splits_word():
    rows=[dict(start=n*2,end=n*2+2,text=t) for n,t in enumerate(
        ('我们当时在看股票。','记得一个板块，','不少股票当时吵得很厉','害。','当时市场在炒作。'))]
    assert sr.spelling_window(rows,2)==(1,4)
    rows[3]['end']=45
    assert sr.spelling_window(rows,2)==(2,4)
    rows[3].update(end=8,text='害。后来如何？')
    assert sr.spelling_window(rows,2)==(2,4)


def test_other_occurrence_in_padding_cannot_authorize_change():
    c,p=market()
    p['obs'][0]['sv']='每周K线涨跌'
    assert not sr.propose_spelling(c,list(sr.spellings(c)),p,'c'*64)[1]


@pytest.mark.parametrize('reason',['accepted','failed_source','stale','published','withdrawn','paused','rights','not_final'])
def test_no_historical_bypass(reason):
    state,row,parent=receipt()
    if reason=='accepted':parent['production_failure_summary']['accepted']=1
    if reason=='failed_source':parent['failure_stage']='source-quality'
    if reason=='stale':row['latest_run']=15
    if reason=='published':state['published']['old']={}
    if reason=='withdrawn':parent['production_failure_summary']['source_context']['passed']=False
    if reason=='paused':parent['publication_quarantined']=True
    if reason=='rights':parent['no_reprint']=True
    if reason=='not_final':parent['failed']=False
    with pytest.raises(ValueError):dispatch.original(state,row,[],set())


@pytest.mark.parametrize('blocked', ['none','published','hold','newer','same_range','retryable',
                                     'digest','prior','expired','stock','used','held_sibling'])
def test_daily_recovery_uses_bound_fresh_zero_delivery(monkeypatch,blocked):
    import produce_cn as producer
    state,row,parent=receipt()
    now=1798792000
    parent.update(ts=now-3700)
    cues=[dict(start=i*9,end=i*9+8,text=s) for i,s in enumerate([
        '那年有三位客户到了重庆。','我们接待了他们。','他们看完了公司生产的全部产品。'])]
    monkeypatch.setattr(editorial,'MIN_SECONDS',20)
    candidates=sr.continuous_candidates(cues,[])
    assert len(candidates)==1 and candidates[0][0]['selection_method']=='continuous_experience_v1'
    batch=dict(source_context=parent['production_failure_summary']['source_context'],
               accepted=0,rejected=[dict(category='asr_transcript')],
               experiment_production=dict(requested='field-story-v1'))
    report=dict(batch_report=batch,cues=cues,story_selection=dict(candidates=[],
                transcript_sha256=dispatch.fc.experiment.digest(cues)))
    stock=dict(artifacts=[])
    monkeypatch.setattr(dispatch.archive,'catalog',lambda:([],set()))
    monkeypatch.setattr(producer,'story_selection_inputs',
        lambda c,ps,*a: ([] if blocked=='used' else ps,[]))
    if blocked=='published':state['published']['old']={}
    if blocked=='hold':parent['source_check_retry_after']=now
    if blocked=='newer':parent['production_dispatch_run_id']=12
    if blocked=='same_range':report['story_selection']['candidates']=[candidates[0][0]]
    if blocked=='retryable':batch['retryable']=True
    if blocked=='digest':report['story_selection']['transcript_sha256']='wrong'
    if blocked=='prior':state['dispatched'].append(dict(slug=dispatch.digest_slug('a'*64)))
    if blocked=='expired':parent['ts']=now-29*86400
    if blocked=='stock':stock['artifacts']=[dict(parts=[dict(status='verified',source_sha256='a'*64)])]
    if blocked=='held_sibling':state['dispatched'].append(dict(parent,slug='other',uploading=True))
    items=list(dispatch.automatic_candidates(state,stock,now,fetch=lambda *_:report))
    assert len(items)==int(blocked=='none')
    if items:
        assert items[0]==dict(row,original_run=11,objections=1,discovery_only=True)


def test_guarded_automatic_batch_has_no_direct_upload(monkeypatch):
    calls=[]
    monkeypatch.setenv('GITHUB_REPOSITORY',dispatch.fc.REPO)
    monkeypatch.setenv('GITHUB_REF','refs/heads/main')
    monkeypatch.setenv('GITHUB_EVENT_NAME','schedule')
    monkeypatch.setenv('METERED_BACKGROUND','false')
    snap=({}, {}, [], {}, 1)
    monkeypatch.setattr(dispatch.archive,'snapshot',lambda:snap)
    monkeypatch.setattr(dispatch,'automatic_candidates',lambda *a:iter([1,2,3]))
    monkeypatch.setattr(dispatch,'evidence',lambda x:x)
    monkeypatch.setattr(dispatch.fc,'run_with_lease',lambda kind,fn:fn() if kind=='dispatch' else pytest.fail(kind))
    def admit(plan,automatic_sent):
        calls.append(plan)
        automatic_sent.extend(plan)
    monkeypatch.setattr(dispatch,'admit',admit)
    assert dispatch.automatic(snap,2)==[1] and calls==[[1]]
    monkeypatch.setenv('GITHUB_EVENT_NAME','pull_request')
    assert dispatch.automatic(snap,2)==[] and calls==[[1]]
