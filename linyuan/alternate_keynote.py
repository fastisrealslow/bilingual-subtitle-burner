"""Re-find a measured, rejected keynote on an alternate recording's own ASR."""
from difflib import SequenceMatcher
import json
from pathlib import Path
import math
import re
import time
from source_admission_guard import official_page_key, restriction


def admitted(url,seeds):
    key=official_page_key(url)
    return bool(key and key[0]=='bilibili' and not restriction(url,seeds) and any(
        seed.get('bvid')==key[1] and seed.get('direct_dispatch') is True
        and seed.get('no_reprint')==0 and len(seed.get('pages') or [])==1
        for seed in seeds))


def correspondence(scores,start,end):
    """Require dense, evenly spaced clock evidence including both boundaries."""
    if not scores or not 20<=end-start<=330:return
    n=len(scores)
    if not 10<=n<=120:return
    if any(not math.isfinite(t) or abs(t-(start+(end-start-6)*i/(n-1)))>.025
           or not .72<=score<=1 or not -360<=shift<=360
           for i,(t,shift,score) in enumerate(scores)):return
    offsets=[x[1] for x in scores]
    if max(offsets)-min(offsets)>.08:return
    if any(x[2]<.8 for x in (scores[0],scores[-1])):return
    if sum(x[2]>=.8 for x in scores)<max(10,.95*n):return
    if sorted(x[2] for x in scores)[n//2]<.9:return
    return sorted(offsets)[n//2]


def propose(cues,report,origin,proofs,state,stock,now):
    from historical_sections import discovery_state,fingerprint,fresh
    from keynote_proposals import validate,windows
    digest=report.get('source_sha256')
    if (not state.get('published') or not stock.get('artifacts') or not origin
            or not 0<=now-stock.get('updated_at',0)<10800 or report.get('passed') is not True
            or not re.fullmatch('[a-f0-9]{64}',digest or '') or not 1<=len(proofs)<=2):return []
    ledger=discovery_state(state,stock,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(now)))
    seeds=json.loads(Path(__file__).with_name('bilibili_seeds.json').read_text())['seeds']
    if not admitted(origin,seeds):return []
    blocked=[]
    picks=[]
    sentences=list(windows(cues))
    for r in proofs:
        if (r['alternative']!=origin or r['alternative_sha']!=digest or r['source_sha']==digest
                or not re.fullmatch('[a-f0-9]{64}',r['source_sha']) or r['url']==origin
                or not admitted(r['url'],seeds) or official_page_key(r['url'])==official_page_key(origin)
                or r['category']!='framing'
                or r['method']!='model_proposed_source_sentences_v1'):continue
        t,u=r['start'],r['end']
        shift=correspondence(r['scores'],t,u)
        if shift is None:continue
        # Whole-sentence boundaries on the new master exclusively.
        matches=set()
        for group in sentences:
            for first in group:
                a=first['start']
                if abs(cues[a]['start']-t-shift)>.25:continue
                for last in group:
                    b=last['end']
                    if a>=b or abs(cues[b]['end']-u-shift)>.25:continue
                    text=''.join(c['text'] for c in cues[a:b+1])
                    if SequenceMatcher(None,r['text'],text,autojunk=False).ratio()<.94:continue
                    try:valid,_=validate(cues,group,dict(picks=[dict(start=a,end=b)]))
                    except ValueError:continue
                    if valid:matches.add((a,b))
        if len(matches)!=1:continue
        a,b=matches.pop()
        item=dict(start=a,end=b,score=7,selection_method='aligned_keynote_sentences_v1',
                  reason='同场原声连续对齐，按本片完整句重选，重新进行选题、字幕和画面核验')
        old=[dict(start=t,end=u,text=r['text'])]
        if (fresh(old,dict(start=0,end=0),r['source_sha'],r['url'],ledger,(),fingerprint)
                and fresh(cues,item,digest,origin,ledger,blocked,fingerprint)):
            picks.append(item)
            blocked.append((cues[a]['start'],cues[b]['end']))
    return picks


def recover(base,cues,report,url,state):
    """An absent or unusable recording match leaves normal discovery intact."""
    digest=report.get('source_sha256')
    if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest):
        return []
    path=base/'recording_matches'/(digest+'.json')
    try:
        if not path.is_file() or path.stat().st_size>65536:
            return []
        proofs=json.loads(path.read_text())
        stock=json.loads((base/'.automation'/'source_inventory.json').read_text())
        return propose(cues,report,url,proofs,state,stock,time.time())
    except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,OverflowError):
        return []
