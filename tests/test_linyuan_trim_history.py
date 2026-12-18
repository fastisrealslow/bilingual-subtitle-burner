from pathlib import Path
import sys,pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import historical_queue as q


def test_retained_candidates():
    r,=q.trim_batch()
    assert q.task(r['child'])==r
    assert r['ranges']==[[103.4,260.68]]
    original,=[row for row in q.followup_batch() if row.get('previous_speech')]
    assert q.task(original['previous_speech'])['ranges']==original['ranges']


@pytest.mark.parametrize('bounds',[[104,260],[103.4,200],[103.4,306]])
def test_shift_or_extension(monkeypatch,bounds):
    r=next(p for p in q.PLAN if 'trim' in p)
    monkeypatch.setitem(r['trim'],'ranges',[bounds])
    with pytest.raises(ValueError):
        q.trim_batch()
