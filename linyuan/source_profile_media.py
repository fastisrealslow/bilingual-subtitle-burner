"""Evidence-bound, private media intake for the same discovery profile.

Use the existing media gate and native bilingual producer. No URL fetching,
publishing, public release or reuse of a production account. A metadata row
or title is not proof of actual video, speaker identity or reuse rights.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from ci_fetch_bilibili import validate_media, validate_expected_duration
from source_profile import ROOT, require_review_workspace

REPO = ROOT.parent
ACQUISITIONS = {'user_provided_for_processing','publisher_permitted_download','synthetic_fixture','historical_project_artifact'}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def preflight(source, evidence, profile, count=4):
    source=Path(source)
    if type(count) is not int or not 1 <= count <= 4:
        raise ValueError('review episode count 1..4 required')
    if not source.is_absolute() or source.is_symlink() or not source.is_file():
        raise ValueError('local regular source file required; no URL fetching')
    if source.resolve()!=source or source==REPO or REPO in source.parents:
        raise ValueError('source must be outside the production checkout')
    sha=evidence.get('source_sha256')
    if (evidence.get('profile')!=profile.id or not isinstance(sha,str)
            or not re.fullmatch(r'[0-9a-f]{64}',sha) or sha!=digest(source)):
        raise ValueError('source identity/evidence mismatch')
    acquisition=evidence.get('acquisition')
    if acquisition not in ACQUISITIONS:
        raise ValueError('no permitted local source acquisition')
    if (evidence.get('explicit_restriction') is not False or
            evidence.get('internal_processing_allowed') is not True):
        raise ValueError('source restriction or missing internal processing permission')
    if os.environ.get('GITHUB_ACTIONS')=='true' and acquisition!='synthetic_fixture':
        raise ValueError('real media must not enter public Actions review')
    proof=validate_media(source)
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
        'stream=codec_type,width,height','-of','json',str(source)],text=True,timeout=30))
    v=[s for s in info.get('streams',[]) if s.get('codec_type')=='video']
    if not v or min(v[0].get('width',0),v[0].get('height',0))<480:
        raise ValueError('source short edge below 480px')
    duration=proof['duration']
    if not math.isfinite(duration) or duration<(150*count if profile.native_adapter=='bilingual-existing' else 20):
        raise ValueError('source too short for requested native review')
    if 'expected_duration_sec' in evidence:
        expected=evidence['expected_duration_sec']
        if type(expected) not in (int,float) or not math.isfinite(expected) or expected<=0:
            raise ValueError('invalid expected duration')
        validate_expected_duration(duration,expected)
    return dict(proof,dimensions=[v[0]['width'],v[0]['height']],source_sha256=sha)


def native_command(source, dest, profile, count):
    if profile.native_adapter!='bilingual-existing':
        raise ValueError('Chinese production adapter remains unchanged; isolated media review only')
    return [sys.executable,str(REPO/'produce.py'),'--source',str(source),
            '--slug',f'{profile.id}-private-review','--speaker',profile.display_name,
            '--language',profile.source_language,'--episodes',str(count),'--strict-highlights',
            '--sub-mode','both','--work',str(dest/'work'),'--out',str(dest/'deliver'),
            '--no-llm-cache']


def run_media_review(base, source, evidence, profile, count=4, *, execute=False):
    base=require_review_workspace(base,profile)
    source=Path(source)
    if execute:
        if profile.native_adapter!='bilingual-existing':
            raise ValueError('Chinese production adapter remains unchanged; no review rendering')
        if evidence.get('acquisition')=='synthetic_fixture':
            raise ValueError('synthetic fixtures cannot enter real-person rendering')
        if evidence.get('acquisition')=='historical_project_artifact':
            raise ValueError('historical edited output is not a new original source')
        if evidence.get('model_processing_allowed') is not True:
            raise ValueError('external model processing not authorized for this source')
        if os.environ.get('GITHUB_ACTIONS')=='true':
            raise ValueError('private review rendering may not run in public Actions')
        if not os.environ.get('SILICONFLOW_API_KEY','').strip():
            raise ValueError('existing native model runtime unavailable')
    media=preflight(source,evidence,profile,count)
    dest=base/'local-preview'/media['source_sha256']
    receipt=dict(profile=profile.id,source_language=profile.source_language,
                 native_adapter=profile.native_adapter,source_media=media,
                 episodes_requested=count,production_dispatch=False,publish_allowed=False,
                 rights_approved=False,production_equivalent=False,
                 speaker_verification='requires explicit identity and editorial review',
                 acquisition=evidence['acquisition'],
                 synthetic_fixture=evidence['acquisition']=='synthetic_fixture',
                 status='historical_media_preflight_passed' if evidence['acquisition']=='historical_project_artifact' else 'media_preflight_passed')
    # Only durable review receipts, never source/media evidence text or raw paths.
    dest.mkdir(parents=True,exist_ok=True)
    if execute:
        render=dest/'render'
        render.mkdir(exist_ok=False)  # unique result; don't silently reuse failed/old output
        source_copy=render/('source'+source.suffix)
        shutil.copyfile(source,source_copy)
        if digest(source_copy)!=media['source_sha256']:
            raise ValueError('source changed during intake')
        command=native_command(source_copy,render,profile,count)
        subprocess.run(command,cwd=REPO,check=True)
        root=render/'deliver'/f'{profile.id}-private-review'
        videos=[]
        for i in range(1,count+1):
            ep=root if count==1 else root/f'ep{i:02d}'
            path=ep/'final.mp4'
            proof=validate_media(path)
            for filename in ('meta.json','cover_16x9.jpg','cover_9x16.jpg'):
                if not (ep/filename).is_file():
                    raise RuntimeError('native review output incomplete')
            videos.append(dict(episode=i,sha256=digest(path),duration=proof['duration']))
        receipt.update(status='native_rendered_requires_identity_and_editorial_review',
                       videos=videos)
    # Preserve render receipts when subsequently running preflight again.
    receipt_file=dest/('render-receipt.json' if execute else 'preflight-receipt.json')
    tmp=receipt_file.with_suffix('.tmp')
    tmp.write_text(json.dumps(receipt,ensure_ascii=False,indent=2))
    tmp.replace(receipt_file)
    return receipt
