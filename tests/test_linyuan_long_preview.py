from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import keynote_proposals as k
import source_picture_windows as w


def test_contiguous_window_and_cap(monkeypatch):
    cues=[dict(start=1200,end=1345),dict(start=1450,end=1510)]
    groups=[[dict(start=0,end=1)]]
    hits=[]
    def sample(*args,**kw):
        hits.append((args[-1],kw.get('offset',0)))
        return [(kw.get('offset',0)+.75,True)]
    monkeypatch.setattr(w,'sample',sample)
    def probe(d):
        return w.try_sample(None,None,None,.4,d,cues=cues,groups=groups)
    assert not probe(59) and not probe(5401)
    assert probe(810) and hits==[(810,0)]
    assert probe(2400)
    length,offset=hits[-1]
    assert length==810 and offset<1200 and 1510<offset+length<=2400
    assert not w.try_sample(None,None,None,.4,1600)
    assert w.preview_interval(cues,groups*5,2400)==(offset,length)


def test_disjoint_only_after_verified_part_failures():
    c=[dict(text='市场在变化。',start=i*10,end=i*10+9) for i in range(8)]
    picks=[dict(start=0,end=1),dict(start=5,end=7)]
    rs=[dict(part=i,stage='part-quality',retryable=False,reason=reason) for i,reason in enumerate([
        '真人动态区仍有原素材字幕或免责声明条','完整观点验收未通过：complete_argument；完整性理由：没有结论'],1)]
    assert k.disjoint_retry_ranges(c,picks,rs)==((0,1),(5,7))
    for bad in [dict(part=3),dict(stage='service'),dict(retryable=True),dict(reason='未知'),
                dict(reason='原始ASR存在影响理解的疑点，禁止猜改后发布：[]')]:
        assert not k.disjoint_retry_ranges(c,picks,[rs[0],dict(rs[1],**bad)])
    assert not k.disjoint_retry_ranges(c,picks,rs[:1])
    assert not k.disjoint_retry_ranges(c,picks,[dict(rs[1],part=1),rs[1]])
    assert not k.disjoint_retry_ranges(c,[picks[0],dict(start=1,end=9)],rs)
