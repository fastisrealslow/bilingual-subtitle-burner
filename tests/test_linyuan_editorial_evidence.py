from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import editorial_evidence as e
from title_rewrite import relation_error


def analysis():
    return dict(claim_range=[1,1],reasoning_range=[2,3],conclusion_range=[3,3],
        summary='嘉宾说明选择及理由',completeness_reason='原问答保留观点、理由和结论',audio_issues=[])


def test_evidence_is_bound_to_original_punctuation_and_contiguous_sentences():
    units=e.sentences('您怎么看？我们暂时不买。需求还不确定，不能猜。等实际数据。')
    data=analysis();data['claim_quote']='凭空编写不能覆盖原文'
    bound=e.bind(data,units)
    assert bound['claim_quote']=='我们暂时不买。'
    assert bound['reasoning_quote']=='需求还不确定，不能猜。等实际数据。'
    assert bound['opening_quote']=='您怎么看？' and bound['ending_quote']=='等实际数据。'


def test_claim_endpoints_exclude_host_without_restricting_context_evidence():
    fields=e.schema(['提问？','判断。','追问？','回答。'],claim_excluded=[0,2])
    assert fields['claim_range']['items']['enum']==[-1,1,3]
    assert fields['reasoning_range']['items']['enum']==[-1,0,1,2,3]
    assert fields['conclusion_range']['items']['enum']==[-1,0,1,2,3]


def test_claim_schema_blocks_interior_host_question_and_mixed_missing_pair():
    fields=e.schema(['判断。','您是认为投资是艺术，是吧？','回答。','解释。','结束。'],claim_excluded=[1])
    claim=fields['claim_range']
    def allowed(span):
        return len(span)==2 and any(all(i in branch['items']['enum'] for i in span)
                                  for branch in claim['anyOf'])
    assert not allowed([0,3]) and not allowed([0,1])
    assert not allowed([-1,0]) and not allowed([1,1])
    assert allowed([-1,-1]) and allowed([0,0]) and allowed([2,4])
    # Range ordering and attribution still require runtime source review.
    assert fields['reasoning_range']['items']['enum']==[-1,0,1,2,3,4]


def test_claim_schema_size_is_linear_and_all_excluded_remains_missing():
    units=['原话。']*1000
    claim=e.schema(units,claim_excluded=range(1,1000,2))['claim_range']
    assert sum(len(b['items']['enum']) for b in claim['anyOf'])==501
    assert e.schema(['提问？'],claim_excluded=[0])['claim_range']['anyOf'][0]['items']['enum']==[-1]


@pytest.mark.parametrize('span',[[1,9],[2,1],[-1,1],[True,1],[1],['1',1]])
def test_invalid_ranges_never_become_source_evidence(span):
    data=analysis();data['claim_range']=span
    with pytest.raises(ValueError):e.bind(data,['提问？','判断。','理由。','结论。'])


def test_missing_claim_and_audio_issue_remain_explicit():
    data=analysis();data['claim_range']=[-1,-1];data['audio_issues']=[dict(sentence_id=2,reason='关键实体疑似识别错误')]
    bound=e.bind(data,['提问？','判断。','疑词。','结论。'])
    assert bound['claim_quote']=='' and bound['audio_issues'][0]['quote']=='疑词。'


@pytest.mark.parametrize('subject,object_',[
    ('股市回落','投资决策'),('价格变化','采购计划'),('天气变化','工作安排')])
def test_unchanged_decision_is_not_unaffected_activity(subject,object_):
    source=f'{subject}并不影响我们的{object_}。'
    assert relation_error(f'{subject}不影响{object_[:-2]}',f'{subject}不影响{object_}',source)
    assert relation_error(f'{subject}不影响{object_}',f'{subject}不影响{object_[:-2]}',source)
    assert relation_error(f'{subject}不影响我们的{object_}',f'{subject}不影响{object_}',source) is None


def test_unaffected_results_are_allowed_when_source_actually_says_them():
    assert relation_error('下雨不影响产量','下雨不影响产量','下雨不影响产量。') is None


def test_two_real_review_steps_keep_the_same_occurrence():
    import source_readback as readback
    from production_diagnostics import failure_category
    units=e.sentences('我知道。你怎么看？我听见了。还要等。我知道。先看看。')
    data=analysis()
    data['audio_issues']=[dict(sentence_id=4,reason='口头重复')]
    issues=e.bind(data,units)['audio_issues']
    assert issues[0]['sentence_id']==4 and issues[0]['quote']==units[0]
    assert list(readback.windows([dict(text=u) for u in units],issues))==[3]
    assert failure_category('原话存在影响观点的识别歧义，须听辨或更换素材；另有重复')=='asr_transcript'
