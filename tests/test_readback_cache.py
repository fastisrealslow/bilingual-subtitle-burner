import hashlib
import json
from pathlib import Path
import sys
import wave

import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_readback as sr
import number_readback as nr


@pytest.fixture
def sample(monkeypatch,tmp_path):
    calls,src = [],tmp_path/'raw'
    src.write_bytes(b'original')
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    pcm = bytes(16000*2*30)
    (tmp_path/'asr_raw_chunks.json').write_text(json.dumps([
        dict(source_pcm_sha256=hashlib.sha256(pcm).hexdigest())]))
    def convert(cmd,**kwargs):
        calls.append('convert')
        with wave.open(cmd[-1],'wb') as w:
            w.setparams((1,2,16000,0,'NONE',''))
            w.writeframes(pcm)
    def decode(wav,obs,root):
        calls.append(len(obs))
        for r in obs:
            r.update(hash='d'*64,sv='raw',para='second')
    monkeypatch.setattr(sr.subprocess,'run',convert)
    monkeypatch.setattr(sr,'_decode',decode)
    def read(lo=5,text='原文',work=tmp_path):
        return sr.observe(src,[dict(start=lo,end=9,text=text)],
                          [dict(quote=text,reason='原声')],work,sha,calls.append)
    yield calls,read,src
    sr._session.cache_clear()


def test_only_raw_evidence_reused(sample):
    calls,read,_=sample
    first=read()
    first['obs'][0].update(sv='untrusted',approved=True)
    second=read(text='新文字')
    assert first['transcript_sha256']!=second['transcript_sha256']
    assert second['obs'][0]['sv']=='raw' and 'approved' not in second['obs'][0]
    assert calls==['convert','source_readback',2]
    read(6)
    assert calls==['convert','source_readback',2,'source_readback',2]


def test_mixed_hits_and_invalidation(sample,monkeypatch,tmp_path):
    calls,read,src=sample
    read(1)
    read(2)
    assert calls==['convert','source_readback',2,'source_readback',1]
    monkeypatch.setitem(nr.MODELS,'sv',('revision','a'*64))
    read(2)
    monkeypatch.setattr(sr,'asr_args',lambda *_:['-ac','1','-af','anull'])
    read(2)
    path=tmp_path/'other'
    path.mkdir()
    chunks=tmp_path/'asr_raw_chunks.json'
    (path/chunks.name).write_bytes(chunks.read_bytes())
    read(2,work=path)
    assert calls.count('convert')==4 and calls.count(2)==4
    (path/chunks.name).write_text(json.dumps([dict(source_pcm_sha256='e'*64)]))
    with pytest.raises(ValueError,match='audio changed'):
        read(2,work=path)
    src.write_bytes(b'modified')
    with pytest.raises(ValueError,match='Source changed'):
        read(2)


def test_failed_decode_must_retry(sample,monkeypatch):
    calls,read,_=sample
    with monkeypatch.context() as m:
        def fail(*a):raise RuntimeError('decoder timeout')
        m.setattr(sr,'_decode',fail)
        with pytest.raises(RuntimeError):read()
    assert read()['obs'][1]['para']=='second'
    assert calls==['convert','source_readback','source_readback',2]
