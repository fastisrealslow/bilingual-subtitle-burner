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



def test_only_an_exact_double_model_consensus_can_restore_age():
    line='因为我已经十八岁的人，想法不一样。'
    c=[dict(start=1,end=32,text='提问？'),dict(start=33,end=39,text=line,
        caption_chars=[[ch,33+i*.2,33.2+i*.2] for i,ch in enumerate(line)]),
       dict(start=40,end=69,text='别的表达。')]
    target=ac.age_candidate(c,0,2)
    proof=dict(window=[15,42],readings=['因为我已经是八十岁的人']*4,
               decoders=['sensevoice','paraformer'],pcm_sha256='a'*64)
    revised,note=ac.age_repair(c,target,proof)
    assert '我已经是八十岁的人' in revised[1]['text'] and c[1]['text']==line
    assert ''.join(t[0] for t in revised[1]['caption_chars'])==revised[1]['text']
    assert not ac.age_repair(c,target,dict(proof,window=[14,42]))
    assert not ac.age_repair(c,target,dict(proof,readings=proof['readings'][:3]+[line]))
    for txt in ['如果我已经十八岁的人','我已经十八岁的人吃药','孩子十八岁的人','行业十八岁']:
        c[1]['text']=txt
        assert not ac.age_candidate(c,0,2)


def test_before_handoff_keeps_all_qualifications(monkeypatch):
    import answer_prefix as ap
    monkeypatch.setattr(ap,'endpoints',lambda *x:[0,1,2])
    rows=[dict(text=t) for t in ['怎么看？','不看好。','但有例外。','好的，谢谢林老师的解答。','下一位网友问，请问您最近读了哪些书？']]
    assert ap.before_handoff(rows,[{}])['end']==2
    rows[4]['text']='但我并不同意。'
    assert not ap.before_handoff(rows,[{}])
