from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import historical_queue as Q


def test_scope():
    assert len({r['source_sha256'] for r in Q.PLAN})==len(Q.PLAN)==4
    assert sum(len(r['ranges']) for r in Q.PLAN)==7
    assert Q.task('ordinary') is None
    for r in Q.PLAN:
        assert Q.task(r['child'])==r
        assert all(120<=b-a<=330 for a,b in r['ranges'])


def test_exact_boundaries_and_no_substitution():
    r=dict(Q.PLAN[0],ranges=[[0,127],[201,330]])
    c=[dict(start=i*32,end=i*32+31,text=t) for i,t in enumerate([
       '医药行业未来的市场有多大？','因为人口结构变化，医药需求会不断上升。',
       '过去我们可以从身边的人看到这种变化。','所以我认为医药行业还有长期增长的空间。'])]
    state=dict(published=dict(other=dict(bvid='BVother')))
    def replay(digest):
        return Q.exact(c,r,digest,r['url'],state,dict(artifacts=[]),'2026-12-17')
    with pytest.raises(ValueError):replay('a'*64)
    picks,issues=replay(r['source_sha256'])
    assert len(picks)==len(issues)==1 and issues[0]['start']==201
    state['published']['other'].update(source_sha256=r['source_sha256'],source_segments=[dict(start=10,end=25)])
    assert not replay(r['source_sha256'])[0]


def test_repeated_dispatch_blocked():
    r=Q.PLAN[0]
    assert Q.eligible(r,dict(dispatched=[dict(slug=r['child'])]),{},[],[],[])=='already_requested'
