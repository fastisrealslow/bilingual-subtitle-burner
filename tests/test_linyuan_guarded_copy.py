"""Production-only whole-copy retry and weight provenance."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'linyuan'))
import produce_cn as p
import text_runtime as runtime


@pytest.fixture
def primary(monkeypatch, tmp_path):
    for k, v in {
        'LINYUAN_AUTOMATIC_ONLY':'true', 'LINYUAN_AUTO_COPY_RETRY':'1',
        'REQUESTED_TEXT_MODEL':'default', 'TEXT_RUNTIME_UNAVAILABLE':'false'
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv('LINYUAN_TITLE_HANDOFF', raising=False)
    monkeypatch.setattr(p, 'LOCAL_LLM_MODEL', runtime.QWEN4_MODEL)
    monkeypatch.setattr(p, 'LOCAL_LLM_DIGEST', 'a'*64)
    monkeypatch.setattr(p, 'TEXT_BACKEND', 'local')
    def fail(*a, **kw):
        raise p.TitleDraftUnavailable('draft')
    monkeypatch.setattr(p, 'copywrite', fail)
    monkeypatch.setattr(p, '_fresh_copy_retry', lambda *a: pytest.fail('not eligible for retry'))
    return ([{'text':'原文'}], [0], '林园', '访谈', 'must-not-leak', tmp_path, '_1')


@pytest.mark.parametrize('key,value', [
    ('LINYUAN_AUTOMATIC_ONLY', 'false'), ('LINYUAN_AUTO_COPY_RETRY','0'),
    ('REQUESTED_TEXT_MODEL',runtime.QWEN4_MODEL), ('LINYUAN_TITLE_HANDOFF','manual.json'),
    ('TEXT_RUNTIME_UNAVAILABLE','true')])
def test_only_default_production(key,value,primary,monkeypatch):
    monkeypatch.setenv(key,value)
    with pytest.raises(p.TitleDraftUnavailable):
        p.copywrite_for_render(*primary)


@pytest.mark.parametrize('option', ['reviewed_title','reviewed_cover','prefer_reviewed_quote'])
def test_no_manual_inheritance(option,primary):
    with pytest.raises(p.TitleDraftUnavailable):
        p.copywrite_for_render(*primary,**{option:'x'})


@pytest.mark.parametrize('kind', [p.EditorialReviewUnavailable,p.VisualQualityError,p.PartDeadlineExceeded,ValueError])
def test_no_quality_or_deadline_bypass(primary,kind,monkeypatch):
    def fail(*a,**kw):
        raise kind('real error')
    monkeypatch.setattr(p,'copywrite',fail)
    with pytest.raises(kind):
        p.copywrite_for_render(*primary)


def test_success_never_retried_or_renamed(primary,monkeypatch):
    marker=object()
    monkeypatch.setattr(p,'copywrite',lambda *a,**kw:marker)
    assert p.copywrite_for_render(*primary) is marker
    assert p._clip_text_metadata({})['llm']==runtime.QWEN4_MODEL


def test_independent_retry_input(primary,monkeypatch):
    monkeypatch.setattr(p, '_fresh_copy_retry', lambda work,request:request)
    result=p.copywrite_for_render(*primary,story_evidence={'event':'anchor'},existing_titles=['先前视频'])
    assert result['story_evidence']=={'event':'anchor'} and result['sel']==[0]
    assert result['suffix']=='_1' and result['existing_titles']==['先前视频']
    assert 'must-not-leak' not in json.dumps(result)


@pytest.mark.parametrize('broken',[True,False])
def test_subprocess_identity_and_cleanup(primary,monkeypatch,tmp_path,broken):
    events=[]
    monkeypatch.setattr(p,'_qwen4_server',lambda action,timeout:events.append(action))
    monkeypatch.setattr(p,'_unload_retry_model',lambda:events.append('unloaded'))
    monkeypatch.setattr(p.shutil,'disk_usage',lambda path:SimpleNamespace(free=42*10**9))
    req=dict(cues=primary[0],sel=[0],speaker='林园',occasion='访谈',story_evidence=None)
    def run(cmd,env,timeout):
        events.append('run')
        work=Path(cmd[-1])
        assert (work/'request.json').is_file() and work!=tmp_path
        assert not env.get('LOCAL_LLM_SERVER_DIR') and 'GITHUB_TOKEN' not in env
        ident=dict(text_model=runtime.PREVIOUS_MODEL,text_backend='local',model_digest='b'*64,
            speaker='林园',occasion='访谈',transcript_sha256=p.editorial.text_digest('原文' if not broken else '其他'))
        (work/'result.json').write_text(json.dumps(dict(copy_identity=ident,title_quality_verified=True)))
    monkeypatch.setattr(p,'_run_retry_worker',run)
    if broken:
        with pytest.raises(p.EditorialReviewUnavailable):
            RETRY(tmp_path,req)
    else:
        answer=RETRY(tmp_path,req)
        meta=p._clip_text_metadata(answer)
        assert meta['llm']==runtime.PREVIOUS_MODEL and meta['model_digest']=='b'*64
        assert [r['accepted'] for r in answer['copy_attempts']]==[False,True]
        assert p.LOCAL_LLM_MODEL==runtime.QWEN4_MODEL
    assert events==['stop','run','unloaded']


RETRY=p._fresh_copy_retry


def test_space_check_never_touches_backend(primary,monkeypatch,tmp_path):
    monkeypatch.setattr(p.shutil,'disk_usage',lambda path:SimpleNamespace(free=0))
    with pytest.raises(p.EditorialReviewUnavailable,match='时间或空间'):
        RETRY(tmp_path,{})


def test_prompt_describes_bound_scope_and_real_review():
    assert p._bounded_copy_prompt('x',{'properties':{}})=='x'
    prompt=p._bounded_copy_prompt('x',{'properties':{'c_candidates':{}}},{'subjects':['甲公司'],'details':['产量']})
    assert '甲公司' in prompt and '产量' in prompt and '证据编号' in prompt
    review=p._bounded_copy_prompt('x',{'properties':{'reviews':{}}})
    assert 'b_question_premise' in review and 'c_reason' in review
    wf=ROOT/'.github/workflows'
    assert 'LINYUAN_AUTO_COPY_RETRY' in (wf/'linyuan-produce-cn.yml').read_text()
    for path in ('linyuan-automatic-preview.yml','linyuan-title-claim-check.yml'):
        assert 'LINYUAN_AUTO_COPY_RETRY' not in (wf/path).read_text()



def test_full_interview_has_no_whole_copy_retry(primary):
    with pytest.raises(p.TitleDraftUnavailable):
        p.copywrite_for_render(*primary[:-1], '_full', require_quote=False)


def test_pending_worker_blocks_primary_until_memory_released(monkeypatch):
    monkeypatch.setattr(p, '_retry_weights_pending', True)
    monkeypatch.setattr(p, '_check_qwen4', lambda:None)
    monkeypatch.setenv('LOCAL_LLM_SERVER_DIR','/test')
    calls=[]
    def unload():
        calls.append('unload')
        if len(calls)==1:
            raise OSError('still resident')
    monkeypatch.setattr(p,'_unload_retry_model', unload)
    monkeypatch.setattr(p.subprocess,'run', lambda *a,**k:calls.append('start'))
    with pytest.raises(p.LocalTextUnavailable, match='未确认备用'):
        p._qwen4_server('start', 60)
    assert p._retry_weights_pending and calls==['unload']
    p._qwen4_server('start', 60)
    assert not p._retry_weights_pending and calls==['unload','unload','start']
