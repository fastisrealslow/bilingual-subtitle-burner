"""Bound new background jobs on metered runners, without changing publish decisions."""
import datetime as dt
from urllib.parse import urlencode

# A job begun publicly may still span the transition. Keep active runs
# blocking, and conservatively count overlapping jobs in full.
PRIVATE_SINCE=dt.datetime(2026,12,21,0,0,17,tzinfo=dt.timezone.utc)

def allowed(get,workflow,now):
    local=dt.timezone(dt.timedelta(hours=8))
    start=dt.datetime.fromtimestamp(now,local).replace(hour=0,minute=0,second=0,microsecond=0)
    utc=start.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    q=urlencode({'created':'>='+utc,'per_page':100})
    doc=get('GET',f'/actions/workflows/{workflow}/runs?'+q,timeout=30)
    runs=doc['workflow_runs']
    if doc['total_count']!=len(runs):return False
    seconds=count=0
    for r in runs:
        if r['status']!='completed':return False
        def stamp(s):return dt.datetime.fromisoformat(s.replace('Z','+00:00'))
        end=stamp(r['updated_at'])
        if end<=PRIVATE_SINCE:continue
        count+=1
        if count>=4:return False
        begin=stamp(r.get('run_started_at') or r['created_at'])
        seconds+=max(60,(end-begin).total_seconds())
    return seconds < 45*60
