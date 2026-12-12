import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from prepare_asr_runtime import ASR_MODELS,isolate_previous_model


def test_only_incompatible_local_same_mother_moves(tmp_path,monkeypatch):
    monkeypatch.delenv('QWEN3_EVIDENCE_DIR',raising=False)
    old,new=ASR_MODELS
    choice=dict(backend='qwen3',source_sha256='a'*64,asr_model_id=new,
        model_revisions=dict(asr=ASR_MODELS[new],aligner='align'))
    path=tmp_path/'source_quality.json'
    output=tmp_path/'qwen_cpu'/'aligned.json'
    output.parent.mkdir()
    def record(model,digest):
        output.write_text(json.dumps(dict(source_video_sha256=digest,model_id=model,
            model_revision=ASR_MODELS[model],alignment=dict(model_revision='align'))))
    record(new,'a'*64)
    assert not isolate_previous_model(path,choice)
    record(old,'b'*64)
    assert not isolate_previous_model(path,choice)
    record(old,'a'*64)
    monkeypatch.setenv('QWEN3_EVIDENCE_DIR',str(output.parent))
    assert not isolate_previous_model(path,choice)
    monkeypatch.delenv('QWEN3_EVIDENCE_DIR')
    data=output.read_bytes()
    assert isolate_previous_model(path,choice)
    assert not output.exists()
    assert next(tmp_path.glob('previous-model-*/qwen_cpu/aligned.json')).read_bytes()==data
    assert not isolate_previous_model(path,choice)
