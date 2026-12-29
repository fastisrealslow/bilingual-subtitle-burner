from copy import deepcopy
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import publishing_experiment as E
import story_production_backups as B


def test_original_whole_answers_survive_without_leaking_story_proof_or_mutating_inputs():
    original = [dict(start=2, end=8, story_selection=dict(kind='personal_story')),
                dict(start=15, end=20)]
    selected = [original[0]]; before = deepcopy(original)
    planned, first = B.plan(original, selected)
    assert original == before and first == 1
    assert [(p['start'], p['end']) for p in planned[first:]] == [(2, 8), (15, 20)]
    assert not any(p.get('story_selection') for p in planned[first:])
    assert B.plan(original, []) == (original, None)


@pytest.mark.parametrize('previous', [None, E.TREATMENT])
def test_baseline_writer_scope_restores_requested_profile_even_after_failure(monkeypatch, previous):
    if previous is None: monkeypatch.delenv('LINYUAN_EDITORIAL_PROFILE', raising=False)
    else: monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE', previous)
    with pytest.raises(RuntimeError):
        with B.writer_profile(True):
            assert E.profile() == E.BASELINE
            raise RuntimeError('Independent quality rejection')
    assert os.environ.get('LINYUAN_EDITORIAL_PROFILE') == previous


@pytest.mark.parametrize('story_passes,baseline_passes,expected_calls,accepted', [
    (True, True, [E.TREATMENT], 1),
    (False, True, [E.TREATMENT, E.BASELINE], 1),
    (False, False, [E.TREATMENT, E.BASELINE, E.BASELINE], 0),
])
def test_actual_cli_tries_baseline_only_after_all_story_quality_failures_and_never_counts_it_as_t(
        tmp_path, monkeypatch, story_passes, baseline_passes, expected_calls, accepted):
    import produce_cn as P
    import source_selection as S
    import visual_selection as V
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY', 'true')
    monkeypatch.setenv('SOURCE_EDITORIAL_FIRST', 'true')
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE', E.TREATMENT)
    monkeypatch.delenv('SOURCE_VISUAL_CHAPTERS', raising=False)
    monkeypatch.delenv('PUBLICATION_STATE_PATH', raising=False)
    monkeypatch.setattr(P, 'BASE', tmp_path)
    monkeypatch.setattr(P, 'TEXT_BACKEND', 'local')
    monkeypatch.setattr(P, 'load_key', lambda: None)
    cues = [dict(start=0, end=35, text='我当年买了这家公司。后来我去看过它的产品。'),
            dict(start=50, end=90, text='这是一条不同的完整普通观点，所有字幕和画面检查都还要执行。')]
    picks = [dict(start=i, end=i, score=7, reason='Test-only complete candidate') for i in range(2)]
    story = {**picks[0], 'story_selection': dict(kind='personal_story')}
    report = dict(passed=True, source_sha256='a' * 64, duration_sec=1400,
                  visual_identity={}, resolution=dict(width=1920, height=1080))
    monkeypatch.setattr(P, 'run_source_quality_gate', lambda *a: report)
    monkeypatch.setattr(P, 'transcribe', lambda *a: cues)
    monkeypatch.setattr(S, 'select', lambda *a, **k: picks)
    monkeypatch.setattr(V, 'rank', lambda src, c, p, *a: p)
    monkeypatch.setattr(P, '_download_speaker_reference', lambda *a: None)
    monkeypatch.setattr(P, '_local_face_models', lambda: None)
    monkeypatch.setattr(P, '_ocr', lambda: None)
    monkeypatch.setattr(P, 'story_selection_inputs', lambda *a: (picks, []))
    monkeypatch.setattr(E, 'choose_stories', lambda *a: dict(selected=[story], unresolved=[]))
    calls = []
    def produce(src, work, out, seg, *a, **kw):
        current = E.profile(); calls.append(current)
        if (current == E.TREATMENT and not story_passes) or (current == E.BASELINE and not baseline_passes):
            raise P.VisualQualityError('Test-only independent subtitle/picture gate failure')
        assert bool(kw['preselected_picks'][0].get('story_selection')) == (current == E.TREATMENT)
        # This is test metadata only, never an artifact or actual media approval.
        return dict(final='test-only.mp4', title='测试元数据', editorial_profile=current,
                    render_mode='live_video_card', resolution=dict(width=720, height=1280), duration_sec=35)
    monkeypatch.setattr(P, 'produce_part_with_budget', produce)
    video = tmp_path / 'source.mp4'; video.write_bytes(b'Not real media')
    monkeypatch.setattr(P.sys, 'argv', ['produce_cn', '--source', str(video), '--slug', 'backups',
                                      '--split-highlights', '--require-live-video'])
    assert P.main() == (0 if accepted else 2)
    batch = json.loads((tmp_path / 'deliver/backups/batch_report.json').read_text())
    assert calls == expected_calls and batch['accepted'] == accepted
    if not story_passes:
        result = batch['experiment_production']
        assert result['requested'] == E.TREATMENT
        assert result['experiment_accepted'] == 0 and not result['experiment_complete']
        assert result['baseline_accepted'] == accepted
        assert result['fallback'] is bool(accepted)
    assert E.profile() == E.TREATMENT
    assert not list(tmp_path.rglob('final*.mp4'))


