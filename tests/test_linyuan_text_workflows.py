"""Local-only workflow checks. No Ollama server or network needed."""
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'scripts'), str(ROOT/'linyuan')]
import prepare_linyuan_text as runner
import reuse_title_verification as reuse
import text_runtime as runtime

DIGEST = 'a'*64


@pytest.mark.parametrize('model,quant', [
    ('qwen3.5:9b-q8_0', 'Q8_0'), ('gemma4:12b-it-qat', 'Q4_0'),
    ('gemma4:12b-it-q4_K_M', 'Q4_K_M'), ('qwen3.5:9b', 'Q4_K_M'),
    ('qwen3:4b-instruct-2507-q4_K_M', 'Q4_K_M'), ('qwen3:8b', 'Q4_K_M'), ('qwen3:4b', 'Q4_K_M'),
])
def test_exact_pull_warmup_and_actual_digest(monkeypatch, model, quant):
    pulls = []
    monkeypatch.setattr(runner.subprocess, 'run', lambda cmd, **kw: pulls.append(cmd))
    def api(path, data=None):
        if path == 'chat':
            assert data['model'] == model and data['think'] is False
            assert data['options']['num_ctx'] == 16384
            return dict(model=model, done=True, message=dict(content='OK'))
        assert path == 'tags'
        return dict(models=[dict(name=model.lower(), digest='sha256:'+DIGEST,
                                 details=dict(quantization_level=quant))])
    monkeypatch.setattr(runner, 'api', api)
    assert runner.prepare(model) == dict(RUN_TEXT_MODEL=model, LOCAL_LLM_MODEL=model,
                                         LOCAL_LLM_DIGEST=DIGEST, LOCAL_LLM_QUANTIZATION=quant)
    assert pulls == [['ollama', 'pull', model]]


@pytest.mark.parametrize('bad', ['wrong-model', 'invalid-digest', 'wrong-quant', 'empty'])
def test_failed_warmup_cannot_certify_a_model(monkeypatch, bad):
    model = 'gemma4:12b-it-qat'
    monkeypatch.setattr(runner.subprocess, 'run', lambda *a, **kw: None)
    def api(path, data=None):
        if path == 'chat':
            return dict(model='qwen3:8b' if bad == 'wrong-model' else model, done=True,
                        message=dict(content=' ' if bad == 'empty' else 'ok'))
        return dict(models=[dict(name=model, digest='x' if bad == 'invalid-digest' else DIGEST,
            details=dict(quantization_level='Q8_0' if bad == 'wrong-quant' else 'Q4_0'))])
    monkeypatch.setattr(runner, 'api', api)
    with pytest.raises(ValueError):
        runner.prepare(model)


@pytest.mark.parametrize('stage,requested,allow', [('production','default',True),
    ('production','gemma4:12b-it-qat',False), ('verify','default',False)])
def test_only_automatic_production_can_fall_back(monkeypatch, tmp_path, stage, requested, allow):
    model = 'gemma4:12b-it-qat'
    monkeypatch.setattr(runtime, 'DEFAULT_MODEL', model)
    monkeypatch.setattr(sys, 'argv', ['prepare', stage])
    monkeypatch.setenv('REQUESTED_TEXT_MODEL', requested)
    monkeypatch.setenv('GITHUB_ENV', str(tmp_path/'env'))
    monkeypatch.delenv('RUNNER_TEMP', raising=False)
    calls = []
    def warm(value):
        calls.append(value)
        if value == model:
            raise subprocess.CalledProcessError(1, 'ollama')
        return DIGEST, 'Q4_K_M'
    monkeypatch.setattr(runner, 'warm', warm)
    if not allow:
        with pytest.raises(subprocess.CalledProcessError):
            runner.main()
        assert calls == [model] and not (tmp_path/'env').exists()
    else:
        runner.main()
        values = dict(line.split('=', 1) for line in (tmp_path/'env').read_text().splitlines())
        assert calls == [model, runtime.PREVIOUS_MODEL]
        assert values['RUN_TEXT_MODEL'] == values['LOCAL_LLM_MODEL'] == runtime.PREVIOUS_MODEL
        assert values['LOCAL_LLM_DIGEST'] == DIGEST


