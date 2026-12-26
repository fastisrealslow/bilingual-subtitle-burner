from pathlib import Path
import sys

import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import publishing_experiment as story
from story_market_subject import market_event


def case(event='我们从去年开始，把港股作为一个买入的对象。',subject='那在这两个领域，您有一定的投资和关注吗？'):
    detail='美股是这样的，美股是在走牛市啊，走牛市。'
    text=subject+event+detail
    rows=[dict(text=text,start=0,end=30)]
    item=dict(start=0,end=0,story_selection=dict(kind='company_case',version=story.VERSION,
            subject_quote=subject,event_quote=event,detail_quote=detail,transcript_sha256=story.digest(text)))
    return rows,item


def test_generic_subject_rechecks_the_same_market_event():
    rows,pick=case()
    corrected=market_event(rows,pick)
    assert corrected['story_selection']==dict(pick['story_selection'],kind='personal_story')
    focus=story.title_focus(corrected['story_selection'])
    assert story.title_focus_error('林园：港股是买入对象，美股牛市趋势还没改变',focus) is None
    assert story.title_focus_error('林园：港股是买入对象',focus)
    assert pick['story_selection']['kind']=='company_case'


@pytest.mark.parametrize('event',['如果我们去年开始买入港股。','我计划明年买入港股。',
    '我们去年没有买入港股。','您去年开始持有港股了吗？','他们去年开始买入港股。'])
def test_no_guest_event_inference(event):
    rows,pick=case(event)
    assert market_event(rows,pick) is pick


def test_named_company_and_tampered_evidence_unchanged():
    rows,pick=case(subject='茅台您持有多久了？')
    assert market_event(rows,pick) is pick
    rows,pick=case()
    rows[0]['text']+='内容变化。'
    assert market_event(rows,pick) is pick