def test_real_mother_workflow_preserves_source_and_media_gates_without_external_writes():
    import yaml
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    from build_linyuan_story_backup_actual import build_trial
    doc = build_trial()
    saved = yaml.safe_load((Path(__file__).resolve().parents[1] / '.github/workflows/linyuan-story-backup-actual.yml').read_text())
    assert saved == doc and doc['permissions'] == dict(contents='read', actions='read')
    assert doc['concurrency']['cancel-in-progress'] is False
    steps = doc['jobs']['preview']['steps']
    ids = [s.get('id') for s in steps]
    assert ids.index('source_admission') < ids.index('src') < ids.index('source_gate') < ids.index('render')
    source = next(s for s in steps if s.get('id') == 'src')
    assert '12497946616' in source['run'] and 'fc8b5dc5ebf11a64' in source['run']
    assert 'ci_fetch_bilibili.py --url' not in source['run']
    names = {s.get('name') for s in steps}
    assert not names.intersection({'B 站投稿', '上传成片到 Release', '明确触发库存核验与自动补位'})
    assert any('--preview-only' in s.get('run', '') for s in steps)
    assert doc['env']['LINYUAN_AUTOMATIC_ONLY'] == 'true'
    render = next(s for s in steps if s.get('id') == 'render')
    assert 'SOURCE_VISUAL_CHAPTERS' not in render['env']


