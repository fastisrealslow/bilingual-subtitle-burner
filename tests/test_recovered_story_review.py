"""Second cuts need direct, independent support from the retained speaker."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linyuan"))
import produce_cn as p


def review(monkeypatch, tmp_path, *, missing=False, issue=False):
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY','true')
    cues=[dict(start=0,end=20,text='您会自己去工厂看吗？'),
          dict(start=20,end=43,text='我会去看工厂。'),
          dict(start=43,end=131,text='我去仓库看过几次，发现货架上的东西比去年多了一倍。')]
    pick=dict(start=0,end=2,recovered_story_turn=True,
              story_selection=dict(subject_quote='工厂',event_quote='去仓库看过几次',detail_quote='比去年多了一倍'))
    prompts=[]
    def infer(messages,*args,**kwargs):
        prompts.append(messages[0]['content'])
        return json.dumps(dict(
            analysis=dict(claim_range=[1,1],reasoning_range=[-1,-1] if missing else [2,2],
                          conclusion_range=[2,2],summary='亲自走访',completeness_reason='有实例',
                          audio_issues=[dict(sentence_id=2,reason='倍数听不清')] if issue else []),
            verdict=dict(standalone_opening=True,complete_argument=True,reasoning_present=not missing,
                         natural_ending=True,requires_audio_review=issue)))
    monkeypatch.setattr(p,'llm',infer)
    return lambda: p.review_complete_argument(cues,[pick],'林园','',tmp_path,''), pick, prompts


def test_recovered_story_evidence_and_cache_separation(monkeypatch,tmp_path):
    run,pick,prompts=review(monkeypatch,tmp_path)
    first=run()
    assert first['review_prompt_version']==11 and '具体例子' in prompts[0]
    assert first['reasoning_quote'].startswith('我去仓库')
    run()
    assert len(prompts)==1
    del pick['recovered_story_turn']
    assert run()['review_prompt_version']==10 and '重新选段的现场问答' not in prompts[-1]
    pick['recovered_story_turn']=True
    pick['story_selection']['detail_quote']='已在选段之外'
    assert run()['review_prompt_version']==10
    assert len(prompts)==2


@pytest.mark.parametrize('kwargs', [dict(missing=True),dict(issue=True)])
def test_no_exception_for_unsupported_claim_or_number(monkeypatch,tmp_path,kwargs):
    run,_,prompts=review(monkeypatch,tmp_path,**kwargs)
    with pytest.raises(p.VisualQualityError) as err:
        run()
    assert len(prompts)==1 and '重新选段的现场问答' in prompts[0]
    assert ('倍数听不清' if 'issue' in kwargs else 'reasoning_present') in str(err.value)
