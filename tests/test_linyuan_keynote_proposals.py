"""New long-source proposals are source-bound inputs, never cached approvals."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import keynote_proposals as K


@pytest.fixture(autouse=True)
def current_daily_policy(monkeypatch):
    monkeypatch.setattr(K.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(K.editorial,'MIN_SECONDS',20)


def cues():
    return [dict(start=0,end=10,text='我当年买过这家公司，'),
        dict(start=10,end=20,text='看过产品后才作出这个选择。'),
        dict(start=20,end=40,text='因为产品的需求稳定，我们一直持有。'),
        dict(start=40,end=65,text='公司赚到的钱要能交给股东，这也是我关注的条件。'),
        dict(start=65,end=75,text='您对医药行业有什么看法？')]


def source():return dict(passed=True,source_sha256='a'*64,duration_sec=1200)


def test_proposals_only_offer_whole_source_sentences_and_never_fix_the_text():
    original=cues();before=deepcopy(original);rows=K.windows(original)[0]
    prompt,schema=K.request(rows);props=schema['properties']['picks']['items']['properties']
    assert 0 in props['start']['enum'] and 1 not in props['start']['enum']
    assert 2 not in props['start']['enum'] and 4 not in props['end']['enum']
    assert '原始字幕编号' in prompt
    picks,rejected=K.validate(original,rows,dict(picks=[dict(start=0,end=3)]))
    assert len(picks)==1 and not rejected and picks[0]['start']==0 and picks[0]['end']==3
    assert not any(k in picks[0] for k in ['passed','editorial_review','story_selection','title'])
    assert original==before


@pytest.mark.parametrize('pick',[dict(start=1,end=3),dict(start=2,end=3),dict(start=0,end=4),
    dict(start=True,end=3),dict(start=0,end=100),dict(start=3,end=1)])
def test_cut_sentences_missing_premises_unanswered_questions_and_bad_ids_never_pass(pick):
    with pytest.raises(ValueError):K.validate(cues(),K.windows(cues())[0],dict(picks=[pick]))


def test_overlong_response_is_a_rejected_proposal_not_a_padded_clip():
    original=cues();original[3]['end']=400;original[4].update(start=400,end=410)
    picks,rejected=K.validate(original,K.windows(original)[0],dict(picks=[dict(start=0,end=3)]))
    assert not picks and rejected[0]['reason']=='duration_outside_source_policy'


def test_actual_context_dependent_openings_from_run_39928062896_are_not_available():
    for text in ['因为本身我不是老师，也不也不这个不是这个。',
                 '啊，他这个投资啊，实际上你要说真正的投资是什么含义？',
                 '因为出生年，我们那一代，我这一代人。',
                 '啊，所以我们，我经常强调我们只投嘴巴。']:
        assert not K.opening_allowed(text)
    assert K.opening_allowed('我当年买了这家公司，是看过它的产品以后才决定的。')


def test_actual_new_deictic_preamble_is_rejected_without_erasing_good_neighbour():
    original=cues()[:4]+[dict(start=65,end=100,text='这是我的看法，太多了。'),
        dict(start=100,end=140,text='市场里的供给和需求需要时间才能重新平衡。')]
    picks,rejected=K.validate(original,K.windows(original)[0],dict(picks=[
        dict(start=0,end=3),dict(start=4,end=5)]))
    assert [(p['start'],p['end']) for p in picks]==[(0,3)]
    assert rejected==[dict(start=4,end=5,reason='opening_only_refers_to_a_previous_view')]


def test_window_limits_overlap_and_original_sentence_endpoints_are_preserved(monkeypatch):
    monkeypatch.setattr(K,'MAX_WINDOW_CHARS',180)
    original=[dict(start=i*20,end=(i+1)*20,text='我们研究的这家公司有自己的产品和稳定需求。') for i in range(20)]
    result=K.windows(original)
    assert len(result)>1
    assert set(r['start'] for group in result for r in group)==set(range(20))
    assert all(sum(len(r['description'])+1 for r in group)<=180 for group in result)
    assert all(group[0]['start']<later[0]['start'] for group,later in zip(result,result[1:]))
    assert any(set(r['start'] for r in group)&set(r['start'] for r in later)
               for group,later in zip(result,result[1:]))
    oversized=[dict(start=0,end=1000,text='我们研究投资'*100+'。')]
    assert K.request(K.windows(oversized)[0]) is None


def test_replay_revalidates_actual_response_not_saved_picks_or_approval_flags(tmp_path):
    path=tmp_path/'keynote_proposals.json';original=cues();calls=[]
    def call(prompt,schema,budget):
        calls.append(budget);return json.dumps(dict(picks=[dict(start=0,end=3)]))
    result=K.propose(original,source(),call,path)
    assert result['selection_completed'] and len(result['picks'])==1 and result['media_approved'] is False
    assert len(calls)==1 and 0<calls[0]<=600
    saved=json.loads(path.read_text());saved['picks']=[dict(start=1,end=4,passed=True)]
    saved['media_approved']=True;path.write_text(json.dumps(saved))
    result=K.propose(original,source(),lambda *a:pytest.fail('Exact valid response should be reused'),path)
    assert [(p['start'],p['end']) for p in result['picks']]==[(0,3)]
    assert result['media_approved'] is False and result['calls'][0]['cache_reused'] is True
    saved=json.loads(path.read_text());saved['calls'][0]['response']='{"picks":[{"start":2,"end":3}]}'
    path.write_text(json.dumps(saved));result=K.propose(original,source(),lambda *a:pytest.fail('Validate cached response'),path)
    assert not result['picks'] and result['unresolved'] and not result['selection_completed']


def test_source_or_transcript_change_never_reuses_a_cached_proposal(tmp_path):
    path=tmp_path/'keynote_proposals.json';call=lambda *a:'{"picks":[]}'
    K.propose(cues(),source(),call,path)
    changed=source();changed['source_sha256']='b'*64;called=[]
    def fresh(*a):called.append(True);return '{"picks":[]}'
    K.propose(cues(),changed,fresh,path);assert called==[True]
    original=cues();original[0]['text']='我买过这家企业，'
    K.propose(original,changed,fresh,path);assert len(called)==2


def test_invalid_or_timed_out_inference_stays_unresolved_and_is_not_replayed_as_empty(tmp_path):
    path=tmp_path/'keynote_proposals.json'
    result=K.propose(cues(),source(),lambda *a:'not JSON',path)
    assert not result['selection_completed'] and result['unresolved'] and not result['picks']
    result=K.propose(cues(),source(),lambda *a:'{"picks":[]}',path)
    assert result['selection_completed'] and not result['unresolved']
    result=K.propose(cues(),source(),lambda *a:pytest.fail('No request after budget'),
                     tmp_path/'timeout.json',budget_sec=0)
    assert not result['selection_completed'] and result['unresolved'] and not result['picks']


@pytest.mark.parametrize('change',[dict(passed=False),dict(source_sha256='wrong'),
    dict(duration_sec=59),dict(duration_sec=5401),dict(duration_sec=float('nan'))])
def test_only_a_fresh_checked_mother_can_use_proposals(tmp_path,change):
    s=source();s.update(change)
    with pytest.raises(ValueError):K.propose(cues(),s,lambda *a:pytest.fail('Unverified source'),tmp_path/'p.json')


@pytest.mark.parametrize('duration', [75, 814.05, 894.33, 899])
def test_medium_source_proposal_requires_complete_sentences(tmp_path, duration):
    report = dict(source(), duration_sec=duration)
    result = K.propose(cues(), report, lambda *args: '{"picks":[{"start":0,"end":3}]}',
                       tmp_path/'proposal.json')
    assert [(p['start'], p['end']) for p in result['picks']] == [(0, 3)]
    assert result['media_approved'] is False


def test_short_proposals_are_reselected_only_from_measured_pairs(tmp_path):
    original = cues()
    original[3]['end'] = 55
    replies = iter(['{"picks":[{"start":3,"end":3}]}', '{"picks":["0-3"]}'])
    def call(prompt, schema, budget):
        items = schema['properties']['picks']['items']
        if items['type'] == 'string':
            assert '3-3' not in items['enum']
            assert '0-3' in items['enum']
        return next(replies)
    path = tmp_path/'proposal.json'
    result = K.propose(original, source(), call, path)
    assert len(result['calls']) == 2 and len(result['picks']) == 1
    assert result['rejected'][0]['reason'] == 'duration_outside_source_policy'
    result = K.propose(original, source(), lambda *a: pytest.fail('should replay'), path)
    assert all(row['cache_reused'] for row in result['calls'])
    assert result['media_approved'] is False


@pytest.mark.parametrize('profile,width,height,expected',[
    ('baseline',1920,1080,True),('field-story-v1',1920,1080,True),
    ('field-story-v1',852,480,True)])
def test_actual_cli_offers_control_ranges_when_native_t_is_impossible(tmp_path,monkeypatch,profile,width,height,expected):
    import produce_cn as P
    import publishing_experiment as E
    import source_selection as S
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY','true')
    monkeypatch.setenv('SOURCE_EDITORIAL_FIRST','true')
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE',profile)
    monkeypatch.delenv('SOURCE_VISUAL_CHAPTERS',raising=False)
    monkeypatch.delenv('PUBLICATION_STATE_PATH',raising=False)
    monkeypatch.setattr(P,'BASE',tmp_path)
    monkeypatch.setattr(P,'TEXT_BACKEND','local')
    monkeypatch.setattr(P,'load_key',lambda:None)
    original=cues();report={**source(), 'visual_identity':{},'resolution':dict(width=width,height=height)}
    monkeypatch.setattr(P,'run_source_quality_gate',lambda *a:report)
    monkeypatch.setattr(P,'transcribe',lambda *a:original)
    monkeypatch.setattr(S,'select',lambda *a,**k:[])
    invoked=[];pick=dict(start=0,end=3,score=7,reason='Source-only candidate')
    def propose(c,s,call,path):
        assert c is original and s is report
        invoked.append(True);return dict(picks=[pick],unresolved=[],selection_completed=True)
    monkeypatch.setattr(K,'propose',propose)
    monkeypatch.setattr(P,'story_selection_inputs',lambda *a:([pick],[]))
    monkeypatch.setattr(E,'choose_stories',lambda *a:dict(selected=[],unresolved=[]))
    monkeypatch.setattr(P,'pick_highlights',lambda *a,**k:[])
    video=tmp_path/'source.mp4';video.write_bytes(b'CLI fixture, not approved media')
    monkeypatch.setattr(P.sys,'argv',['produce_cn','--source',str(video),'--slug','proposal',
        '--split-highlights','--dry-run'])
    assert P.main()==0
    assert bool(invoked)==expected
    assert not list(tmp_path.rglob('final*.mp4'))


def test_incomplete_proposal_is_a_retryable_source_nonverdict_in_actual_batch(tmp_path,monkeypatch):
    import produce_cn as P
    import source_selection as S
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY','true')
    monkeypatch.setenv('SOURCE_EDITORIAL_FIRST','true')
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE','baseline')
    monkeypatch.delenv('SOURCE_VISUAL_CHAPTERS',raising=False)
    monkeypatch.delenv('PUBLICATION_STATE_PATH',raising=False)
    monkeypatch.setattr(P,'BASE',tmp_path);monkeypatch.setattr(P,'TEXT_BACKEND','local')
    monkeypatch.setattr(P,'load_key',lambda:None)
    report={**source(),'visual_identity':{},'resolution':dict(width=1920,height=1080)}
    monkeypatch.setattr(P,'run_source_quality_gate',lambda *a:report)
    monkeypatch.setattr(P,'transcribe',lambda *a:cues())
    monkeypatch.setattr(S,'select',lambda *a,**k:[])
    monkeypatch.setattr(K,'propose',lambda *a,**k:dict(picks=[],unresolved=[dict(window=0)],selection_completed=False))
    monkeypatch.setattr(P,'pick_highlights',lambda *a,**k:[])
    video=tmp_path/'source.mp4';video.write_bytes(b'CLI fixture, not approved media')
    monkeypatch.setattr(P.sys,'argv',['produce_cn','--source',str(video),'--slug','incomplete','--split-highlights'])
    assert P.main()==2
    batch=json.loads((tmp_path/'deliver/incomplete/batch_report.json').read_text())
    assert batch['accepted']==0 and batch['retryable'] is True and batch['selection_completed'] is False
    assert batch['experiment_production']['retryable_selection'] is True
    assert batch['source_context']=={**{k:report[k] for k in (
        'passed','source_sha256','duration_sec','resolution')},
        'source_url':__import__('os').environ.get('SOURCE_ORIGIN_URL','')}
    assert any(r['error_type']=='KeynoteProposalIncomplete' and r['retryable'] for r in batch['rejected'])


@pytest.mark.parametrize('proposed,explicit_limit,expected_attempts,expected_accepted',[
    (True,0,3,2),(True,1,2,1),(False,0,5,4),(False,2,3,2)])
def test_delivery_limit_counts_real_acceptances_and_retains_failed_candidate_backups(
        tmp_path,monkeypatch,proposed,explicit_limit,expected_attempts,expected_accepted):
    import produce_cn as P
    import source_selection as S
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY','true');monkeypatch.setenv('SOURCE_EDITORIAL_FIRST','true')
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE','baseline')
    monkeypatch.delenv('SOURCE_VISUAL_CHAPTERS',raising=False);monkeypatch.delenv('PUBLICATION_STATE_PATH',raising=False)
    monkeypatch.setattr(P,'BASE',tmp_path);monkeypatch.setattr(P,'TEXT_BACKEND','local')
    monkeypatch.setattr(P,'load_key',lambda:None)
    original=[dict(start=i*40,end=(i+1)*40,text=f'候选{i}的原文观点和理由均须独立验收。') for i in range(5)]
    picks=[dict(start=i,end=i,score=7,reason='Test-only source candidate') for i in range(5)]
    report={**source(),'visual_identity':{},'resolution':dict(width=1920,height=1080)}
    monkeypatch.setattr(P,'run_source_quality_gate',lambda *a:report)
    monkeypatch.setattr(P,'transcribe',lambda *a:original)
    monkeypatch.setattr(S,'select',lambda *a,**k:[] if proposed else picks)
    monkeypatch.setattr(K,'propose',lambda *a,**k:dict(picks=picks,unresolved=[],selection_completed=True))
    calls=[]
    def produce(src,work,out,seg_cues,*args,**kwargs):
        calls.append(seg_cues)
        if len(calls)==1:raise P.VisualQualityError('Test-only rejected first picture')
        return dict(final=f'test-only-{len(calls)}.mp4',title=f'独立通过的测试元数据{len(calls)}',
            render_mode='live_video_card',resolution=dict(width=720,height=1280),duration_sec=40)
    monkeypatch.setattr(P,'produce_part_with_budget',produce)
    video=tmp_path/'source.mp4';video.write_bytes(b'CLI fixture, not approved media')
    monkeypatch.setattr(P.sys,'argv',['produce_cn','--source',str(video),'--slug','limited',
        '--split-highlights','--max-outputs',str(explicit_limit)])
    assert P.main()==0
    batch=json.loads((tmp_path/'deliver/limited/batch_report.json').read_text())
    assert len(calls)==expected_attempts and batch['accepted']==expected_accepted
    assert batch['part_attempts'][0]['outcome']=='rejected'
    assert not list(tmp_path.rglob('final*.mp4'))


def test_dense_keynote_reconsiders_late_picks_without_crossing_topics(tmp_path):
    # The transcript of run 43316869397 has >1,900 measured pairs per window.
    original = [dict(start=i*5, end=i*5+5, text='企业的经营情况要看多年的表现。')
                for i in range(80)]
    original[61]['text'] = '我们再来谈另一个话题。'
    original[62]['text'] = '我说我们这个投资组合的韧性，一个人韧性很重要。'
    original[65]['text'] = '所以我们是要有组合组合投资，就讲究这个韧性，资产的韧性。'
    original[66]['text'] = '您对医药行业有什么看法？'
    original[67]['text'] = '我们再来谈另一个话题。'
    before = deepcopy(original)
    def call(prompt, schema, budget):
        items = schema['properties']['picks']['items']
        if items['type'] == 'object':
            return '{"picks":[{"start":62,"end":63}]}'
        options = items['enum']
        assert 0 < len(options) <= 400
        assert '62-65' in options
        assert '62-66' not in options and '62-67' not in options
        assert '59-63' not in options and '0-20' not in options
        assert all(pair.startswith('62-') or pair.endswith('-63') for pair in options)
        return '{"picks":["62-65"]}'
    result = K.propose(original, source(), call, tmp_path/'proposal.json')
    assert result['selection_completed'] and len(result['calls']) == 2
    assert [(p['start'], p['end']) for p in result['picks']] == [(62, 65)]
    assert original == before and not result['media_approved']


@pytest.mark.parametrize('reply', ['{"picks":[]}', '{"picks":["0-79"]}'])
def test_dense_reselection_cannot_pad_or_imply_approval(tmp_path, reply):
    original = [dict(start=i*5, end=i*5+5, text='企业的经营情况要看多年的表现。')
                for i in range(80)]
    responses = iter(['{"picks":[{"start":0,"end":79}]}', reply])
    result = K.propose(original, source(), lambda *args: next(responses), tmp_path/'proposal.json')
    assert len(result['calls']) == 2
    options = result['calls'][1]['schema']['properties']['picks']['items']['enum']
    assert '0-65' in options and '14-79' in options and '0-79' not in options
    assert not result['picks'] and not result['media_approved']
    assert result['selection_completed'] == (reply == '{"picks":[]}')


def test_duplicate_fallback_uses_disjoint_sentences_with_original_indices(tmp_path):
    original=cues();before=deepcopy(original)
    sections=K.remaining_windows(original,[(2,2)])
    assert [[row['start'] for row in rows] for rows in sections]==[[0],[3,4]]
    def propose(prompt,schema,budget):
        assert '因为产品的需求稳定' not in prompt
        starts=schema['properties']['picks']['items']['properties']['start']['enum']
        return json.dumps(dict(picks=[dict(start=0,end=1) if 0 in starts else dict(start=3,end=3)]))
    report=K.propose(original,source(),propose,tmp_path/'p.json',excluded=((2,2),))
    assert [(p['start'],p['end']) for p in report['picks']]==[(0,1),(3,3)]
    assert report['identity']['published_ranges']==[[2,2]]
    assert original==before and not report['media_approved']
    assert K.remaining_windows(original,[(1,3)])==[]


def test_unpublished_pick_never_replaced_by_another_topic(monkeypatch):
    import produce_cn as P
    picks=[dict(start=0,end=1),dict(start=3,end=3)]
    history=dict(published={'old':{}})
    monkeypatch.setattr(P,'published_transcript_error',lambda c,p,s:'duplicate' if p[0]['start']==0 else None)
    assert P.all_published_ranges(cues(),picks,history)==()
    assert P.all_published_ranges(cues(),picks[:1],history)==((0,1),)
    assert P.all_published_ranges(cues(),picks[:1],{})==()


@pytest.mark.parametrize('reason,expected',[
    ('整段取景预检：源 28.50s，原始画面不足以保留完整人脸及头顶余量',((2,2),)),
    ('整段取景预检：源 129.50s，越界',()),
    ('来源角标无法避开且保留完整人脸，须换取景或素材',((0,3),)),
    ('人物不一致或无法确认',()),('原始ASR存在影响理解的疑点',()),('标题审核失败',())])
def test_picture_failures_only_exclude_confirmed_ranges(reason,expected):
    r=dict(stage='part-quality',reason=reason,part=1,retryable=False)
    picks=[dict(start=0,end=3)]
    assert K.failed_picture_ranges(cues(),picks,[r])==expected
    assert not K.failed_picture_ranges(cues(),picks,[dict(r,retryable=True)])
    assert not K.failed_picture_ranges(cues(),picks,[dict(r,part=2)])


def test_picture_backup_never_skips_normal_render_or_retries_itself(tmp_path,monkeypatch):
    import produce_cn as P
    import source_selection as S
    import visual_selection as V
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY','true')
    monkeypatch.setenv('SOURCE_EDITORIAL_FIRST','true')
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE','baseline')
    for name in ('PUBLICATION_STATE_PATH','REPAIR_BVID'):
        monkeypatch.delenv(name,raising=False)
    monkeypatch.setattr(P,'BASE',tmp_path)
    monkeypatch.setattr(P,'TEXT_BACKEND','local')
    monkeypatch.setattr(P,'load_key',lambda:None)
    report={**source(),'visual_identity':{},'resolution':dict(width=1920,height=1080)}
    monkeypatch.setattr(P,'run_source_quality_gate',lambda *a:report)
    monkeypatch.setattr(P,'transcribe',lambda *a:cues())
    monkeypatch.setattr(S,'select',lambda *a,**k:[dict(start=0,end=3,score=8)])
    for name in ('_download_speaker_reference','_local_face_models','_ocr'):
        monkeypatch.setattr(P,name,lambda *a:None)
    monkeypatch.setattr(V,'rank',lambda source,cues,picks,*a:picks)
    def ask(*args,**kw):
        allowed=kw['response_schema']['properties']['picks']['items']['properties']
        if 0 in allowed['start']['enum']:return '{"picks":[{"start":0,"end":1}]}'
        return '{"picks":[{"start":3,"end":3}]}'
    monkeypatch.setattr(P,'llm',ask)
    calls=[]
    def fail(*args,**kw):
        calls.append([c['text'] for c in args[3]])
        raise P.VisualQualityError('整段取景预检：源 28.50s，原始画面不足以保留完整人脸及头顶余量')
    monkeypatch.setattr(P,'produce_part_with_budget',fail)
    video=tmp_path/'source.mp4';video.write_bytes(b'CLI fixture')
    monkeypatch.setattr(P.sys,'argv',['produce_cn','--source',str(video),'--slug','retry',
        '--split-highlights','--require-live-video'])
    assert P.main()==2
    batch=json.loads((tmp_path/'deliver/retry/batch_report.json').read_text())
    assert len(calls)==3 and len(batch['rejected'])==3 and batch['accepted']==0
    assert all(cues()[2]['text'] not in part for part in calls[1:])
    assert not list(tmp_path.rglob('final*.mp4'))


def test_1208_picture_backups_try_other_side_of_obstruction_first():
    ranked=[dict(start=a,end=b) for a,b in [(1,22),(19,25),(29,42)]]
    assert K.distinct_picture_backups(ranked)==[ranked[0],ranked[2]]
    assert K.distinct_picture_backups(ranked[::-1])==[ranked[2],ranked[1]]
    assert K.distinct_picture_backups(ranked[:2])==ranked[:2]
    assert K.distinct_picture_backups([])==[]
    assert K.distinct_picture_backups(ranked[:1])==ranked[:1]


def test_short_mother_requires_measured_original_endpoints(tmp_path):
    original=cues()[:3]
    def call(prompt,schema,budget):
        items=schema['properties']['picks']['items']
        assert items['type']=='string' and '0-2' in items['enum']
        assert '0-0' not in items['enum'] and '1-2' not in items['enum']
        return '{"picks":["0-2"]}'
    report=dict(source(),duration_sec=40.8)
    result=K.propose(original,report,call,tmp_path/'short.json')
    assert [(p['start'],p['end']) for p in result['picks']]==[(0,2)]
    assert len(result['calls'])==1 and not result['media_approved']
    invalid=K.propose(original,report,lambda *a:'{"picks":["1-2"]}',tmp_path/'bad.json')
    assert invalid['unresolved'] and not invalid['picks']
    assert not K.eligible_duration(19.99)
    short=K.propose(original[:1],report,lambda *a:pytest.fail('too short'),tmp_path/'empty.json')
    assert not short['calls'] and not short['picks']


def test_quoted_speaker_conflict_only_omits_complete_ambiguous_sentence():
    original=cues()
    original[2]['text']='我周围的人说：李岩，你这个人做投资不会失败。'
    assert K.quoted_speaker_conflicts(original)==[(2,2)]
    original[2]['text']='我周围的人说：林园，你这个人做投资不会失败。'
    assert not K.quoted_speaker_conflicts(original)
    original[2]['text']='我说：李岩，你这个人很有意思。'
    assert not K.quoted_speaker_conflicts(original)


def test_audit_fallback_excludes_whole_utterance_and_keeps_subsequent_checks(tmp_path):
    original=cues()
    def failure(quote,suspect):
        issue=dict(quote=quote,suspect_quote=suspect)
        return dict(part=1,stage='part-quality',retryable=False,
            reason='原始ASR存在影响理解的疑点，禁止猜改后发布：'+json.dumps([issue],ensure_ascii=False))
    f=failure(original[2]['text'],'产品')
    picks=[dict(start=0,end=3)]
    excluded=K.failed_audit_ranges(original,picks,[f])
    assert excluded==((2,2),)
    def query(prompt,schema,budget):
        assert original[2]['text'] not in prompt and '转写疑点' in prompt
        return '{"picks":[]}'
    report=K.propose(original,source(),query,tmp_path/'proposal.json',excluded=excluded,audit_retry=True)
    assert len(report['calls'])==2 and report['identity']['audit_exclusions']==[[2,2]]
    assert not report['media_approved'] and not report['picks']
    assert K.failed_audit_ranges(original,picks,[failure(original[0]['text']+original[1]['text'],'买过')])==((0,1),)
    for bad in [dict(f,retryable=True),dict(f,part=2),dict(f,reason='转写服务超时'),
                failure('完全不存在','不存在'),failure(original[2]['text'],'错误对象')]:
        assert not K.failed_audit_ranges(original,picks,[bad])
    original[1]['text']=original[2]['text']
    assert not K.failed_audit_ranges(original,picks,[f])


def test_mixed_duplicate_and_picture_rejects_exclude_both_not_entire_source():
    dup=dict(stage='part-quality',part=1,retryable=False,
             reason='与已发布内容文字指纹重复：转写片段重合 95%（BVold）')
    bad=dict(dup,part=2,reason='动态取景剩余帧即使全部匹配也达不到80%：已匹配0/671')
    picks=[dict(start=0,end=1),dict(start=3,end=3)]
    assert K.failed_picture_ranges(cues(),picks,[dup,bad])==((0,1),(3,3))
    assert not K.failed_picture_ranges(cues(),picks,[dup,dict(dup,part=2)])
    assert not K.failed_picture_ranges(cues(),picks,[dup,dict(bad,retryable=True)])
    assert not K.failed_picture_ranges(cues(),picks,[dup,dict(bad,reason='标题文案待重试')])


def test_measured_tracking_gap_rejects_affected_cues_without_losing_interview():
    pick=[dict(start=0,end=4)]
    r=dict(part=1,stage='part-quality',retryable=False,reason='动态取景连续2.04秒缺少人脸')
    def result(gap):
        return K.failed_picture_ranges(cues(),pick,[dict(r,source_gap=gap)])
    assert result((30,32.04))==((2,2),)
    assert result([19,21.04])==((1,2),)
    for bad in [None,[],[19,22],[-1,1.04],[74,76.04],[20,'22.04'],[30,float('nan')]]:
        assert result(bad)==((0,4),)


def test_interviewer_cutaway_reopens_only_unaffected_sentences():
    r=dict(part=1,stage='part-quality',retryable=False,source_gap=(24,32),
           reason='动态取景剩余帧即使全部匹配也达不到80%：已匹配644/962，总帧数1585；身份匹配但人脸短边不足96px的帧数0')
    def excluded(**kw):
        return K.failed_picture_ranges(cues(),[dict(start=0,end=4)],[dict(r,**kw)])
    assert excluded()==((2,2),)
    assert excluded(source_gap=(12,16))==((0,4),)
    assert excluded(source_gap=None)==((0,4),)
    assert excluded(reason=r['reason'].replace('644','810'))==((0,4),)
    assert excluded(source_gap=(58,77))==((0,4),)


def test_sampled_interview_preserves_complete_sentences_and_regular_review(tmp_path):
    data=cues()
    samples=[(i,0<=i<=20) for i in range(74)]
    calls=[]
    def ask(prompt,schema,budget):
        calls.append(prompt)
        if '画面预览' in prompt:
            assert schema['properties']['picks']['items']['enum']==['0-1']
            return '{"picks":["0-1"]}'
        return '{"picks":[]}'
    r=K.propose(data,source(),ask,tmp_path/'proposals.json',
                excluded=[(4,4)],picture_retry=True,picture_samples=samples)
    assert len(calls)==2 and r['picture_preview']['reader_picks']==[[0,1]]
    assert not r['media_approved'] and not r['picture_preview']['final_quality_approved']
    assert r['picks'][0]['end']==1
    r=K.propose(data,source(),lambda *a:'{"picks":[]}',tmp_path/'empty.json',
                excluded=[(4,4)],picture_retry=True,picture_samples=samples)
    assert not r['picks'] and r['selection_completed']


def test_picture_scout_never_joins_rejected_gap_or_infers_unknown_frames():
    import source_picture_windows as w
    c=cues()
    def groups(samples,removed=()):
        return w.stable_groups(c,K.remaining_windows(c,removed),samples,20,K.measured_request)
    assert not groups([(i,i!=10 and i<=20) for i in range(75)])
    assert not groups([(i,True) for i in range(0,75,4)])
    assert not groups([(i,True) for i in range(30)],[(1,1)])
    assert not groups([(0,True),(1,True),(float('nan'),True)])
    assert not groups([(i,True) for i in range(20)])
