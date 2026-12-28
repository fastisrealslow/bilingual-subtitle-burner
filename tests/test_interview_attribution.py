import json
import pytest
from title_rewrite import explicit_host_cues,review_source_quote_error,review_schema,CHECKS
from title_quote_retry import retry_request,bind_response

@pytest.mark.parametrize("lead,body",[
    ('对着的啊，对着的，最终还是看人性，','最终是人的纪律。'),
    ('没错，关键还是成本，','要算上运费。'),
    ('不是，实际上要先看产品的需求。','也要看价格。'),
])
def test_reply_reopens_reading_without_certifying_the_speaker(lead,body):
    parts=['您觉得这个说法对不对？',lead,body,'那您觉得下一步呢？']
    assert explicit_host_cues(parts)=={0,3}

@pytest.mark.parametrize('response',[
    '对，那您的意思是需要算成本。','是啊，我来总结一下关键就是成本。','对，那是不是需要先看产品？',
    '不对。','对，关键是','对，实际上你说的是持有。','嗯，就是这样。','是的，主持人刚才说的关键在于需求。'])
def test_no_handoff_on_recap_or_incomplete_answer(response):
    assert 1 in explicit_host_cues(['您觉得这个说法对不对？',response])
    assert 1 in explicit_host_cues(['您觉得还需要补充哪些？','没错，关键还是靠自己的判断。'])


def test_incomplete_review_requires_fresh_independent_verdict():
    text='这类公司要看它的长期财报。'
    why='标题称跟踪财报，嘉宾原话为'
    row=dict(a_analysis=dict(c_reason=why),b_verdict=dict.fromkeys(CHECKS,True))
    row['b_verdict'].update(index=0,appeal=4)
    def raw():return json.dumps(dict(reviews=[row]))
    assert review_source_quote_error(why,text)
    assert retry_request(raw(),review_schema(1),text,[text],[dict(content='check')])
    row['a_analysis']['d_source_id']=0
    with pytest.raises(ValueError):
        bind_response(raw(),[text])
    row['b_verdict']['source_supported']=False
    assert not retry_request(raw(),review_schema(1),text,[text],[dict(content='check')])
    assert not review_source_quote_error('嘉宾原话为“这类公司要看它的长期财报”。',text)


def test_shared_ids_do_not_hide_an_adjacent_guest_sentence():
    from title_rewrite import adjacent_guest_sentence
    copy='选择合适的产品，关键还是公司的长期经营。'
    lines=['您是怎么选的？','我觉得最重要的还是企业。','选择合适的产品，','那关键还是公司的长期经营。']
    title='林园：'+copy
    claim='要看企业。'+copy
    def proposal(rows=lines,guest=(1,2,3),evidence=(1,3)):
        return adjacent_guest_sentence(title,claim,rows,guest,evidence)
    assert proposal()==[2,3]
    assert not proposal(guest=(1,3))
    assert not proposal(evidence=(1,))
    assert not proposal(rows=lines[:-1]+['那关键还不是公司的长期经营。'])
    assert not proposal(rows=lines[:-1]+['那关键还是公司的长期经营？'])
    assert not proposal(rows=lines+lines[-2:],guest=range(1,6),evidence=(3,5))
    assert not adjacent_guest_sentence(title,'另一个观点',lines,[1,2,3],[1,3])
