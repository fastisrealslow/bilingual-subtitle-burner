from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_selection as s


def sample():
    sentences=[
        '那么我们分行业来看，您比较看好哪些行业？',
        '我们因为就是投资消费行业，还有医疗养老行业。',
        '我们长期去看，这些行业总是能够挣钱的，不会错。',
        '如果最后这公司不挣钱了，那就是炒作，资金推动，是吧？',
        '他又不挣钱，那么我们投资者还是要就是。',
        '那您会长短结合吗？']
    return [dict(start=i*7,end=i*7+6,text=t) for i,t in enumerate(sentences)]


def test_close_before_abandoned_restart(monkeypatch):
    monkeypatch.setattr(s.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(s.editorial,'MIN_SECONDS',20.)
    c=sample()
    assert [(p['start'],p['end']) for p in s.select(c,whole_source=True,limit=None)]==[(0,3)]
    assert not s.select([dict(x,start=i*3,end=i*3+2) for i,x in enumerate(c)],whole_source=True,limit=None)


def test_preserve_caveats_questions_and_missing_handover(monkeypatch):
    monkeypatch.setattr(s.editorial,'CONTENT_POLICY','reference_v1')
    c=sample()
    assert not s.closed_assertion_before_restart(c[:-1],3)
    for i,text in [(3,'所以说您怎么选择合适的公司，是吧？'),
                   (4,'不过投资者还是要就是。'),
                   (4,'我们还是要就是长期持有。'),
                   (5,'这就是大家要注意的地方。')]:
        rows=sample()
        rows[i]['text']=text
        assert not s.closed_assertion_before_restart(rows,3)
    monkeypatch.setattr(s.editorial,'CONTENT_POLICY','legacy120')
    assert not s.closed_assertion_before_restart(c,3)
