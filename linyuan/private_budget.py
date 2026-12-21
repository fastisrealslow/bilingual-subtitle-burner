"""Bound discretionary private jobs, never approve or suppress a publication."""
from datetime import datetime, timezone,timedelta
import math,json,os,subprocess
from urllib.parse import urlencode

CST=timezone(timedelta(hours=8))


def minutes(rows,now):
    start=now.astimezone(CST).replace(hour=0,minute=0,second=0,microsecond=0)
    seen=set()
    used=0
    for r in rows:
        if r['id'] in seen or r.get('conclusion')=='skipped' or not r.get('run_started_at'):continue
        seen.add(r['id'])
        first=max(start,datetime.fromisoformat(r['run_started_at'].replace('Z','+00:00')))
        end=now if r.get('status')!='completed' else datetime.fromisoformat(r['updated_at'].replace('Z','+00:00'))
        used+=max(0,math.ceil((end-first).total_seconds()/60))
    return used


def pressure():
    now=datetime.now(CST)
    start=now.replace(hour=0,minute=0,second=0,microsecond=0).astimezone(timezone.utc)
    rows=[]
    for page in (1,2,3):
        params=urlencode(dict(created='>='+start.strftime('%Y-%m-%dT%H:%M:%SZ'),per_page=100,page=page))
        result=json.loads(subprocess.check_output(['gh','api','repos/'+os.environ['GITHUB_REPOSITORY']+'/actions/runs?'+params],timeout=20))
        rows+=result['workflow_runs']
        if len(rows)>=result['total_count']:break
    used=minutes(rows,now)
    limit=int(os.environ.get('PRIVATE_SOFT_MINUTES') or 85)
    print(f'Private workflow wall minutes today (estimate only): {used}, soft threshold: {limit}')
    if used>=limit:print('::warning::Defer optional refresh. Publication, production checks and inventory remain enabled.')
    return used>=limit


if __name__=='__main__':
    try:
        defer=pressure()
    except Exception as e:
        print('::warning::Usage estimate unavailable:',type(e).__name__)
        defer=False
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:
        print('defer='+str(defer).lower(),file=f)
