from copy import deepcopy
import hashlib
from types import SimpleNamespace
import pytest
from test_linyuan_publishing_experiment import F, E, treatment
from test_linyuan_required_treatment_slots import stamp, control, payload
from test_dialogue_receipts import dialogue, DAY
import dialogue_policy as D
import clip_index
import navigation_plan as nav
import post_navigation as post


def slot(hour):
    return stamp(f'{hour}:05:00', DAY)


def fixtures(monkeypatch, names):
    now = slot(21)
    monkeypatch.setattr(F.time, 'time', lambda: now)
    monkeypatch.setattr(F, 'automatic_cover_policy_current', lambda *a: True)
    monkeypatch.setattr(F, 'inventory_publication_error', lambda *a: None)
    state = dict(dispatched=[], published={}, daily_publish=dict(date=DAY, count=3, published_hours=[10,14,16]))
    records = []
    for index, name in enumerate(names):
        sha = hashlib.sha256(name.encode()).hexdigest()
        part = (treatment()[0] if name=='story' else control() if name=='ordinary' else dialogue(name=='dual'))
        part.update(sha256=sha, fingerprints=dict(sha256=sha), status='verified', index=0,
                    segments=[dict(start=index*100,end=index*100+40)])
        if part.get('experiment_proof'):
            part['experiment_proof']['video_sha256']=sha
        part.setdefault('title','林园：测试')
        part.setdefault('resolution',dict(width=1080,height=1920))
        state['dispatched'].append(dict(slug=name,source_url='https://example.test/'+name))
        records.append(dict(slug=name,artifact_id=index+1,parts=[part]))
    return state, payload(records, now)


def test_evening_first_choice_baseline_reserved_and_original_slot_preserved(monkeypatch):
    st, stock = fixtures(monkeypatch, ['ordinary','story','dialogue'])
    snapshot = deepcopy(stock)
    req = F.inventory_catchup_request(st,stock)
    assert req['batch_slug']=='dialogue' and req['makeup_slot']==DAY+' 21'
    assert req['expected_sha256']==stock['artifacts'][2]['parts'][0]['sha256']
    assert F.source_inventory(st,stock)['dialogue_only_ready']==1
    assert F.inventory_catchup_request(st,stock,only_slot=DAY+' 14') is None
    for count,name in ((2,'story'),(1,None)):
        req = F.inventory_catchup_request(st,dict(stock, artifacts=stock['artifacts'][:count]))
        assert (req or {}).get('batch_slug')==name
    assert stock == snapshot


def test_only_dialogue_does_not_wait_for_story_and_dual_counted_once(monkeypatch):
    st, stock = fixtures(monkeypatch, ['dialogue'])
    assert F.inventory_catchup_request(st,stock)['batch_slug']=='dialogue'
    assert not F.content_fits_slot(dialogue(),{},slot(14))
    assert not F.content_fits_slot(dialogue(),{},stamp('21:05:00','2026-12-26'))
    st, stock = fixtures(monkeypatch, ['story','dual'])
    counts=F.source_inventory(st,stock)
    assert counts['dialogue_ready']==1 and counts['dialogue_only_ready']==0
    assert counts['daily_mix_usable']==2 and counts['experiment_ready']['landscape']==2
    assert F.inventory_catchup_request(st,stock)['batch_slug']=='dual'
    st['daily_publish'].update(count=2,published_hours=[10,16])
    assert F.inventory_catchup_request(st,stock)['batch_slug']=='story'


def test_control_and_sunday_preserved():
    full = dict(control(),content_type='full_interview')
    assert F.content_fits_slot(full,{},slot(16))
    assert not F.content_fits_slot(full,{},slot(21))
    assert not F.content_fits_slot(dict(dialogue(),render_mode='audio_card'),{},slot(21))
    assert not F.content_fits_slot(control(),{},slot(21))
    plan = E.production_assignment(slot(10))
    assert D.rank(control(),plan) < D.rank(dialogue(),plan)
    for hour in (14,21):
        row = D.for_slot(dialogue(True), E.production_assignment(slot(hour)))
        assert (row.get('column')==D.COLUMN) == (hour==21)
        assert E.actual_profile(row)==E.TREATMENT


