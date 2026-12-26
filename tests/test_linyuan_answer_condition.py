import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import answer_condition as ac


def rows():
    part='如果用三年的角度来看，啊不会下'
    return [dict(text='您说这个怎么看？',start=100,end=112),
            dict(text='按合同计算，估计成本不会下降。',start=112,end=135),
            dict(text=part,start=136,end=140,caption_chars=[[t,136+i*.2,136.2+i*.2] for i,t in enumerate(part)]),
            dict(text='好的，谢谢林老师。',start=145,end=148)]


def test_time_condition_repeats_verbatim_only(monkeypatch):
    monkeypatch.setattr(ac,'boundary_error',lambda *args:None)
    recording='如果用三年的角度来看的话不会下降'
    orig=rows()
    valid=[recording]*3+[recording[:-1]]
    result,proof=ac.apply(orig,0,1,valid)
    assert result[2]['text']=='如果用三年的角度来看，不会下降。'
    assert ''.join(x[0] for x in result[2]['caption_chars'])==result[2]['text']
    assert orig==rows() and result[2]['end']==orig[2]['end'] and proof['readings']==valid
    for conflict in ['下降','不会下降吗','还会上涨','不会下跌','不会下降但是']:
        assert not ac.apply(orig,0,1,valid[:3]+[recording.split('不会')[0]+conflict])
    assert not ac.apply(orig,0,1,valid[:3])
    assert not ac.apply(orig,0,1,valid[1:]+[recording[:-1]])
    assert not ac.apply(orig,0,1,valid[:3]+[recording.replace('三年','五年')])
    monkeypatch.setattr(ac,'boundary_error',lambda *args:'换人')
    assert not ac.apply(orig,0,1,valid)


def test_no_extension_into_next_question_or_guessed_evidence():
    for i,d in [(1,dict(text='成本不会上涨。')),(2,dict(caption_chars=[])),
                (3,dict(text='但是你要注意。')),(3,dict(start=140.2)),(2,dict(start=130))]:
        c=rows()
        c[i].update(d)
        assert not ac.candidate(c,0,1)

