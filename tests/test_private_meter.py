from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan/fc'))
from private_supply import allowed

def test_capacity_and_recovery():
    now=1797904393
    def check(rows,missing=0):
        return allowed(lambda *a,**kw:dict(total_count=len(rows)+missing,workflow_runs=rows),'worker.yml',now)
    good=dict(status='completed',run_started_at='2026-12-21T23:00:00Z',updated_at='2026-12-22T01:30:00Z',conclusion='success')
    bad=dict(good,conclusion='failure')
    assert check([good]*7)
    assert not check([good]*8)
    assert check([dict(good,conclusion='skipped')]*10)
    assert not check([good,dict(status='in_progress')])
    assert not check([dict(status='queued')])
    assert not check([good],1)
    assert not check([bad]*3)
    assert check([dict(bad,updated_at='2026-12-21T23:00:00Z')]*3)
    assert check([bad,bad,good])