@pytest.mark.parametrize('bad', [dict(answer_sec=False),dict(answer_sec=39),dict(answer_sec=float('nan')),
                                  dict(version=True),dict(source_sha256='b'*64)])
def test_no_eligibility_from_forged_or_damaged_marker(bad):
    meta=dialogue()
    meta['field_dialogue'].update(bad)
    assert not D.eligible(meta)
    assert not F.content_fits_slot(meta,{},slot(21))


def test_same_batch_and_rejected_auto_reselection(monkeypatch):
    st, stock = fixtures(monkeypatch, ['story','dialogue'])
    parts=[dict(r['parts'][0],index=i) for i,r in enumerate(stock['artifacts'])]
    record=[dict(slug='pair',artifact_id=42,parts=parts)]
    entry=dict(slug='pair')
    assert F.inventory_part_index(entry,42,record,{},slot(14))==0
    assert F.inventory_part_index(entry,42,record,{},slot(21))==1
    req=F.inventory_catchup_request(st,stock)
    monkeypatch.setattr(F,'load_state',lambda:st)
    monkeypatch.setattr(F,'gh',lambda *a,**kw:F.json.dumps(stock))
    calls=[]
    monkeypatch.setattr(F,'publish_handler',lambda e,c:calls.append(e) or {'published':0})
    F._continue_after_rejection(req,None,'dialogue',{'published':0})
    assert calls.pop()['expected_sha256']==req['expected_sha256']
    F._continue_after_rejection(dict(req,_auto_slot=F._AUTO_SLOT),None,'dialogue',{'published':0})
    replacement=calls.pop()
    assert replacement['batch_slug']=='story' and replacement['makeup_slot']==req['makeup_slot']
    assert replacement['expected_sha256']!=req['expected_sha256']


def test_archival_question_is_bound_to_original_subtitles_and_render(tmp_path):
    part=treatment()[0]
    q=['请问您怎么看公司？','是买入还是持有呢？','谢谢','我当年买了这家公司，我看过它的产品，后来一直拿着，一直到今天我还一直在关注它。']
    from test_linyuan_clip_index import cue
    ass=''.join(cue(i*4,i*4+4,s) for i,s in enumerate(q))
    p=tmp_path/'test.ass'
    p.write_text(ass)
    part.update(segments=[dict(start=200,end=240)],speaker='林园',subtitle_files=[p.name],
                subtitle_text_sha256=F.editorial.text_digest(''.join(q)))
    original=deepcopy(part)
    proof=D.inspect(part,tmp_path)
    assert part==original and proof['field_dialogue']['answer_sec']==12
    assert D.inspect(dict(original,dialogue_review_version=1),tmp_path)=={}
    assert D.opening([(0,3,'别人问我您怎么看公司？'),(4,39,q[-1])],40) is None
    part.update(proof)
    assert D.eligible(part)
    text, marks=clip_index.build('原简介',part['title'],part,tmp_path)
    assert marks[0]['content']=='现场提问' and marks[1]['from']==12
    assert '00:12' in text
    assert not D.eligible(dict(part,subtitle_text_sha256='d'*64))
    p.write_text(ass.replace('公司','行业'))
    assert D.inspect(original,tmp_path)=={}
    assert D.opening([(0,2,'为什么呢？'),(3,34,q[-1])],40) is None
    assert D.inspect(dict(original,editorial_profile='baseline'),tmp_path)=={}


