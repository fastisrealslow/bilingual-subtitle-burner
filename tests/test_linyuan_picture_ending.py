from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import keynote_proposals as k
from source_picture_windows import stable_groups


def test_complete_contrast_before_observed_miss(monkeypatch):
    monkeypatch.setattr(k.editorial,'MIN_SECONDS',20)
    monkeypatch.setattr(k.editorial,'CONTENT_POLICY','reference_v1')
    cues=[dict(start=a,end=b,text=t) for a,b,t in [
        (22.,27.84,'它也反复在说这个核心资产。'),
        (29.04,33.48,'那么表面上大家看着这个是哎呀，这个东西就是龙头涨了。'),
        (33.72,36.6,'实际上这是股市的规律，不是做核心资产的问题。'),
        (37.24,51.64,'大家没注意这个东西发展到这个阶段，熊末牛初的时候，一定是这些股票涨的，这是全球的规律。'),
        (51.8,59.32,'因为我是在全球主要的股市都有投资。')]]
    hits=[(24.36+i*1.25,True) for i in range(22)]
    def proposed(samples):
        return stable_groups(cues,k.windows(cues),samples,20,k.measured_request)
    groups=proposed(hits+[(51.88,False)])
    assert len(groups)==1
    _,schema=k.measured_request(cues,groups[0])
    assert schema['properties']['picks']['items']['enum']==['1-3']
    assert not proposed(hits)
    assert not proposed(hits+[(51.64,False)])
    assert not proposed(hits+[(51.45,False)])
    assert not proposed(hits[:-1]+[(51.88,False)])
    assert not k.opening_allowed('那么这个东西就是龙头涨了。')


def test_backfill_keeps_existing_reader_windows():
    cues=[dict(start=a,end=b) for a,b in [(0,1),(2,14),(14,27.6),(32,42),(42,52),(63,73),(73,83),(89,90)]]
    rows=[dict(start=i,end=i) for i in range(len(cues))]
    samples=[(i,i not in (1,28,29,30,53,60,61,85)) for i in range(90)]
    groups=stable_groups(cues,[rows],samples,20,lambda c,r:True)
    assert [g[0]['start'] for g in groups]==[3,5]
