from hashlib import sha256
from pathlib import Path
import sys,pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import transcript_retry as R


def test_only_bound_candidates_and_no_stock_overlap(monkeypatch):
    monkeypatch.setattr(R,'boundary_error',lambda *a:None)
    monkeypatch.setattr(R,'fingerprint',lambda *a:{})
    c=[dict(start=30,end=65,text='测试完整回答。')]
    p=dict(start=0,end=0,selection_method='source_question_answer_v2')
    s='1'*64
    selected=dict(start=30,end=65,text_sha=sha256(c[0]['text'].encode()).hexdigest())
    row=dict(source_sha256=s,url='https://example.org/1',ranges=[selected])
    r=dict(passed=True,source_sha256=s)
    old=dict(status='verified',source_sha256=s,segments=[dict(start=90,end=120)])
    stock=dict(updated_at=40,artifacts=[dict(expires_at='2031',parts=[old])])
    state=dict(published={'a':dict(bvid='BV1other')})
    def run(picks=(p,),report=r,data=row,history=state,inv=stock):
        return R.select_bound(c,picks,data,report,row['url'],history,inv,50)[0]
    assert run()==[p]
    R.verify_result(c,[p],row)
    for inp in ([],[p,p],[dict(p,selection_method='fallback')]):
        assert run(inp)==[]
    for opts in (dict(history={}),dict(report=dict(r,passed=False)),dict(inv={}),
                 dict(data=dict(row,source_sha256='2'*64)),dict(data=dict(row,url='other'))):
        with pytest.raises(ValueError):run(**opts)
    old['segments'][0]['start']=50
    assert not run()
    old['segments'][0]['start']=90
    c[0]['text']='另一份转写。'
    assert not run()
    for bad in ([],[p]):
        with pytest.raises(ValueError):R.verify_result(c,bad,row)
    with pytest.raises(ValueError):R.request('ly-asr-invalid')


def test_refresh_keeps_scheduled_stock_and_publications(monkeypatch):
    from types import SimpleNamespace
    fp=dict(transcript_ngrams=list(range(30)))
    monkeypatch.setattr(R,'fingerprint',lambda *a:fp)
    def measured(s,stock,ready_parts):
        ready_parts.update((1,i,'b') for i in (0,1,2,3,4))
        return {'inventory_fresh':True}
    fc=SimpleNamespace(source_inventory=measured,_latest_dispatches=lambda s:[{'slug':'a'}],
        automatic_cover_policy_current=lambda p,t:p['index']==1,
        editorial=SimpleNamespace(framing_hold=lambda p:p['index']==2),
        portrait_release_ready=lambda p:p['index']==3,final_person_verified=lambda p:True)
    monkeypatch.setitem(sys.modules,'source_supply',SimpleNamespace(fc=fc))
    parts=[dict(index=i,sha256='b',source_sha256='d' if i==4 else 'c',status='verified',
                fingerprints=fp,segments=[{'start':i,'end':i+2}]) for i in range(6)]
    stock=dict(artifacts=[dict(artifact_id=1,slug='a',parts=parts,expires_at='2035')])
    state={'published':{'done':{'bvid':'BV1','fingerprints':fp}}}
    kept=R.refresh_ledger(state,stock,200,'d','原话')['published']
    assert kept['done']==state['published']['done']
    assert {v['source_segments'][0]['start'] for k,v in kept.items() if k!='done'}=={1,2,3,4,5}
    assert len(parts)==6 and len(state['published'])==1


def test_duplicate_is_not_a_retryable_service_outage():
    p=dict(start=1,end=50)
    row=dict(ranges=[p])
    dup=dict(p,reason='命中历史、库存或同批重复')
    assert R.duplicate_result('test',row,[dup])['retryable'] is False
    assert not R.duplicate_result('test',row,[dict(dup,reason='选段文字已变化')])
    assert not R.duplicate_result('test',row,[dict(dup,end=49)])
    assert not R.duplicate_result('test',row,[])


def test_new_ordinary_recovery_does_not_inherit_an_obsolete_wide_quota(monkeypatch):
    import inventory_targets as policy
    monkeypatch.setattr(policy,'active',lambda:True)
    wide=dict(output_layout='landscape')
    assert R.recovery_layout(wide)=='auto'
    assert R.recovery_layout(dict(wide,editorial_profile='baseline'))=='auto'
    assert R.recovery_layout(dict(wide,editorial_profile='field-story-v1'))=='landscape'
    assert R.recovery_layout(dict(wide,weekly_full_week='2026-W20'))=='landscape'
    assert R.recovery_layout(dict(output_layout='portrait'))=='portrait'
    monkeypatch.setattr(policy,'active',lambda:False)
    assert R.recovery_layout(wide)=='landscape'


def test_reframe_can_replace_only_quarantined_single_same_slug_unusable_copy(monkeypatch):
    import source_supply
    f=source_supply.fc
    entry=dict(slug='old',quality_reprocess_artifact_id=51,reprocessing_quality=True)
    part=dict(source_sha256='source',sha256='mp4',status='verified',
              final_live_identity=dict(media_sha256='mp4',primary_scope='fixed_equal_interview_pane'))
    previous=dict(parts=[part],artifact_id=51,slug='old')
    other=dict(previous,slug='other',artifact_id=52)
    stock=dict(artifacts=[previous,other])
    state=dict(published={})
    monkeypatch.setattr(f,'_latest_dispatches',lambda _: [entry])
    monkeypatch.setattr(f,'automatic_cover_policy_current',lambda *a:False)
    monkeypatch.setattr(f,'portrait_release_ready',lambda m:False)
    monkeypatch.setattr(f.editorial,'framing_hold',lambda p:False)
    def run():return R.replacement_view(stock,state,'old','source')['artifacts']
    assert run()==[other] and len(stock['artifacts'])==2
    for change in [dict(quality_reprocess_artifact_id=54),dict(reprocessing_quality=False),
                   dict(uploading=True),dict(publication_quarantined=True)]:
        with monkeypatch.context() as m:
            for k,v in change.items():m.setitem(entry,k,v)
            assert run()==stock['artifacts']
    state['published']['old']={}
    assert run()==stock['artifacts']
    state['published'].clear()
    monkeypatch.setattr(f,'portrait_release_ready',lambda m:True)
    assert run()==stock['artifacts']


def test_format_is_decided_by_the_new_job_without_mutating_the_original():
    original=dict(editorial_profile='field-story-v1',output_layout='landscape')
    assert R.recovery_layout(original,child=dict(editorial_profile='baseline'))=='auto'
    assert R.recovery_layout(original,child=dict(editorial_profile='field-story-v1'))=='landscape'
    assert original['output_layout']=='landscape'
