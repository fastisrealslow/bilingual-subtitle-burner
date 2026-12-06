"""Production regressions: partial classifier errors, false green and missing alerts."""
import json
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'linyuan')]
import publishing_experiment as E
import production_status as S


def fixture():
    cues=[dict(start=i*60,end=i*60+50,text='我当年买了这家公司。后来我去看过它的产品。我就一直拿着。') for i in range(3)]
    return cues,[dict(start=i,end=i) for i in range(3)]


def verdict(detail=1,kind='personal_story'):
    return dict(kind=kind,subject_sentence=0,event_sentence=0,detail_sentence=detail)


def test_one_bad_neighbour_does_not_discard_a_valid_story_or_repeat_its_request(tmp_path):
    cues,picks=fixture();calls=[]
    def call(prompt,schema):
        calls.append(prompt)
        if len(calls)==1:return dict(candidate_0=verdict(),candidate_1=verdict(0))
        assert set(schema['properties'])=={'candidate_0'}
        assert 'A repeated claim' in prompt
        return dict(candidate_0=verdict(2))
    result=E.choose_stories(cues,picks[:2],call,tmp_path/'selection.json')
    assert len(calls)==2 and len(result['selected'])==2 and not result['unresolved']
    assert result['selected'][0]['start']==0 and result['selected'][1]['start']==1
    assert json.loads((tmp_path/'selection.json').read_text())==result


@pytest.mark.parametrize('bad',[None,verdict(0),verdict(99),{**verdict(),'kind':'invented'}])
def test_unresolved_candidate_is_not_approved_but_valid_sibling_survives(tmp_path,bad):
    cues,picks=fixture();calls=[]
    def call(prompt,schema):
        calls.append(prompt)
        return dict(candidate_0=verdict(),candidate_1=bad) if len(calls)==1 else dict(candidate_0=bad)
    r=E.choose_stories(cues,picks[:2],call,tmp_path/'selection.json')
    assert len(r['selected'])==1 and r['selected'][0]['start']==0
    assert r['retryable'] and r['unresolved'][0]['index']==1


def test_transport_timeout_is_saved_and_other_batches_are_still_examined(tmp_path):
    cues,picks=fixture();calls=[]
    def call(prompt,schema):
        calls.append(prompt)
        if len(calls)<=2:raise RuntimeError('model timed out')
        return dict(candidate_0=verdict())
    r=E.choose_stories(cues,picks,call,tmp_path/'selection.json')
    assert len(r['selected'])==1 and r['selected'][0]['start']==2
    assert len(r['unresolved'])==2 and r['calls'][0]['error']=='model timed out'


def test_generic_skip_is_not_retried_or_invented_as_experiment(tmp_path):
    cues,picks=fixture();calls=[]
    def call(prompt,schema):
        calls.append(prompt);return {k:verdict(kind='skip') for k in schema['properties']}
    r=E.choose_stories(cues,picks[:2],call,tmp_path/'selection.json')
    assert not r['selected'] and not r['unresolved'] and len(calls)==1
    result=E.production_result(E.TREATMENT,[dict(title='normal')],r)
    assert result['fallback'] and not result['experiment_complete'] and result['experiment_accepted']==0


def test_actual_receipts_not_requested_profile_define_experiment_health():
    now=1792418400;parts=[]
    for day in ('2026-10-18','2026-10-19'):
        for hour in E.HOURS:
            plan=E.assignment(now,day+f' {hour:02d}')
            parts.append(dict(status='published',bvid=day+str(hour),publishing_experiment={
                **plan,'actual':E.BASELINE,'compliant':plan['planned']==E.BASELINE}))
    state=dict(published={'mother':dict(parts=parts)})
    r=E.operational_status(state,dict(portrait=0,landscape=0),now)
    assert r['status']=='needs_attention' and r['consecutive_fallbacks']==4
    assert r['actual_treatment_published']==r['valid_comparison_days']==0
    assert [d['fallback'] for d in r['daily']]==[2,2]
    assert E.operational_status(state,None,now)['alert']=='unknown_stock'


def test_status_never_calls_baseline_stock_a_successful_experiment(monkeypatch):
    now=1792418400;e=dict(slug='mother',editorial_profile=E.TREATMENT,ts=now-60)
    inv=dict(updated_at=now,quality_gate_version=S.fc.QUALITY_GATE_VERSION,
        editorial_policy_version=S.fc.editorial.VERSION,artifacts=[dict(slug='mother',parts=[
            dict(index=0,status='verified',editorial_profile=E.BASELINE,render_mode='direct')])])
    monkeypatch.setattr(S.fc,'inventory_publication_error',lambda *a:None)
    status,detail=S.classify(e,dict(dispatched=[e],published={}),inv,{},now)
    assert status=='experiment_fallback' and '不计入实验库存' in detail


