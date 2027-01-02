import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from source_profile import load_source_profile, ROOT
from source_profile_review import initialize
from source_profile_media import native_command, preflight, run_media_review

MUNGER=load_source_profile('munger')
LINYUAN=load_source_profile('linyuan')


@pytest.fixture(scope='module')
def sample(tmp_path_factory):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('native media tools unavailable')
    path=tmp_path_factory.mktemp('profile-media')/'fixture.mp4'
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=c=black:s=640x480:r=2',
        '-f','lavfi','-i','anullsrc=r=16000:cl=mono','-t','604',
        '-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',
        '-c:a','aac',str(path)],check=True,timeout=120)
    evidence=dict(profile='munger',source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        acquisition='synthetic_fixture',explicit_restriction=False,internal_processing_allowed=True)
    return path,evidence


def test_profile_language_and_native_adapter_are_distinct():
    assert (MUNGER.source_language,MUNGER.native_adapter)==('en','bilingual-existing')
    assert (LINYUAN.source_language,LINYUAN.native_adapter)==('zh','linyuan-cn')


def test_actual_native_media_gate_and_one_profile_entry(tmp_path,sample):
    source,evidence=sample
    base=initialize(tmp_path/'m',MUNGER)
    receipt=run_media_review(base,source,evidence,MUNGER)
    assert receipt['source_media']['duration']>=600
    assert receipt['source_media']['dimensions']==[640,480]
    assert receipt['source_media']['video_streams'] and receipt['source_media']['audio_streams']
    assert receipt['synthetic_fixture'] and receipt['status']=='media_preflight_passed'
    assert not receipt['publish_allowed'] and not receipt['rights_approved']
    assert not receipt['production_equivalent'] and not receipt['production_dispatch']
    assert 'videos' not in receipt
    assert json.loads((base/'local-preview'/evidence['source_sha256']/'preflight-receipt.json').read_text())==receipt
    assert json.loads((base/'bilibili_seeds.json').read_text())['seeds']==[]
    assert not (base/'deliver').exists()
    argv=native_command(source,base/'new-render',MUNGER,4)
    assert argv[argv.index('--source')+1]==str(source)
    assert argv[argv.index('--language')+1]=='en' and argv[argv.index('--speaker')+1]=='芒格'
    assert argv[argv.index('--episodes')+1]=='4' and '--strict-highlights' in argv
    assert '--no-vlm' not in argv and '--cover-allow-unverified' not in argv
    assert '--no-llm-cache' in argv
    other=initialize(tmp_path/'l',LINYUAN)
    assert run_media_review(other,source,dict(evidence,profile='linyuan'),LINYUAN,1)['source_language']=='zh'
    with pytest.raises(ValueError,match='Chinese production adapter'):
        native_command(source,other,LINYUAN,1)
    with pytest.raises(ValueError,match='workspace profile mismatch'):
        run_media_review(other,source,evidence,MUNGER)


def test_permission_identity_and_duration_fail_closed(tmp_path,sample,monkeypatch):
    source,evidence=sample
    base=initialize(tmp_path/'m',MUNGER)
    for update in (dict(profile='linyuan'),dict(source_sha256='0'*64),
                   dict(acquisition='metadata_only'),dict(explicit_restriction=True),
                   dict(internal_processing_allowed=False)):
        with pytest.raises(ValueError):
            run_media_review(base,source,dict(evidence,**update),MUNGER)
    with pytest.raises(ValueError,match='synthetic fixtures'):
        run_media_review(base,source,evidence,MUNGER,execute=True)
    with pytest.raises(ValueError,match='historical edited output'):
        run_media_review(base,source,dict(evidence,acquisition='historical_project_artifact'),MUNGER,execute=True)
    real=dict(evidence,acquisition='user_provided_for_processing')
    with pytest.raises(ValueError,match='external model processing'):
        run_media_review(base,source,real,MUNGER,execute=True)
    monkeypatch.delenv('GITHUB_ACTIONS',raising=False)
    monkeypatch.delenv('SILICONFLOW_API_KEY',raising=False)
    with pytest.raises(ValueError,match='native model runtime unavailable'):
        run_media_review(base,source,dict(real,model_processing_allowed=True),MUNGER,execute=True)
    monkeypatch.setenv('GITHUB_ACTIONS','true')
    with pytest.raises(ValueError,match='real media must not enter public Actions'):
        run_media_review(base,source,real,MUNGER)
    bad=tmp_path/'no-media.mp4';bad.write_bytes(b'not a video')
    with pytest.raises(RuntimeError):
        preflight(bad,dict(evidence,source_sha256=hashlib.sha256(bad.read_bytes()).hexdigest()),MUNGER)
    assert not (base/'local-preview').exists()


def test_cli_same_profile_uses_media_without_provider_calls(tmp_path,sample):
    source,evidence=sample
    ev=tmp_path/'evidence.json';ev.write_text(json.dumps(evidence))
    args=[sys.executable,str(ROOT/'source_profile_review.py'),'--profile','munger',
          '--workspace',str(tmp_path/'m'),'--local-video',str(source),'--evidence',str(ev)]
    out=subprocess.run(args,check=True,capture_output=True,text=True,timeout=30)
    receipt=json.loads(out.stdout)
    assert receipt['status']=='media_preflight_passed' and not receipt['production_dispatch']
    assert not (tmp_path/'m'/'seed_growth_report.json').exists()
    bad=subprocess.run(args+['--live'],capture_output=True,text=True,timeout=30)
    assert bad.returncode!=0
