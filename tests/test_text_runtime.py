"""Offline regression checks for text weights, old handoffs and ASR isolation."""
import hashlib
import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import produce_cn as p
import text_runtime as runtime
import title_handoff
import transcript_audit

A, B = 'a' * 64, 'b' * 64


def test_model_selection_and_digest_format():
    assert runtime.resolve_model('  ') == runtime.DEFAULT_MODEL
    assert runtime.PREVIOUS_MODEL == 'qwen3.5:9b'
    for name in ('qwen3:4b', 'qwen3:4b-instruct-2507-q4_K_M', 'qwen3:8b',
                 'qwen3.5:9b', 'qwen3.5:9b-q8_0', 'gemma4:12b-it-qat', 'gemma4:12b-it-q4_K_M'):
        assert runtime.resolve_model(name) == name
    with pytest.raises(ValueError):
        runtime.resolve_model('unspecified:latest')
    assert runtime.normalize_digest('sha256:' + A.upper()) == A
    assert runtime.normalize_digest('') is None
    with pytest.raises(ValueError):
        runtime.normalize_digest('sha256:abc')


def test_weight_cache_isolated_without_changing_seed_or_asr(monkeypatch, tmp_path):
    monkeypatch.setattr(p, 'BASE', tmp_path)
    monkeypatch.setattr(p, 'TEXT_BACKEND', 'local')
    monkeypatch.setattr(p, 'LOCAL_LLM_MODEL', runtime.PREVIOUS_MODEL)
    monkeypatch.setattr(p, 'ASR_BACKEND', 'sensevoice')
    monkeypatch.setattr(p, 'SENSEVOICE_DIR', str(tmp_path))
    monkeypatch.delenv('TEXT_RUNTIME_UNAVAILABLE', raising=False)
    source = tmp_path / 'source.mp4'
    source.write_bytes(b'unchanged')
    original = p._asr_cache_identity(source)
    calls = []

    def reply(request, **kwargs):
        calls.append(json.loads(request.data))
        return io.BytesIO(json.dumps(dict(done_reason='stop', message=dict(content=str(len(calls))))).encode())

    monkeypatch.setattr(p.urllib.request, 'urlopen', reply)
    messages = [dict(role='user', content='一段原文')]
    for digest, result in [(None, '1'), (A, '2'), (B, '3'), (A, '2'), (None, '1')]:
        monkeypatch.setattr(p, 'LOCAL_LLM_DIGEST', digest)
        assert p.llm(messages, '') == result
        assert p._asr_cache_identity(source) == original
    key = dict(backend='local', model=runtime.PREVIOUS_MODEL, runtime_version=4,
               m=messages, t=.3, mt=2000, schema=None)
    old = hashlib.sha256(json.dumps(key, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert len(calls) == 3 and {c['options']['seed'] for c in calls} == {int(old[:8], 16) & 0x7fffffff}
    assert all(c['think'] is False for c in calls)
    files = list((tmp_path / '.llm_cache').glob('*.json'))
    assert len(files) == 3
    assert {json.loads(f.read_text()).get('model_digest') for f in files} == {None, A, B}
    path = next(f for f in files if json.loads(f.read_text()).get('model_digest') == A)
    row = json.loads(path.read_text())
    assert row['model'] == runtime.PREVIOUS_MODEL and row['think'] is False
    path.write_text(json.dumps(dict(row, model_digest=B)))
    monkeypatch.setattr(p, 'LOCAL_LLM_DIGEST', A)
    assert p.llm(messages, '') == '4'


def test_old_title_handoff_requires_the_exact_top_level_digest(tmp_path):
    path = tmp_path / 'title.json'
    old = dict(text_backend='local', text_model='qwen3.5:9b', transcript_sha256=B)
    row = dict(status='generated', experiment_valid=True, source_sha256=A, transcript_sha256=B,
               model_digest=A, result=dict(copy_identity=old, title_quality_verified=True))
    path.write_text(json.dumps(row))
    current = dict(old, model_digest=A)
    result, proof = title_handoff.load_result(path, current, A, A)
    assert result['copy_identity'] == current and proof['model_digest'] == A
    with pytest.raises(ValueError):
        title_handoff.load_result(path, dict(old, model_digest=B), A, B)


def test_transcript_audit_is_not_an_asr_cache(tmp_path):
    calls = []

    def call(*args):
        calls.append(True)
        return json.dumps(dict(verdict='clear', issues=[], explanation='完整原文无疑点'))

    for digest in (A, A, B, None):
        proof = transcript_audit.review('企业现金流充足。', '林园', runtime.PREVIOUS_MODEL, call,
                                        tmp_path / 'audit.json', model_digest=digest)
        assert proof.get('model_digest') == digest
    assert len(calls) == 3


def test_title_checkpoint_reused_only_with_identical_weights(tmp_path, monkeypatch):
    import title_rewrite
    monkeypatch.setattr(p, 'TEXT_BACKEND', 'local')
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY', 'true')
    monkeypatch.delenv('LINYUAN_TITLE_HANDOFF', raising=False)
    text = '我们锁定医药赛道，别的不搞。'
    generate = title_rewrite.generate
    calls = []

    def draft(*args, **kwargs):
        calls.append(p.LOCAL_LLM_DIGEST)
        return generate(text)

    monkeypatch.setattr(title_rewrite, 'generate', draft)
    for digest in (A, A, B):
        monkeypatch.setattr(p, 'LOCAL_LLM_DIGEST', digest)
        result = p.copywrite([dict(text=text, start=0, end=30)], [0], '林园', '', None, tmp_path)
        assert result['copy_identity']['model_digest'] == digest
    assert calls == [A, B]


@pytest.fixture
def qwen4(monkeypatch, tmp_path):
    assert runtime.resolve_model(runtime.QWEN4_MODEL) == 'unsloth/Qwen4-35B-A3B-GGUF'
    monkeypatch.setattr(p, 'BASE', tmp_path)
    monkeypatch.setattr(p, 'TEXT_BACKEND', 'local')
    monkeypatch.setattr(p, 'LOCAL_LLM_MODEL', runtime.QWEN4_MODEL)
    monkeypatch.setattr(p, 'LOCAL_LLM_URL', runtime.QWEN4_URL)
    monkeypatch.setattr(p, 'LOCAL_LLM_DIGEST', A)
    monkeypatch.setenv('LOCAL_LLM_SERVER_DIR', str(tmp_path))
    monkeypatch.delenv('TEXT_RUNTIME_UNAVAILABLE', raising=False)
    monkeypatch.setattr(p.urllib.request, 'urlopen', lambda *a, **kw: pytest.fail('wrong backend'))
    events = []
    reply = dict(model=runtime.QWEN4_MODEL, usage=dict(prompt_tokens=15, completion_tokens=4),
                 choices=[dict(finish_reason='stop', message=dict(content='{"ok":true}'))])

    def control(cmd, *, check, env, timeout):
        assert cmd[0] == sys.executable and Path(cmd[1]).name == 'prepare_linyuan_text.py'
        assert check and env['LOCAL_LLM_MODEL'] == runtime.QWEN4_MODEL
        assert env['LOCAL_LLM_DIGEST'] == p.LOCAL_LLM_DIGEST
        assert 0 < timeout <= (420 if cmd[-1] == 'start' else 60)
        events.append(cmd[-1])

    class Local:
        def __init__(self, host, port, *, timeout):
            assert (host, port) == ('127.0.0.1', 8080)
            assert 0 < timeout <= 1800

        def request(self, method, path, payload, headers):
            assert (method, path) == ('POST', '/v1/chat/completions')
            assert headers == {'Content-Type': 'application/json'}
            events.append(json.loads(payload))

        def getresponse(self):
            response = io.BytesIO(json.dumps(reply).encode())
            response.status = reply.get('status', 200)
            return response

        def close(self):
            events.append('closed')

    monkeypatch.setattr(runtime.http.client, 'HTTPConnection', Local)
    monkeypatch.setattr(p.subprocess, 'run', control)
    return events, reply


@pytest.mark.parametrize('asr', ['Qwen/Qwen3-ASR-0.6B', 'Qwen/Qwen3-ASR-1.7B'])
def test_qwen4_cpu_releases_then_starts_only_on_cache_miss(qwen4, monkeypatch, asr):
    events, _ = qwen4
    messages = [dict(role='user', content='复核完整选题')]
    schema = dict(type='object', properties=dict(ok=dict(type='boolean')))
    options = dict(temperature=.35, max_tokens=2300, response_schema=schema)
    p.release_local_text_weights_for_asr(asr)
    assert events == ['stop']
    assert p.llm(messages, '', **options) == '{"ok":true}'
    expected = runtime.request_hash(dict(backend='local', model=runtime.QWEN4_MODEL, runtime_version=4,
                                         m=messages, t=.35, mt=2300, schema=schema))
    assert events == ['stop', 'start', dict(
        model=runtime.QWEN4_MODEL, messages=messages, stream=False, temperature=.35,
        max_tokens=2300, seed=int(expected[:8], 16) & 0x7fffffff,
        chat_template_kwargs=dict(enable_thinking=False, reasoning_effort='off'),
        response_format=dict(type='json_schema', json_schema=dict(name='answer', strict=True, schema=schema))
    ), 'closed']
    events.clear()
    p.release_local_text_weights_for_asr(asr)
    assert p.llm(messages, '', **options) == '{"ok":true}'
    assert events == ['stop']
    monkeypatch.setattr(p, 'LOCAL_LLM_DIGEST', B)
    p.llm(messages, '', **options)
    assert events[1] == 'start' and events[2]['seed'] == int(expected[:8], 16) & 0x7fffffff
    p.llm(messages, '')
    assert events[-2]['response_format'] == dict(type='json_object')


@pytest.mark.parametrize('failure', ['redirect', 'empty', 'length', 'wrong-model', 'thinking',
                                     'endpoint', 'no-digest', 'cloud', 'no-dir', 'start-failed'])
def test_qwen4_never_falls_back_or_caches_incomplete_results(qwen4, monkeypatch, tmp_path, failure):
    events, reply = qwen4
    if failure == 'redirect':
        reply['status'] = 302
    if failure == 'empty':
        reply['choices'][0]['message']['content'] = ' '
    if failure == 'length':
        reply['choices'][0]['finish_reason'] = 'length'
    if failure == 'wrong-model':
        reply['model'] = 'other'
    if failure == 'thinking':
        reply['choices'][0]['message']['reasoning_content'] = 'unexpected'
    if failure == 'endpoint':
        monkeypatch.setattr(p, 'LOCAL_LLM_URL', 'http://127.0.0.1:8080/other')
    if failure == 'no-digest':
        monkeypatch.setattr(p, 'LOCAL_LLM_DIGEST', None)
    if failure == 'cloud':
        monkeypatch.setattr(p, 'TEXT_BACKEND', 'siliconflow')
    if failure == 'no-dir':
        monkeypatch.delenv('LOCAL_LLM_SERVER_DIR')
    if failure == 'start-failed':
        def fail(*args, **kwargs):
            raise OSError('server unavailable')
        monkeypatch.setattr(p.subprocess, 'run', fail)
    with pytest.raises(p.LocalTextUnavailable):
        p.llm([dict(role='user', content='测试')], '')
    if failure in ('endpoint', 'no-digest', 'cloud', 'no-dir', 'start-failed'):
        assert not events
    assert not list((tmp_path / '.llm_cache').glob('*.json'))


def test_standalone_cli_has_no_managed_gguf_server(monkeypatch):
    monkeypatch.setattr(runtime, "DEFAULT_MODEL", runtime.QWEN4_MODEL)
    assert runtime.local_model(None) == runtime.PREVIOUS_MODEL
    assert runtime.local_model(runtime.QWEN4_MODEL) == runtime.QWEN4_MODEL
    assert runtime.local_model(" test:explicit ") == "test:explicit"
