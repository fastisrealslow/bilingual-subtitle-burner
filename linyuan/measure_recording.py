"""Measure, never approve, alternate keynote shots in two admitted archives.

Inputs are original production diagnostics and the corresponding media files.
No network, archive edits, release creation or dispatch.
"""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess

from alternate_keynote import admitted, correspondence


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as fp:
        for chunk in iter(lambda:fp.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def pcm(path,lo,hi):
    import numpy as np
    raw=subprocess.check_output(['ffmpeg','-nostdin','-loglevel','error','-ss',str(lo),
            '-i',str(path),'-t',str(hi-lo),'-vn','-ac','1','-ar','8000','-f','s16le','-'],timeout=120)
    return np.frombuffer(raw,dtype='<i2')


def measure(original,other,start,end,offset,rate=8000):
    """A unique peak throughout the interval, rejecting loops or clock jumps."""
    import numpy as np
    from scipy.signal import correlate
    a,b=(np.asarray(x,dtype=float) for x in (original,other))
    n=rate*6
    if (a.ndim!=1 or b.ndim!=1 or not 20<=end-start<=330 or len(b)<len(a)
            or abs(len(a)/rate-(end-start))>.02 or not np.isfinite(a).all()
            or not np.isfinite(b).all()):
        return []
    powers=np.cumsum(np.r_[0.,b*b])
    energy=powers[n:]-powers[:-n]
    audible=energy>np.max(energy)*1e-6
    if not audible.any():
        return []
    scores=[]
    for i in np.linspace(0,len(a)-n,36,dtype=int):
        snd=a[i:i+n]-a[i:i+n].mean()
        matches=correlate(b,snd,mode='valid',method='fft')
        matches/=np.sqrt(np.maximum(1,energy*np.dot(snd,snd)))
        matches[~audible]=0
        if not np.isfinite(matches).all() or np.max(np.abs(matches))>1.00001:
            return []
        hit=int(np.argmax(matches))
        peak=float(matches[hit])
        matches[max(0,hit-rate):hit+rate]=0
        if matches.max()>.68 or peak<.72:
            return []
        scores.append([round(start+i/rate,4),round(offset+(hit-i)/rate-start,5),round(peak,5)])
    return scores if correspondence(scores,start,end) is not None else []


def read(p):
    return json.loads(p.read_text())


def failed_spans(folder,batch):
    """Bind rejection to geometry times, not a part index in a reordered queue."""
    cache=folder/'_tmp'
    cues=read(cache/'cues_raw.json')
    picks=read(cache/'source_question_answers.json')
    for error in batch['rejected']:
        if (error.get('stage')!='part-quality' or error.get('category')!='framing'
                or error.get('retryable') is not False or type(error.get('part'))!=int):
            continue
        charts=[read(p) for p in cache.glob('tracked_%d-*.preflight.json'%error['part'])]
        if not charts:
            continue
        if any(c.get('stage')!='selected-geometry-preflight'
                or c.get('final_quality_approved') is not False
                or abs(c['source_start']-charts[0]['source_start'])>.05
                or abs(c['duration']-charts[0]['duration'])>.05 for c in charts):
            continue
        chart=charts[0]
        start=chart['source_start']
        end=start+chart['duration']
        matches=set()
        for p in picks:
            if p.get('selection_method')!='model_proposed_source_sentences_v1':
                continue
            a,b=p['start'],p['end']
            if (0<=a<b<len(cues) and abs(cues[a]['start']-start)<.1
                    and abs(cues[b]['end']-end)<.1):
                matches.add((a,b))
        if len(matches)!=1:
            continue
        a,b=matches.pop()
        lo,hi=cues[a]['start'],cues[b]['end']
        if 20<=hi-lo<=330:
            yield dict(start=lo,end=hi,category='framing',method='model_proposed_source_sentences_v1',
                       text=''.join(c['text'] for c in cues[a:b+1]))


def prepare(source_dir,other_dir,source_video,other_video):
    batch=read(source_dir/'batch_report.json')
    src=batch['source_context']
    alt=read(other_dir/'batch_report.json')['source_context']
    seeds=read(Path(__file__).with_name('bilibili_seeds.json'))['seeds']
    for rec,video in [(src,source_video),(alt,other_video)]:
        if (rec.get('passed') is not True or not admitted(rec.get('source_url'),seeds)
                or rec['source_sha256']!=digest(video)):
            raise ValueError('Failed to bind an admitted recording to its diagnostics')
    if (src['source_sha256']==alt['source_sha256'] or src['source_url']==alt['source_url']
            or abs(src['duration_sec']-alt['duration_sec'])>120):
        return []
    rows=[]
    for p in failed_spans(source_dir,batch):
        t,u=p['start'],p['end']
        offset=max(0,t-45)
        scores=measure(pcm(source_video,t,u),pcm(other_video,offset,u+45),t,u,offset)
        if not scores:
            continue
        rows.append(dict(p,url=src['source_url'],alternative=alt['source_url'],
                         source_sha=src['source_sha256'],alternative_sha=alt['source_sha256'],
                         scores=scores))
        if len(rows)==2:
            break
    return rows


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('source_dir','other_dir','source_video','other_video','output'):
        parser.add_argument(arg,type=Path)
    args=parser.parse_args()
    matches=prepare(args.source_dir,args.other_dir,args.source_video,args.other_video)
    if not matches:
        raise SystemExit('No unique alternate interval')
    args.output.mkdir(exist_ok=True,parents=True)
    path=args.output/(matches[0]['alternative_sha']+'.json')
    with path.open('x') as f:
        json.dump(matches,f,ensure_ascii=False,indent=2)
    print('Unreviewed proposals:',len(matches))
