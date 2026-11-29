import collections
import concurrent.futures
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / 'linyuan'))
from produce_cn import published_transcript_error
from publication_history import read

repo = os.environ['GITHUB_REPOSITORY']
manifest = json.loads((ROOT / '.github/seed-prescreen-manifest.json').read_text())
history = read(ROOT / 'publication-history.json')
HINT = re.compile(r'当年|第一次|后来|买入|买了|卖掉|卖了|亏了|赚了|退出|清仓|持有过|亲自|我当时|我之前')
assert len(manifest) == 279

def gh(*args):
    return subprocess.check_output(['gh', *args], timeout=35, stderr=subprocess.DEVNULL)

def scan(row):
    archives, errors = [], []
    for run in row['runs']:
        try:
            payload=json.loads(gh('api',f'repos/{repo}/actions/runs/{run["run_id"]}/artifacts?per_page=100'))
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            errors.append(type(exc).__name__)
            continue
        for arch in payload['artifacts']:
            name=arch['name']
            if (name == 'editorial-'+run['slug'] or name.startswith('raw-asr-')
                    or name == 'debug-'+run['slug']):
                if not arch.get('expired') and 0 < arch.get('size_in_bytes',0) <= 12_000_000:
                    archives.append((run,arch))
    archives.sort(key=lambda x: not x[1]["name"].startswith("editorial-"))
    return archives,errors

def timed(cue):
    try:
        start,end,text=float(cue['start']),float(cue['end']),str(cue['text']).strip()
        if math.isfinite(start) and math.isfinite(end) and 0<=start<end and text:
            return dict(start=start,end=end,text=text)
    except (KeyError,ValueError,TypeError):pass

def transcript(run,arch):
    with tempfile.TemporaryDirectory() as path:
        gh('run','download',str(run['run_id']),'--repo',repo,'--name',arch['name'],'--dir',path)
        files=sorted(Path(path).rglob('*.json'))
        raw=next((p for p in files if p.name=='asr_raw_chunks.json'),None)
        cues_path=next((p for p in files if p.name=='cues_raw.json'),None)
        receipt=next((p for p in files if p.name=='source_quality.json'),None)
        source=json.loads(receipt.read_text()) if receipt else {}
        reports=json.loads(raw.read_text()) if raw else []
        digests={x.get('source_video_sha256') for x in reports if isinstance(x,dict)}
        digest=source.get('source_sha256')
        if not digest and len(digests)==1:
            digest=next(iter(digests))
        if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            return None
        if digests and digests!={digest}:return None
        if arch['name'].startswith('raw-asr-') and not arch['name'].startswith('raw-asr-'+digest+'-'):
            return None
        cues=[]
        if cues_path:
            cues=[c for x in json.loads(cues_path.read_text()) if (c:=timed(x))]
        elif reports:
            for report in reports:
                for chunk in report.get('chunks') or []:
                    tc=timed(dict(start=chunk.get('core_start'),end=chunk.get('core_end'),text=chunk.get('text','')))
                    if tc:cues.append(tc)
        if not cues:return None
        return sorted(cues,key=lambda x:x['start']),digest,source

def compare(sample):
    row, (archives,errors)=sample
    row=dict(row)
    row['lookup_errors']=errors
    if not archives:
        row['status']='lookup_incomplete' if errors else 'no_retained_transcript_archive'
        return row
    for run,arch in archives:
        try:
            record=transcript(run,arch)
        except (subprocess.SubprocessError,OSError,ValueError,KeyError,TypeError,AttributeError):
            row.setdefault('artifact_errors',[]).append(arch['id'])
            continue
        if not record:continue
        cues,digest,source=record
        counts=collections.Counter(); best=[]; example=[]; next_start=-1
        for i,start in enumerate(cues):
            if start['start']<next_start:continue
            next_start=start['start']+25
            j=i
            while j+1<len(cues) and cues[j]['end']<start['start']+48 and cues[j+1]['end']<=start['start']+90:
                j+=1
            end=cues[j]['end']
            excerpt=''.join(c['text'] for c in cues[i:j+1])
            if end-start['start']<20 or len(excerpt)<35:continue
            reason=published_transcript_error(cues,[dict(start=i,end=j)],history)
            if reason:
                counts['duplicate']+=1
                if len(example)<4:example.append([round(start['start'],2),reason])
            else:
                counts['no_match']+=1
                best.append(dict(start=round(start['start'],2),end=round(end,2),
                                 story_hint=len(HINT.findall(excerpt)),excerpt=excerpt[:400]))
        row.update(status='screened' if sum(counts.values()) else 'transcript_without_usable_windows',
                   run_id=run['run_id'],artifact_id=arch['id'],artifact_name=arch['name'],
                   source_sha256=digest,delivery_resolution=source.get('resolution'),
                   duplicate_examples=example,windows=dict(counts),
                   shortlist=sorted(best,key=lambda v:-v['story_hint'])[:4])
        return row
    row['status']='unreadable_or_unbound_transcript'
    return row

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    listings=list(pool.map(scan,manifest))
    rows=list(pool.map(compare,zip(manifest,listings)))
out=dict(total=len(rows),counts=dict(collections.Counter(x['status'] for x in rows)),rows=rows)
Path('seed-transcript-audit.json').write_text(json.dumps(out,ensure_ascii=False))
print(out['counts'])
print(dict(duplicate_windows=sum(x.get('windows',{}).get('duplicate',0) for x in rows),
           no_match_windows=sum(x.get('windows',{}).get('no_match',0) for x in rows)))
