import pytest
import interview_opening as subject


def row(a,b,text):
    step=(b-a)/len(text)
    return dict(start=a,end=b,text=text,caption_chars=[
        [c,a+i*step,a+(i+1)*step] for i,c in enumerate(text)])


def example():
    return [row(0,8,'我记得我是您的读者。'),row(8,15,'我刚开始看的时候，您也去企业调研，'),
            row(16,20,'企业调研您认为重要吗？'),row(20,23,'还是要长期跟踪？'),
            row(23,27,'我看企业是要看长期，'),row(27,31,'特别是要了解公司的经营。'),
            row(31,35,'还要看历史。您是说什么历史？'),row(35,40,'我是指企业的经营记录。')]


def test_intro_and_mixed_cue():
    rows=example()
    offset,kept,times=subject.proposal(rows,lambda cut: abs(cut-15.88)<.01)
    assert offset==2 and rows[2]['start']==16
    assert times[0]==pytest.approx([0,7.12])
    assert len(times)==2 and times[1][0]>15.12
    texts=[r['text'] for r in kept]
    units=subject.split_units(texts)
    assert ''.join(units)==''.join(texts)
    assert units[-2]=='您是说什么历史？'
    assert not subject.proposal(rows,lambda cut:False)


@pytest.mark.parametrize('idx,replacement',[
    (1,'如果您说的是企业调研，'),(1,'只是在讲读书的事情。'),(2,'这种情况您认为重要吗？'),
    (6,'还要看历史。还有别的内容。'),(7,'还有什么呢？'),(7,'我是指经营记录，')])
def test_ambiguous_or_incomplete(idx,replacement):
    rows=example()
    rows[idx]=row(rows[idx]['start'],rows[idx]['end'],replacement)
    assert not subject.proposal(rows,lambda cut:True)


def test_word_evidence():
    rows=example()
    rows[6]['caption_chars'][0][1]=55
    assert not subject.proposal(rows,lambda cut:True)
    rows=example()
    rows[-1]['caption_chars']=[]
    assert not subject.proposal(rows,lambda cut:True)


def test_without_history_and_without_freshness():
    p=dict(start=0,end=7,selection_method='source_question_answer_v2')
    for state,stamp in [({},15000),({'published':{'p':{}}},0)]:
        assert not subject.recover(example(),0,7,p,'8'*64,'https://example.org',state,
                dict(artifacts=[{}],updated_at=stamp),15001,lambda cut:True)
