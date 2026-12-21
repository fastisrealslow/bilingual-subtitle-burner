import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import private_budget as m

def test_bounds():
    now=m.datetime.fromisoformat('2026-12-21T01:05:00+08:00')
    row=dict(id=1,status='completed',run_started_at='2026-12-20T15:59:00Z',updated_at='2026-12-20T16:00:12Z')
    assert m.minutes([row,row,dict(row,id=2,conclusion='skipped')],now)==1
    assert m.minutes([dict(row,status='in_progress')],now)==65
    assert m.minutes([dict(row,run_started_at=None)],now)==0
