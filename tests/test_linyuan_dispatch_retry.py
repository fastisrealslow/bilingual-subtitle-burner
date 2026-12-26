"""Do not pay to download rejected sources again, or bypass retry cooldown."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'linyuan/fc'), str(ROOT / 'linyuan')]
import index as fc


@pytest.fixture
def case(monkeypatch):
    monkeypatch.setattr(fc.time, 'time', lambda: 10000)
    monkeypatch.setattr(fc, 'save_state', lambda st: None)
    monkeypatch.setattr(fc, 'log_event', lambda *a: None)
    state = dict(dispatched=[], rejected=[], pending_retry=[], published={})
    row = dict(id='source', source='netease_video', title='林园谈投资的长期回报',
               url='https://example.invalid/interview',
               video_url='https://cdn.invalid/full.mp4')
    candidate = fc.pick([row], state, 1)[0]
    return state, row, candidate


@pytest.mark.parametrize('duration', [17, 28, 119.9, 5401])
def test_measured_bad_download_is_rejected_once_and_not_selected_again(case, monkeypatch, tmp_path, duration):
    st, row, candidate = case
    monkeypatch.setattr(fc, '_curl_download', lambda url, dest, *a: dest.write_bytes(b'x' * 11000))
    monkeypatch.setattr(fc, 'mp4_duration', lambda _: duration)
    st['pending_retry'] = [dict(candidate, ts=1, retries=1)]
    with pytest.raises(fc.SourceDurationRejected) as error:
        fc.download(candidate, tmp_path / 'video.mp4')
    fc._record_failure(st, candidate, error.value)
    fc._record_failure(st, candidate, error.value)
    assert len(st['rejected']) == 1
    assert st['rejected'][0]['duration_sec'] == duration
    assert st['pending_retry'] == []
    assert fc.pick([row, dict(row, id='another-crawler')], st, 10) == []


@pytest.mark.parametrize('duration', [0, -1, float('nan'), float('inf')])
def test_unknown_duration_is_retryable(case, duration):
    st, _, candidate = case
    with pytest.raises(RuntimeError) as error:
        fc.validate_source_duration(duration)
    assert not isinstance(error.value, fc.SourceDurationRejected)
    fc._record_failure(st, candidate, error.value)
    assert not st['rejected']
    assert st['pending_retry'][0]['retries'] == 1


@pytest.mark.parametrize('duration', [120, 120.1, 5400])
def test_accepted_duration_boundaries_are_unchanged(duration):
    fc.validate_source_duration(duration)


@pytest.mark.parametrize('age,ready', [(0, False), (480, False), (1800, False), (1801, True)])
def test_network_retry_obeys_cooldown_for_same_source_across_crawlers(case, monkeypatch, age, ready):
    st, row, candidate = case
    fc._record_failure(st, candidate, TimeoutError('network timeout'))
    monkeypatch.setattr(fc.time, 'time', lambda: 10000 + age)
    assert bool(fc.pick([row, dict(row, id='other-crawler')], st, 10)) is ready
    assert not st['rejected']


def test_network_failures_keep_existing_three_attempt_limit(case, monkeypatch):
    st, row, candidate = case
    for attempt in range(1, 4):
        monkeypatch.setattr(fc.time, 'time', lambda: 10000 + attempt * 1801)
        fc._record_failure(st, candidate, ConnectionError('reset'))
    assert st['pending_retry'] == []
    assert len(st['rejected']) == 1
    assert fc.pick([row], st, 1) == []


def test_stale_retry_cannot_revive_a_terminally_rejected_source(case):
    st, row, candidate = case
    st['rejected'] = [dict(key=candidate['key'], video_id=candidate['video_id'])]
    st['pending_retry'] = [dict(candidate, ts=1, retries=1)]
    assert fc.pick([row], st, 1) == []


def test_regular_deploy_does_not_replay_historical_archive_edits():
    text = (ROOT / '.github/workflows/fc-production-deploy.yml').read_text()
    for name in ('原位更新用户已验收', '原位替换用户追加要求', '原位更新本次用户指出'):
        step = next(s for s in text.split('      - name: ') if s.startswith(name))
        assert "if: ${{ github.event_name == 'workflow_dispatch' && inputs.apply_archive_edits }}" in step
    inputs = text.split('      apply_archive_edits:', 1)[1].split('      refill:', 1)[0]
    assert 'default: false' in inputs

@pytest.mark.parametrize('mismatch', [
    'other_slug','not_main','wrong_workflow','cancelled','no_delivery','wrong_receipt',
    'empty','expired','partial','older','same_run','unknown_order','earlier_start','source'
])
def test_never_retire_a_render_verdict_on_unrelated_or_incomplete_evidence(mismatch):
    failed=dict(display_title='中文源出片 · example',id=100,workflow_id=1,conclusion='failure')
    rejected=dict(name='production-reject-example',created_at='2026-01-01T10:00:10Z')
    newer=dict(failed,id=200,conclusion='success',head_branch='main',event='workflow_dispatch',
               created_at='2026-01-01T10:05:00Z')
    delivery=dict(name='deliver-example',id=37,expired=False,workflow_run={'id':200},
                  size_in_bytes=85000,created_at='2026-01-01T10:20:00Z')
    def superseded():
        return fc._superseded_render_rejection(failed,rejected,[(newer,[delivery])])
    assert superseded()
    if mismatch=='other_slug':newer['display_title']='中文源出片 · another'
    if mismatch=='wrong_workflow':newer['workflow_id']=3
    if mismatch=='not_main':newer['head_branch']='work'
    if mismatch=='cancelled':newer['conclusion']='cancelled'
    if mismatch=='no_delivery':delivery['name']='debug-example'
    if mismatch=='wrong_receipt':delivery['workflow_run']={'id':201}
    if mismatch=='empty':delivery['size_in_bytes']=0
    if mismatch=='expired':delivery['expired']=True
    if mismatch=='partial':delivery.pop('created_at')
    if mismatch=='older':delivery['created_at']='2026-01-01T09:00:00Z'
    if mismatch=='same_run':newer['id']=failed['id']
    if mismatch=='unknown_order':rejected['created_at']=''
    if mismatch=='earlier_start':newer['created_at']='2026-01-01T10:00:00Z'
    if mismatch=='source':rejected['name']='source-reject-example'
    assert not superseded()


@pytest.mark.parametrize('reverse',[True,False])
def test_collect_preserves_later_same_slug_delivery_without_approving_it(case, monkeypatch, reverse):
    import zipfile
    st,_,_=case
    e=dict(slug='example',ts=1,source_url='https://example.invalid/source')
    st['dispatched']=[e]
    runs=[dict(display_title='中文源出片 · example',workflow_id=1,id=100,conclusion='failure'),
          dict(display_title='中文源出片 · example',workflow_id=1,id=200,conclusion='success',
               created_at='2026-01-01T10:05:00Z',head_branch='main',event='workflow_dispatch')]
    def gh(method,path,*args,**kwargs):
        assert method=='GET'
        if '/workflows/' in path:return dict(workflow_runs=runs[::-1] if reverse else runs)
        if '/100/' in path:
            return dict(artifacts=[dict(name='production-reject-example',created_at='2026-01-01T10:00:10Z',id=34)])
        return dict(artifacts=[dict(name='deliver-example',id=37,expired=False,size_in_bytes=1111,
                                    workflow_run={'id':200},created_at='2026-01-01T10:20:00Z')])
    def download(_,path,**kw):
        with zipfile.ZipFile(path,'w') as z:
            z.writestr('batch_report.json','{"slug":"example","accepted":0,"rejected":[{"reason":"framing"}]}')
    monkeypatch.setattr(fc,'gh',gh)
    monkeypatch.setattr(fc,'download_reviewed_zip',download)
    monkeypatch.setattr(fc,'_recover_preflight_failure',lambda *a:False)
    assert fc._collect_source_rejections(st)==0
    assert not e.get('failed') and not e.get('failure_evidence')
    assert not st['rejected'] and not st['published'] and not e.get('verified')
