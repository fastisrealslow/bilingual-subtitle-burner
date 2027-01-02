"""Private four-episode review using existing media validation and produce.py.

No URL fetcher, release, public Action or account credentials. Inputs are local
files supplied or obtained via a permitted source. This is not a publication gate.
"""
from __future__ import annotations
import argparse, hashlib, json, math, os, re, subprocess, sys
from pathlib import Path

REPO=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(REPO),str(REPO/'linyuan')]
from ci_fetch_bilibili import validate_media
from person_profiles.engine import load_profile


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def preflight(source, evidence, profile, count=4):
    if profile.native_adapter!='bilingual-existing' or not 1<=count<=4:
        raise ValueError('unsupported review adapter/count')
    if not source.is_absolute() or source.is_symlink() or not source.is_file():
        raise ValueError('local regular video file required; no URL fetching')
    if evidence.get('profile')!=profile.id or evidence.get('source_sha256')!=digest(source):
        raise ValueError('source identity/evidence mismatch')
    if evidence.get('acquisition') not in ('user_provided_for_processing','publisher_permitted_download','synthetic_fixture'):
        raise ValueError('no permitted local source acquisition')
    if evidence.get('explicit_restriction') is not False or evidence.get('internal_processing_allowed') is not True:
        raise ValueError('source has a restriction or no internal processing permission')
    media=validate_media(source)
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,width,height','-of','json',str(source)],text=True,timeout=30))
    visual=[v for v in info['streams'] if v['codec_type']=='video']
    if not visual or min(visual[0]['width'],visual[0]['height'])<480:
        raise ValueError('source short edge below 480 px')
    if not math.isfinite(media['duration']) or media['duration']<150*count:
        raise ValueError('source too short for strict non-overlapping 150 sec episode groups')
    return dict(media,dimensions=[visual[0]['width'],visual[0]['height']],source_sha256=evidence['source_sha256'])


def native_command(source, dest, profile, count):
    return [sys.executable,str(REPO/'produce.py'),'--source',str(source),'--slug',f'{profile.id}-private-review',
            '--speaker',profile.display_name,'--language',profile.source_language,'--episodes',str(count),
            '--strict-highlights','--sub-mode','both','--work',str(dest/'work'),'--out',str(dest/'deliver'),
            '--no-llm-cache']


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,required=True);p.add_argument('--evidence',type=Path,required=True)
    p.add_argument('--root',type=Path,required=True);p.add_argument('--profile',default='munger');p.add_argument('--episodes',default=4,type=int);p.add_argument('--execute',action='store_true')
    a=p.parse_args();profile=load_profile(a.profile);evidence=json.loads(a.evidence.read_text())
    dest=a.root.resolve();
    if not a.root.is_absolute() or a.root.is_symlink() or dest!=a.root or REPO==dest or REPO in dest.parents or dest.exists():
        raise ValueError('new isolated absolute output directory required')
    if os.environ.get('GITHUB_ACTIONS')=='true': raise ValueError('private local preview is not a public Actions job')
    media=preflight(a.source,evidence,profile,a.episodes)
    command=native_command(a.source,dest,profile,a.episodes)
    receipt={'profile':profile.id,'source_media':media,'episodes_requested':a.episodes,'publish_allowed':False,'production_equivalent':False,'speaker_verification':'requires explicit human review','native_engine':'produce.py','status':'preflight_passed','synthetic_fixture':evidence.get('acquisition')=='synthetic_fixture'}
    if a.execute:
        if evidence.get('acquisition')=='synthetic_fixture': raise ValueError('test fixtures cannot enter native real-person rendering')
        if not os.environ.get('SILICONFLOW_API_KEY','').strip():raise ValueError('existing native model API credentials unavailable')
        dest.mkdir(parents=True,exist_ok=False)
        subprocess.run(command,cwd=REPO,check=True)
        base=dest/'deliver'/f'{profile.id}-private-review'
        videos=[]
        for i in range(1,a.episodes+1):
            ep=base if a.episodes==1 else base/f'ep{i:02d}'
            path=ep/'final.mp4';proof=validate_media(path)
            for f in ('cover_16x9.jpg','cover_9x16.jpg','meta.json'):
                if not (ep/f).is_file():raise RuntimeError('native review output incomplete')
            videos.append({'episode':i,'sha256':digest(path),'duration':proof['duration']})
        # Queue metadata is not an approved upload checklist. Retain locally only.
        receipt.update(status='native_rendered_requires_identity_and_editorial_review',videos=videos)
        (dest/'review-receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2))
    print(json.dumps(receipt,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
