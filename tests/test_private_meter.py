from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan/fc'))
from private_supply import allowed

def test_transition():
    def check(rows):
        return allowed(lambda *a,**kw:dict(total_count=len(rows),workflow_runs=rows),'worker.yml',1797818400)
    public=dict(status='completed',run_started_at='2026-12-20T22:00:00Z',updated_at='2026-12-20T23:50:00Z')
    active=dict(status='in_progress')
    crossing=dict(public,run_started_at='2026-12-20T23:59:00Z',updated_at='2026-12-21T00:01:20Z')
    assert check([public]*8)
    assert not check([public]*8+[active])
    assert check([public]*8+[crossing])
    assert not check([crossing]*4)
    assert not check([dict(public,updated_at='2026-12-21T00:45:17Z')])