@pytest.mark.parametrize('ready',[dict(portrait=0,landscape=3),dict(portrait=3,landscape=1)])
def test_experiment_health_requires_stock_for_both_experimental_layouts(ready):
    now=E.datetime(2026,10,20,12,tzinfo=E.CST).timestamp()
    result=E.operational_status({},ready,now)
    assert result['status']=='needs_attention'
    assert result['alert']=='insufficient_treatment_by_layout'
    assert E.operational_status({},dict(portrait=2,landscape=2),now)['status']=='ready'
    assert E.operational_status({},dict(portrait=0,landscape=4),now)['status']=='ready'


def test_repaired_selector_can_retry_a_completed_old_fallback_once(monkeypatch):
    F=S.fc;now=1792418400
    monkeypatch.setattr(F.time,'time',lambda:now)
    monkeypatch.setattr(F,'source_inventory',lambda *a:dict(inventory_fresh=True))
    monkeypatch.setattr(F,'inventory_record_current',lambda *a:True)
    monkeypatch.setattr(F,'inventory_publication_error',lambda *a:None)
    mother=dict(slug='mother',source_url='https://www.bilibili.com/video/BVtest')
    old=dict(slug='old',source_url=mother['source_url'],experiment_parent_slug='mother',editorial_profile=E.TREATMENT)
    part=dict(index=0,status='verified',source_sha256='a'*64,editorial_profile=E.BASELINE)
    records=[dict(slug=e['slug'],run_id=123,parts=[deepcopy(part)]) for e in (mother,old)]
    state=dict(dispatched=[mother,old]);inv=dict(artifacts=records)
    item=dict(page_url=mother['source_url'],extra=dict(duration=1800))
    assert len(list(F.experiment_reuse_candidates(state,inv,[item])))==1
    old['experiment_selection_revision']=E.SELECTION_REVISION
    assert not list(F.experiment_reuse_candidates(state,inv,[item]))


