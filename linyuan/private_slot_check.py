"""Skip large setup only for provably idle scheduled checks. Live lock stays authoritative."""
import json
import os
from datetime import datetime,timezone,timedelta
from pathlib import Path


def idle(now, daily):
    if now.hour < 10:
        return True
    if daily.get('date')!=now.date().isoformat():
        return False
    hours=daily.get('published_hours')
    if not isinstance(hours,list) or not all(type(h) is int for h in hours):
        return False
    return all(h in hours for h in (10,14,16,21) if h<=now.hour)


if __name__=='__main__':
    now=datetime.now(timezone(timedelta(hours=8)))
    try:
        state=json.loads(Path('linyuan/.automation/fc_state.json').read_text())
        skip=idle(now,state.get('daily_publish') or {})
    except Exception:
        skip=False
    with open(os.environ['GITHUB_OUTPUT'],'a') as out:
        print('idle='+str(skip).lower(),file=out)
