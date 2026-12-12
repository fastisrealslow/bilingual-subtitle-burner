from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import keynote_proposals as k


def test_keep_separated_question_with_dependent_answer(monkeypatch):
    monkeypatch.setattr(k.editorial,'MIN_SECONDS',20)
    monkeypatch.setattr(k.editorial,'CONTENT_POLICY','reference_v1')
    c=[dict(start=a,end=b,text=t) for a,b,t in [
        (660,669,'市场需要很多不同的产品。'),
        (671.46,673.42,'我们也会选择相关的产品嗯'),
        (674.46,675.84,'您看的都是中药是吗？'),
        (676.44,680.64,'多一点啊，目前这个位置是中成药多一些。'),
        (681,695.5,'因为长期的经营记录符合我们的投资理念。')]]
    rows=k.windows(c)[0]
    assert ''.join(t['text']for t in rows)==''.join(t['text']for t in c)
    assert rows[2]['start']==2 and rows[2]['end']==3
    schema=k.request(rows)[1]['properties']['picks']['items']['properties']
    assert 1 not in schema['end']['enum'] and 3 not in schema['start']['enum']
    assert 2 in schema['start']['enum']
    assert all(r['start']!=3 for group in k.remaining_windows(c,[(2,2)]) for r in group)
    for i,change in [(2,dict(start=673.45)),(2,dict(text='您看的都是中药。')),
                     (3,dict(text='这个问题现在很难判断。'))]:
        trial=c.copy()
        trial[i]=dict(c[i],**change)
        assert k.interview_units(trial)==k.selection.sentence_units(trial)
