from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_selection as s


def test_keep_index_and_stop_before_host_changes_subject(monkeypatch):
    c=[dict(start=i*5,end=i*5+4,text=t) for i,t in enumerate([
        '那我们发现其实上证指数的这个近20年的低位就是998点。',
        '我们统计了指数上涨的情况。',
        '林总能不能帮我们回忆一下，这个过程中发生了什么变化。',
        '我们当时整天在建仓。',
        '当时我们买的是一些权重股票。',
        '指数虽然还比较低，但是我们已经开始挣钱了。',
        '它不一定会跟随市场。',
        '嗯，明白，那我刚刚林总跟我们讲的比较的这个充分啊。',
        '那其实投资者还有一个心理上的问题。'])]
    assert s.question_unit(c[2]['text'])
    assert s.host_premise_start(s.sentence_units(c),c,2)==0
    assert s.boundary_error(c,{'start':2,'end':6})
    diagnostics={}
    monkeypatch.setattr(s.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(s.editorial,'MIN_SECONDS',s.editorial.DURATION_POLICIES['reference_v1'])
    picks=s.select(c,whole_source=True,limit=None,diagnostics=diagnostics)
    assert any(p['start']==0 and p['end']==6 for p in picks), (picks,diagnostics,s.editorial.MIN_SECONDS)
    monkeypatch.setattr(s.editorial,'CONTENT_POLICY','legacy120')
    monkeypatch.setattr(s.editorial,'MIN_SECONDS',s.editorial.DURATION_POLICIES['legacy120'])
    assert not s.select(c,whole_source=True,limit=None)


def test_no_reported_speech_or_unrelated_index_premise():
    assert not s.question_unit('我说林总能不能帮我们回忆一下。')
    c=[dict(start=0,end=6,text='我们发现上证指数低点是998点。'),
       dict(start=10,end=15,text='请问您怎么看茅台？')]
    assert s.host_premise_start(s.sentence_units(c),c,1) is None