@pytest.fixture
def daily_policy(monkeypatch):
    import editorial_policy as editorial
    monkeypatch.setattr(editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(editorial,'MIN_SECONDS',20)


def disputed_example():
    import editorial_policy as editorial
    lines=['请问您当初是怎么认识茅台的？','我第一次了解茅台是在朋友的介绍会上。',
           '我后来走访了当地经销商，了解了他们几年的销量。','后来您还去了什么地方？','我去的明圆。']
    cues=[dict(start=8*i,end=8*i+7,text=t) for i,t in enumerate(lines)]
    pick=dict(start=0,end=4,selection_method='source_question_answer_v2',score=7,reason='原始问答')
    choice=dict(candidate_0=dict(kind='company_case',subject_sentence=0,event_sentence=1,detail_sentence=2))
    original=E.validate_choices(cues,[pick],choice)[0]
    digest=editorial.text_digest(''.join(lines))
    issues=[dict(sentence_id=4,quote=lines[-1],reason='地点无法确定')]
    proof=dict(version=editorial.VERSION,review_protocol=2,automatic_only=True,requires_audio_review=True,
               transcript_sha256=digest,audio_issues=issues)
    record=dict(first=proof,independent=dict(transcript_sha256=digest,issues=[]),issues=issues,
                source_sha256='a'*64,transcript_sha256=digest,decision='unresolved',
                observations=dict(sha='a'*64,transcript_sha256=digest,obs=[{}]))
    return cues,original,record,choice


@pytest.mark.parametrize('fault',['source','digest','sentence','missing','context','unverified','service'])
def test_bound_readback_disallows_changed_or_incomplete_evidence(fault):
    from story_clean_turn import disputed
    cues,original,record,_=disputed_example()
    if fault=='source':record['source_sha256']='b'*64
    if fault=='digest':cues[0]['text']+='不同原声。'
    if fault=='sentence':record['issues'][0]['sentence_id']=1
    if fault=='missing':record['observations']['obs']=[]
    if fault=='context':record['independent']['invalid_issue_evidence']=[{}]
    if fault=='unverified':record['first']['automatic_only']=False
    if fault=='service':record['readback_error']='TimeoutError'
    assert not disputed(cues,original,record,'a'*64)


@pytest.mark.parametrize('fault',['warning','continued','pause','short','event','name'])
def test_clean_turn_never_drops_conditions_or_edits_inside_answer(fault,daily_policy):
    from story_clean_turn import candidates
    cues,pick,record,_=disputed_example()
    quotes=[record['issues'][0]['quote']]
    if fault=='warning':cues[3]['text']+='有个风险。'
    if fault=='continued':cues[3]['text']='不过刚才的说法对吗？'
    if fault=='pause':cues[3]['start']=cues[2]['end']
    if fault=='short':cues[2]['end']=19
    if fault=='event':pick['story_selection']['event_quote']=quotes[0]
    if fault=='name':quotes.append(cues[1]['text'])
    assert not list(candidates(cues,pick,quotes))


@pytest.mark.parametrize('verdict',['approved','rejected','different','malformed'])
def test_clean_turn_requires_context_review_and_fresh_story_choice(tmp_path,verdict,daily_policy):
    from story_clean_turn import disputed,candidates,confirm
    cues,original,record,choice=disputed_example()
    quotes=disputed(cues,original,record,'a'*64)
    proposal,=candidates(cues,original,quotes)
    assert (proposal['start'],proposal['end'])==(0,2) and 'story_selection' not in proposal
    def call(prompt,schema):
        if 'separate_turns' in schema['properties']:
            assert '明圆' in prompt
            fields={k:True for k in schema['properties']}
            fields['reason']='另一问涉及不同地点，与原回答无关。'
            if verdict=='rejected':fields['unchanged_meaning']=False
            if verdict=='malformed':fields['complete_answer']=1
            return json.dumps(fields)
        assert '明圆' not in prompt
        return choice if verdict!='different' else dict(candidate_0=dict(kind='skip'))
    result=confirm(cues,original,proposal,call,tmp_path/'audit.json')
    if verdict=='approved':
        assert result['story_selection']['transcript_sha256']==E.digest(''.join(r['text'] for r in cues[:3]))
    else:assert result is None
    assert not json.loads((tmp_path/'audit.json').read_text())['final_quality_approved']


def test_rejection_reuse_requires_same_media_clock_words_and_selection():
    cues,original,_,_=disputed_example()
    baseline=B.plan([original],[original])[0][1]
    key=B.rejection_key('a'*64,cues,original)
    assert B.rejection_key('a'*64,cues,baseline)==key
    assert B.rejection_key('b'*64,cues,baseline)!=key
    assert B.rejection_key('a'*64,cues,dict(baseline,end=3))!=key
    for field,value in [('start',0.1),('text','已复听纠正')]:
        rows=deepcopy(cues)
        rows[0][field]=value
        assert B.rejection_key('a'*64,rows,baseline)!=key


@pytest.mark.parametrize('stale',[True,False])
def test_original_asr_failure_is_not_rendered_twice_and_new_cut_faces_all_checks(
        monkeypatch,tmp_path,daily_policy,stale):
    import time
    import produce_cn as pc
    import source_selection, visual_selection, story_event_proposals
    rows,pick,record,choice=disputed_example()
    for key,value in dict(LINYUAN_AUTOMATIC_ONLY='true',SOURCE_EDITORIAL_FIRST='true',
                          LINYUAN_EDITORIAL_PROFILE=E.TREATMENT,SOURCE_ORIGIN_URL='https://test.invalid/one',
                          PUBLICATION_STATE_PATH=str(tmp_path/'state.json')).items():
        monkeypatch.setenv(key,value)
    for key in ('SOURCE_VISUAL_CHAPTERS','REPAIR_BVID'):
        monkeypatch.delenv(key,raising=False)
    state=dict(dispatched=[],published={'x':dict(bvid='x',source_sha256='f'*64)})
    (tmp_path/'state.json').write_text(json.dumps(state))
    (tmp_path/'.automation').mkdir()
    stock=dict(artifacts=[],updated_at=time.time()-(12000 if stale else 0))
    (tmp_path/'.automation/source_inventory.json').write_text(json.dumps(stock))
    video=tmp_path/'fixture.mp4'
    video.write_bytes(b'fixture')
    report=dict(passed=True,source_sha256='a'*64,duration_sec=1400,visual_identity={},resolution=dict(width=1576,height=886))
    for key,value in dict(BASE=tmp_path,TEXT_BACKEND='local',load_key=lambda:None,
                          run_source_quality_gate=lambda *a:report,transcribe=lambda *a:rows,
                          _download_speaker_reference=lambda *a:None,_local_face_models=lambda:None,
                          _ocr=lambda:None).items():
        monkeypatch.setattr(pc,key,value)
    ordinary={k:v for k,v in pick.items() if k!='story_selection'}
    original_select=source_selection.select
    monkeypatch.setattr(source_selection,'select',lambda cues,**kw:
        [ordinary] if len(cues)==len(rows) else original_select(cues,**kw))
    monkeypatch.setattr(visual_selection,'rank',lambda s,c,p,*a:p)
    monkeypatch.setattr(story_event_proposals,'additional',lambda *a:[])
    def classify(*a,**kw):
        props=kw['response_schema']['properties']
        if 'separate_turns' in props:
            return json.dumps({**{k:True for k in props},'reason':'后问已另起新的地点话题。'})
        return choice
    monkeypatch.setattr(pc,'llm',classify)
    calls=[]
    def render(src,work,out,seg,*a,**kw):
        calls.append((E.profile(),len(seg)))
        if len(seg)==5:
            failure=pc.VisualQualityError('原话存在影响观点的识别歧义，须听辨或更换素材')
            failure.story_readback_record=record
            raise failure
        assert kw['preselected_picks'][0]['selection_method']=='story_clean_turn_v1'
        raise pc.VisualQualityError('仍须真人画面验收')
    monkeypatch.setattr(pc,'produce_part_with_budget',render)
    monkeypatch.setattr(sys,'argv',['produce_cn','--source',str(video),'--slug','answer',
                                    '--split-highlights','--require-live-video'])
    assert pc.main()==2
    assert calls==[(E.TREATMENT,5)]+([] if stale else [(E.TREATMENT,3)])
    batch=json.loads((tmp_path/'deliver/answer/batch_report.json').read_text())
    assert batch['accepted']==0 and batch['rejected'][1]['same_review_part']==1
