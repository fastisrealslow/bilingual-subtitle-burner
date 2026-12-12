from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import keynote_proposals as k


def test_topic_switch_preserves_all_cues_and_requires_a_complete_answer(monkeypatch):
    monkeypatch.setattr(k.editorial,'MIN_SECONDS',20)
    monkeypatch.setattr(k.editorial,'CONTENT_POLICY','reference_v1')
    c=[dict(start=a,end=b,text=t) for a,b,t in [
        (1601,1604,'就成瘾性的东西，'),
        (1604.46,1605.96,'这是未来少不了，'),
        (1607.58,1609.92,'至于你说机器人是吧？'),
        (1610.82,1613.8,'能够完成这个AI的这是大的事情。'),
        (1614,1635,'但是具体我们投资什么企业，你不好判断。')]]
    units=k.interview_units(c)
    assert ''.join(t['text'] for t in units)==''.join(t['text']for t in c)
    assert units[0]['no_end'] and units[1]['start']==2 and units[1]['end']==3
    props=k.request(k.windows(c)[0])[1]['properties']['picks']['items']['properties']
    assert 2 in props['start']['enum'] and 3 not in props['start']['enum']
    assert 1 not in props['end']['enum']
    for i,change in [(2,dict(start=1606)),(2,dict(text='至于您提到的这个是吧？')),
                     (3,dict(text='你觉得会怎么样呢？')),(3,dict(start=1612))]:
        trial=c.copy()
        trial[i]=dict(c[i],**change)
        assert k.interview_units(trial)==k.selection.sentence_units(trial)