@pytest.mark.parametrize('change', [dict(think=True), dict(think=0), dict(model_digest='b'*64),
                                    dict(model='qwen3:8b'), dict(model_digest=None)])
@pytest.mark.parametrize('where', ['raw', 'report'])
def test_proof_rejects_inconsistent_weight_or_mode(tmp_path, change, where):
    identity = dict(model='qwen3.5:9b', model_digest=DIGEST, think=False)
    raw, report = identity.copy(), identity.copy()
    (raw if where=='raw' else report).update(change)
    cache = tmp_path/'linyuan/.llm_cache'
    cache.mkdir(parents=True)
    (cache/'a.json').write_text(json.dumps(dict(backend='local',content='ok',**raw)))
    (tmp_path/'title-claim-verification.json').write_text(json.dumps([dict(runtime=report)]))
    with pytest.raises(ValueError):
        reuse.verify_runtime(tmp_path, identity['model'], DIGEST)


def test_workflow_defaults_are_shared_and_verification_never_falls_back():
    for name, job, stage in [('linyuan-produce-cn','produce','production'),
                             ('linyuan-title-claim-check','check','verify')]:
        text = (ROOT/'.github/workflows'/f'{name}.yml').read_text()
        doc = yaml.safe_load(text)
        triggers = doc.get('on', doc.get(True))
        choice = triggers['workflow_dispatch']['inputs']['local_text_model']
        assert choice['default'] == 'default'
        assert set(choice['options']) == {'default', *runtime.SUPPORTED_MODELS}
        assert doc['env']['REQUESTED_TEXT_MODEL'] == "${{ inputs.local_text_model || 'default' }}"
        steps = doc['jobs'][job]['steps']
        warm = next(s for s in steps if s.get('id')=='local_text')
        assert f'prepare_linyuan_text.py {stage}' in warm['run']
        assert bool(warm.get('continue-on-error')) == (stage == 'production')
        if stage == 'verify':
            caches=[s for s in steps if s.get("uses")=="actions/cache@v4" and "ollama" in s["with"]["key"]]
            assert len(caches)==2 and all(s["if"]==f"env.RUN_TEXT_MODEL != '{runtime.QWEN4_MODEL}'" for s in caches)
            assert warm["run"].index(f'"$RUN_TEXT_MODEL" = "{runtime.QWEN4_MODEL}"') < warm["run"].index("ollama serve")
            assert "exec python scripts/prepare_linyuan_text.py verify" in warm["run"]
            assert triggers['workflow_call']['inputs']['local_text_model']['default'] == 'default'
            assert steps.index(warm) < next(i for i,s in enumerate(steps) if s.get('id')=='prior_check')
            assert 'verify_runtime(' in text and 'prepare_linyuan_text.py production' not in text
        else:
            assert text.count('key: llm-cn-v5-${{ env.LOCAL_LLM_DIGEST }}-') == 2


def test_two_passing_reports_with_different_weights_cannot_merge(tmp_path):
    from test_linyuan_title_proof_reuse import fixture_rows
    model = runtime.DEFAULT_MODEL
    for i, row in enumerate(fixture_rows()):
        identity = dict(model=model, model_digest='ab'[i]*64, think=False)
        row['copy_identity'] = dict(text_backend='local', text_model=model, model_digest='ab'[i]*64)
        case = tmp_path/'cases'/str(i)
        cache = case/'linyuan/.llm_cache'
        cache.mkdir(parents=True)
        (cache/'proof.json').write_text(json.dumps(dict(backend='local', content='ok', **identity)))
        (case/'title-claim-verification.json').write_text(json.dumps([dict(row, runtime=identity)]))
    with pytest.raises(ValueError, match='digest'):
        reuse.merge_reports(tmp_path/'cases', tmp_path/'combined', ROOT)
    assert not (tmp_path/'combined').exists()