def test_independent_delivery_gate_rejects_baseline_and_changed_actual_bytes(tmp_path):
    import importlib.util,hashlib
    root=Path(__file__).resolve().parents[1]
    spec=importlib.util.spec_from_file_location('story_delivery',root/'scripts/verify_linyuan_story_delivery.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    import test_linyuan_publishing_experiment as fixtures
    meta,_,_=fixtures.treatment()
    video=b'actual-video-test';cover=b'actual-cover-test'
    meta.update(final='final.mp4',cover='cover.jpg')
    meta['fingerprints']['sha256']=hashlib.sha256(video).hexdigest()
    meta['cover_proof']['sha256']=hashlib.sha256(cover).hexdigest()
    meta['experiment_proof'].update(video_sha256=meta['fingerprints']['sha256'],cover_sha256=meta['cover_proof']['sha256'])
    (tmp_path/'final.mp4').write_bytes(video);(tmp_path/'cover.jpg').write_bytes(cover)
    (tmp_path/'meta.json').write_text(json.dumps(meta))
    assert module.verify(tmp_path)['experiment_complete']
    (tmp_path/'cover.jpg').write_bytes(b'changed')
    with pytest.raises(ValueError,match='bytes'):module.verify(tmp_path)
    meta['editorial_profile']=E.BASELINE;(tmp_path/'meta.json').write_text(json.dumps(meta))
    with pytest.raises(ValueError,match='NOT experiment success'):module.verify(tmp_path)


def test_scene_cover_finds_real_pixels_between_measured_source_banners():
    from live_tracking import scene_cover_crop
    face=(818,401,273,403);marks=[(0,0,1,.25),(0,.89,1,1)]
    x,y,w,h=scene_cover_crop(face,1920,1080,marks)
    assert w>=960 and h>=540 and 1.6<=w/h<=1.95
    assert y>=1080*.25 and y+h<=1080*.89
    assert x<=818 and x+w>=818+273 and y<=401 and y+h>=804
    # Do not turn a low-resolution / portrait source into a fake clean scene.
    for width,height in [(800,450),(1080,1920)]:
        with pytest.raises(ValueError):scene_cover_crop(face,width,height,[])
    with pytest.raises(ValueError):scene_cover_crop(face,1920,1080,[(0,.3,1,.8)])


def test_long_guest_answer_is_selectable_without_truncating_its_context():
    # Production had one 178-character answer, excluded by a 140-char quote
    # ceiling, leaving only the host question and 嗯好呀 selectable.
    first='我当时听人讲过腾讯，后来没有买。'
    rest='后来又有人跟我介绍产品，我听过以后仍然没有买，'
    long=first+rest*9+'所以这些机会都是存在。'
    cues=[dict(text='有没有哪次看走眼？'),dict(text=long),dict(text='嗯，好呀。')]
    rows=E._selection_rows(cues,[dict(start=0,end=2)])
    assert rows[0]['text']==''.join(c['text'] for c in cues)
    assert ''.join(s['text'] for s in rows[0]['sentences'])==rows[0]['text']
    assert any('腾讯' in s['text'] and len(s['text'])<=140 for s in rows[0]['sentences'])
    assert any('仍然没有买' in s['text'] and len(s['text'])<=140 for s in rows[0]['sentences'])
    response=dict(choices=[dict(index=0,kind='personal_story',subject_quote='腾讯',
        event_quote=first,detail_quote='嗯，好呀。')])
    with pytest.raises(ValueError,match='filler'):E.validate_choices(cues,[dict(start=0,end=2)],response)


def test_preview_identity_requires_explicit_readonly_bundle_mode(tmp_path):
    from compact_delivery import compact
    with pytest.raises(ValueError,match='slug'):compact(tmp_path,'preview-123',validate=lambda *a:None)
    with pytest.raises(ValueError,match='slug'):compact(tmp_path,'ly-production',validate=lambda *a:None,preview_only=True)


def test_old_filler_proof_cannot_become_an_actual_experiment_again():
    import test_linyuan_publishing_experiment as fixtures
    meta,_,_=fixtures.treatment()
    meta['experiment_proof']['selection']['detail_quote']='嗯，好呀。'
    assert E.proof_error(meta) and E.actual_profile(meta)==E.BASELINE


def test_real_asr_display_boundaries_do_not_truncate_story_reasons_or_approve_questions():
    fixture=json.loads((Path(__file__).parent/'fixtures/linyuan_888_source_selection.json').read_text())
    cues=fixture['cues'];picks=[dict(start=76,end=87)]
    row=E._selection_rows(cues,picks)[0]
    quotes={s['id']:s['text'] for s in row['sentences']}
    assert '因为中国人那时候的收入它达到了一定的水平，就是要爆发的前期。' in quotes.values()
    assert '我们当时提出了一个理论是消费升级啊，就投消费升级。' in quotes.values()
    assert '因为中国人那时候的收入它达到了一定的' not in quotes.values()
    _,schema=E.selection_request(cues,picks)
    allowed=schema['properties']['candidate_0']['properties']
    for role in ('event_sentence','detail_sentence'):
        assert all('？' not in quotes[i] for i in allowed[role]['enum'])
    host=next(i for i,q in quotes.items() if '为什么会选择投资茅台？' in q)
    answer=next(i for i,q in quotes.items() if '就投消费升级。' in q)
    with pytest.raises(ValueError,match='question'):
        E.validate_choices(cues,picks,dict(candidate_0=dict(kind='company_case',
            subject_sentence=host,event_sentence=host,detail_sentence=answer)))


def test_host_question_is_not_an_actual_experimental_event_proof():
    import test_linyuan_publishing_experiment as fixtures
    meta,_,_=fixtures.treatment()
    meta['experiment_proof']['selection']['event_quote']='您当时为什么投资这家公司？'
    assert E.proof_error(meta) and E.actual_profile(meta)==E.BASELINE


@pytest.mark.parametrize('label',['ETF','etf','Etf'])
def test_generic_etf_rules_are_not_a_named_company_case(label):
    cues=[dict(text=f'一般的{label}是跟踪指数。企业不行了，它就给你剔除。成份股会随时调整。')]
    row=dict(index=0,kind='company_case',subject_quote=f'一般的{label}是跟踪指数。',
        event_quote='企业不行了，它就给你剔除。',detail_quote='成份股会随时调整。')
    with pytest.raises(ValueError,match='Named company'):
        E.validate_choices(cues,[dict(start=0,end=0)],dict(choices=[row]))
    import test_linyuan_publishing_experiment as fixtures
    meta,_,_=fixtures.treatment()
    meta['experiment_proof']['selection'].update(row)
    assert E.proof_error(meta) and E.actual_profile(meta)==E.BASELINE


@pytest.mark.parametrize('name',['可口可乐','NVIDIA'])
def test_literal_company_names_are_not_rejected_for_non_noun_dictionary_tags(name):
    selection=dict(index=0,kind='company_case',subject_quote='我当时买了'+name+'。',
        event_quote='我当时买了'+name+'。',detail_quote='后来我去看过它的产品。')
    cues=[dict(text=selection['event_quote']+selection['detail_quote'])]
    result=E.validate_choices(cues,[dict(start=0,end=0)],dict(choices=[selection]))
    assert name in E.title_focus(result[0]['story_selection'])['subjects']


def test_all_complete_candidates_are_examined_not_just_the_first_twelve(tmp_path):
    cues=[dict(text='我当年买了这家公司。后来我去看过它的产品。我就一直拿着。') for _ in range(23)]
    candidates=[dict(start=i,end=i) for i in range(len(cues))];calls=[]
    def call(prompt,schema):
        calls.append(prompt)
        assert len(schema['properties'])<=2
        return {k:verdict() for k in schema['properties']}
    report=E.choose_stories(cues,candidates,call,tmp_path/'all.json')
    assert len(calls)==12 and report['candidate_count']==report['eligible_candidates']==23
    assert report['selection_completed'] and not report['unresolved']
    assert [r['start'] for r in report['selected']]==list(range(23))
    assert report['calls'][-1]['indices']==[22]


def test_budget_exhaustion_retains_every_unexamined_candidate(monkeypatch,tmp_path):
    cues=[dict(text='我当年买了这家公司。后来我去看过它的产品。我就一直拿着。') for _ in range(23)]
    candidates=[dict(start=i,end=i) for i in range(23)];elapsed=[0]
    monkeypatch.setattr(E.time,'monotonic',lambda:elapsed[0])
    def call(prompt,schema):
        elapsed[0]+=1
        return {k:verdict() for k in schema['properties']}
    report=E.choose_stories(cues,candidates,call,tmp_path/'budget.json',budget_sec=1)
    assert len(report['selected'])==2 and len(report['unresolved'])==21
    assert {r['index'] for r in report['unresolved']}==set(range(2,23))
    assert not report['selection_completed'] and report['retryable']


def test_oversized_answer_is_unreviewed_not_a_negative_verdict(tmp_path):
    cues=[dict(text='这是完整原话，不应截断。'*240)]
    report=E.choose_stories(cues,[dict(start=0,end=0)],lambda *a:pytest.fail('oversized answer sent'),tmp_path/'long.json')
    assert report['unresolved'][0]['error']=='complete_answer_exceeds_context_limit'
    assert not report['selection_completed'] and not report['rejected']


def test_rejected_experiment_metadata_does_not_count_as_a_verified_delivery(monkeypatch):
    import test_linyuan_publishing_experiment as fixtures
    F=S.fc;now=1792418400
    monkeypatch.setattr(F.time,'time',lambda:now)
    monkeypatch.setattr(F,'source_inventory',lambda *a:dict(inventory_fresh=True))
    monkeypatch.setattr(F,'inventory_record_current',lambda *a:True)
    monkeypatch.setattr(F,'inventory_publication_error',lambda *a:None)
    mother=dict(slug='mother',source_url='https://www.bilibili.com/video/BVtest')
    old=dict(slug='old',source_url=mother['source_url'],experiment_parent_slug='mother',failed=True)
    meta,_,_=fixtures.treatment();meta.update(index=0,status='rejected')
    parent=dict(index=0,status='verified',source_sha256=meta['source_sha256'],editorial_profile=E.BASELINE)
    inv=dict(artifacts=[dict(slug='mother',run_id=123,parts=[parent]),dict(slug='old',run_id=456,parts=[meta])])
    state=dict(dispatched=[mother,old]);items=[dict(page_url=mother['source_url'],extra=dict(duration=1800))]
    assert len(list(F.experiment_reuse_candidates(state,inv,items)))==1
    meta['status']='verified'
    assert not list(F.experiment_reuse_candidates(state,inv,items))


def test_single_natural_sentence_can_contain_a_real_event_and_a_distinct_reason():
    cues=[dict(text='你当年为什么买茅台？我买了茅台，因为消费升级。嗯，好呀。')]
    candidates=[dict(start=0,end=0)]
    row=E._selection_rows(cues,candidates)[0];units={s['text']:s['id'] for s in row['sentences']}
    assert ''.join(s['text'] for s in row['sentences'])==cues[0]['text']
    choice=dict(kind='company_case',subject_sentence=units['我买了茅台，'],
        event_sentence=units['我买了茅台，'],detail_sentence=units['因为消费升级。'])
    selected=E.validate_choices(cues,candidates,dict(candidate_0=choice))
    assert selected[0]['story_selection']['detail_quote']=='因为消费升级。'


def test_consumed_delivery_does_not_hide_unpublished_answers_in_verified_long_mother(monkeypatch):
    F=S.fc
    monkeypatch.setattr(F.time,'time',lambda:1792418400)
    monkeypatch.setattr(F,'source_inventory',lambda *a:dict(inventory_fresh=True))
    entry=dict(slug='consumed',source_url='https://www.bilibili.com/video/BVtest',published_parts=1)
    receipt=dict(status='published',bvid='BVreceipt',source_sha256='a'*64,
                 source_segments=[dict(start=200,end=240)])
    state=dict(dispatched=[entry],published=dict(consumed=dict(parts=[receipt])))
    item=dict(url=entry['source_url'],extra=dict(duration=1800))
    rows=list(F.experiment_reuse_candidates(state,dict(artifacts=[]),[item]))
    assert len(rows)==1 and rows[0][0]['source_sha256']=='a'*64
    assert rows[0][1]==dict(run_id=None,provenance='published_source_sha256',historical_mother=True)
    # New attempts stay bounded by both source URL and exact actual mother hash.
    state['dispatched'].append(dict(slug='attempt',source_url=entry['source_url'],
        experiment_parent_slug='consumed',experiment_mother_sha256='a'*64,
        experiment_selection_revision=E.SELECTION_REVISION,failed=True))
    assert not list(F.experiment_reuse_candidates(state,dict(artifacts=[]),[item]))


@pytest.mark.parametrize('bad',['no_receipt','unknown_hash','short','restricted','competitor','reference','paused'])
def test_historical_mother_reuse_keeps_provenance_and_source_guards(monkeypatch,bad):
    F=S.fc
    monkeypatch.setattr(F.time,'time',lambda:1792418400)
    monkeypatch.setattr(F,'source_inventory',lambda *a:dict(inventory_fresh=True))
    entry=dict(slug='consumed',source_url='https://www.bilibili.com/video/BVtest',published_parts=1)
    receipt=dict(status='published',bvid='BVreceipt',source_sha256='a'*64,source_segments=[dict(start=0,end=40)])
    state=dict(dispatched=[entry],published=dict(consumed=dict(parts=[receipt])))
    item=dict(url=entry['source_url'],extra=dict(duration=1800))
    if bad=='no_receipt':receipt['status']='uploading'
    if bad=='unknown_hash':receipt.pop('source_sha256')
    if bad=='short':item['extra']['duration']=1199
    if bad=='restricted':item['extra']['no_reprint']=1
    if bad=='competitor':item['author']='园园滚雪球'
    if bad=='reference':item['extra']['source_role']='reference'
    if bad=='paused':monkeypatch.setattr(F,'REVIEW_PAUSED_SLUGS',{'consumed'})
    assert not list(F.experiment_reuse_candidates(state,dict(artifacts=[]),[item]))


def test_archived_ordinary_delivery_has_no_story_credit(tmp_path):
    import hashlib
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location('story_delivery', root / 'scripts/verify_linyuan_story_delivery.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    archive = tmp_path / '_publish_ready'
    archive.mkdir()

    def sha(data):
        return hashlib.sha256(data).hexdigest()

    video, cover = b'video', b'cover'
    meta = dict(slug=tmp_path.name, editorial_profile=E.BASELINE, final='final.mp4',
                cover='cover.jpg', fingerprints={'sha256': sha(video)}, cover_proof={'sha256': sha(cover)})
    data = json.dumps(meta).encode()
    (tmp_path / 'meta.json').write_bytes(data)
    (archive / 'meta.json').write_bytes(data)
    (archive / 'final.mp4').write_bytes(video)
    (archive / 'cover.jpg').write_bytes(cover)
    report_path = tmp_path / 'compact-report.json'
    report = dict(slug=tmp_path.name, parts=1, files={'meta.json': sha(data)},
                  preview_only=False, full_validation_passed=True)
    report_path.write_text(json.dumps(report))

    result = module.verify(tmp_path, allow_archived_ordinary=True)
    assert not result['experiment_complete'] and not result['accepted']
    assert result['ordinary_count'] == 1 and result['outcome'] == 'ordinary_archived'

    report_path.write_text(json.dumps({**report, 'preview_only': True}))
    with pytest.raises(ValueError, match='independently verified'):
        module.verify(tmp_path, allow_archived_ordinary=True)

    report_path.write_text(json.dumps(report))
    (archive / 'final.mp4').write_bytes(b'replaced')
    with pytest.raises(ValueError, match='bytes'):
        module.verify(tmp_path, allow_archived_ordinary=True)
