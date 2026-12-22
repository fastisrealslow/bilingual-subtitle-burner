"""Bound background admission independently of today's publication ledger."""
import datetime as dt
from urllib.parse import urlencode

def allowed(get,workflow,now):
    local=dt.timezone(dt.timedelta(hours=8))
    start=dt.datetime.fromtimestamp(now,local).replace(hour=0,minute=0,second=0,microsecond=0)
    utc=start.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    q=urlencode({'created':'>='+utc,'per_page':100})
    doc=get('GET',f'/actions/workflows/{workflow}/runs?'+q,timeout=30)
    runs=doc['workflow_runs']
    if doc['total_count']!=len(runs):return False
    # The production coordinator rechecks earlier active jobs under its lease.
    if any(r['status']!='completed' for r in runs):return False
    jobs=[r for r in runs if r.get('conclusion')!='skipped']
    if len(jobs)>=8:return False
    # A slow successful render must not lock out all subsequent requests.
    # After three consecutive failures retry only after a two-hour cooldown.
    jobs.sort(key=lambda r:r['updated_at'],reverse=True)
    if len(jobs)>=3 and all(r.get('conclusion')!='success' for r in jobs[:3]):
        last=dt.datetime.fromisoformat(jobs[0]['updated_at'].replace('Z','+00:00'))
        if last.timestamp()+7200>now:return False
    return True
