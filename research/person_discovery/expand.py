"""Review-only seed expansion: use the native bounded rotating queue.

Search-provider result exports are inputs, not a substitute for media retrieval.
A known source access denial or terms restriction remains a hard stop. No live
provider requests, media extraction, production dispatch or Lin Yuan DB writes.
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
from discover import ROOT, canonical, load_profile, index_rows
sys.path.insert(0, str(ROOT / 'linyuan'))
from seed_scan import rotating_batch


def plan(profile_id, events, state):
    profile=load_profile(profile_id)
    long=[]; breadth=[]
    for event in events:
        # Explicit event identities rather than arbitrary URLs and clips.
        query=event['query']
        (long if event['long'] else breadth).append(query)
    return list(rotating_batch(f'{profile.id}:long',long,None,2,state=state)) + list(rotating_batch(f'{profile.id}:breadth',breadth,None,1,state=state))


def expand(profile_id, snapshots, state, events):
    profile=load_profile(profile_id)
    combined={'groups':[group for s in snapshots for group in s.get('groups',[])]}
    rows, audits=index_rows(combined,profile)
    prev=set(state.get('seen_urls',[]))
    current=set(rows)
    # Never promote index leads; dedup only canonical URLs, not footage identity.
    assert all(not r.get('media_verified') and not r.get('dispatch_allowed') for r in rows.values())
    state['seen_urls']=sorted(prev|current)
    return {'profile':profile.id,'unique_link_count':len(current),'new_links':len(current-prev),
            'seen_unique_links':len(prev|current),'query_audit':audits,
            'next_query_batch':plan(profile_id,events,state),
            'media_verified':0,'production_eligible':0,
            'rows':list(rows.values())}


def main():
    p=argparse.ArgumentParser();p.add_argument('--profile',default='munger');p.add_argument('--index',action='append',type=Path,required=True);p.add_argument('--events',type=Path,required=True);p.add_argument('--state',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    for name in ('state','out'):
        path=getattr(a,name).resolve()
        if ROOT.resolve() in path.parents: p.error(f'{name} must be outside repository; isolated scratch only')
    state=json.loads(a.state.read_text()) if a.state.exists() else {}
    if state.get('profile',a.profile)!=a.profile:p.error('state profile mismatch')
    state['profile']=a.profile
    result=expand(a.profile,[json.loads(i.read_text()) for i in a.index],state,json.loads(a.events.read_text())['events'])
    for path,data in [(a.state,state),(a.out,result)]:
        path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n');tmp.replace(path)
    print(json.dumps({k:v for k,v in result.items() if k not in ('rows','query_audit')},ensure_ascii=False))

if __name__=='__main__':main()