def test_links_and_pin_reuse_managed_story_season(monkeypatch):
    from test_linyuan_navigation import setup, A, B, C, TITLE, START, MARKS
    state, reg, videos=setup()
    binding=next(iter(reg['collections'].values()))
    binding.update(source_url=nav.THEME_SOURCE+'field-story',slug='theme-field-story')
    reg['collections']={hashlib.sha256(binding['source_url'].encode()).hexdigest()[:20]:binding}
    state['published']['old']['parts'][0]['column']=D.COLUMN
    desc, plan=nav.prepare(START,TITLE,dialogue(),MARKS,state,lambda:reg,videos.get)
    assert plan['theme']=='field-story' and '现场对话' in desc and nav.url(A) in desc and nav.url(B) in desc
    assert plan['targets'][0]['bvid']==A
    part=dict(dialogue(),bvid=C,title=TITLE,ts=800,status='published',navigation=plan)
    videos[C]=dict(videos[B],bvid=C,pubdate=800,title=TITLE,duration=40,desc=desc)
    monkeypatch.setattr(post.new_episode,'ensure',lambda *a,**kw:dict(status='verified'))
    messages=[]
    monkeypatch.setattr(post.linked_pin,'ensure',lambda c,v,m,**kw:messages.append(m) or dict(status='preview'))
    row=post.connect(SimpleNamespace(video=videos.get),state,part,reg,apply=False,persist=None)
    assert row['target']==A and nav.url(A) in messages[0] and '现场对话' in messages[0]


def test_cost_rollup_credits_only_valid_dialogue_receipts():
    from test_dialogue_receipts import published, NOW
    from fc.cost_monitor import delivery_metrics
    st=published(dialogue())
    def count():
        return delivery_metrics(st,start_ms=0,end_ms=NOW.timestamp()*1000,
            experiment_id=E.EXPERIMENT_ID,experiment_version=E.VERSION,
            delivery_policy_id=E.DELIVERY_POLICY_ID,
            delivery_policy_version=E.DELIVERY_POLICY_VERSION)['actual_treatment_receipts']
    assert count()==2
    st['published']['batch']['parts'][-1]['publishing_experiment']['actual_column']=E.TREATMENT
    assert count()==1


def test_auto_retry_can_select_same_batch_sibling_once(monkeypatch):
    st, stock = fixtures(monkeypatch, ['story','dialogue'])
    parts=[dict(r['parts'][0],index=i) for i,r in enumerate(stock['artifacts'])]
    stock['artifacts']=[dict(slug='story',artifact_id=42,parts=parts)]
    req=F.inventory_catchup_request(st,stock)
    assert req['expected_sha256']==parts[1]['sha256']
    monkeypatch.setattr(F,'load_state',lambda:st)
    monkeypatch.setattr(F,'gh',lambda *a,**kw:F.json.dumps(stock))
    calls=[]
    monkeypatch.setattr(F,'publish_handler',lambda e,c:calls.append(e) or {'published':0})
    for event in [req,dict(_timer_slot=req['makeup_slot'], _timer_sha=parts[1]['sha256'])]:
        F._continue_after_rejection(dict(event,_auto_slot=F._AUTO_SLOT),None,'story',{'published':0})
        new=calls.pop()
        assert new['expected_sha256']==parts[0]['sha256'] and new['batch_slug']=='story'
        F._continue_after_rejection(new,None,'story',{'published':0})
        assert not calls


def test_published_batch_never_blocks_story_fallback(monkeypatch):
    st, stock = fixtures(monkeypatch, ['story','dialogue'])
    st['published']['dialogue']=dict(parts_total=1,parts=[dict(bvid='BV1234567890')])
    assert F.inventory_catchup_request(st,stock)['batch_slug']=='story'


def test_same_footage_only_canonical_cut_is_scheduled(monkeypatch):
    st, stock = fixtures(monkeypatch,['story','dual'])
    # Two genuine, distinctly encoded clips share the same source interval.
    early, late = stock['artifacts']
    early['parts'][0].update(segments=late['parts'][0]['segments'])
    assert early['parts'][0]['source_sha256']==late['parts'][0]['source_sha256']
    snapshot=deepcopy(stock)
    st['daily_publish'].update(count=2,published_hours=[10,16])
    totals,records=F.delivery_candidates(st,stock,slot(21))
    assert totals['daily_mix_usable']==1 and not records[0]['parts']
    assert F.inventory_catchup_request(st,stock)['batch_slug']=='dual'
    assert snapshot==stock
