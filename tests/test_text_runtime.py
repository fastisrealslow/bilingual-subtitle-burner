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
