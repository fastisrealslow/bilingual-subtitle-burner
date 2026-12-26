import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from title_rewrite import story_draft_instructions
from story_replay import task


def test_story_detail_and_budget_preserve_guest_only_boundary():
    focus=dict(details=['铺面','项目','酒价'],subjects=['房地产','主持人问题'])
    guest={2:'我以前开发的项目',3:'可能留了铺面',5:'房地产公司'}
    prompt=story_draft_instructions(focus,guest)
    assert all(k in prompt for k in ['28字','可能','房地产','项目','铺面'])
    assert '酒价' not in prompt and '主持人' not in prompt
    assert not story_draft_instructions(None,guest)
    assert not story_draft_instructions(focus,{3:'他们问的问题'})


def test_retry_cannot_substitute_a_different_answer():
    key='ly-story-replay-63c96ad9e3'
    both=task(key)
    for n in (1,2):
        assert task(key+f'-p{n}-r2')==dict(both,ranges=[both['ranges'][n-1]])
    with pytest.raises(ValueError):task(key+'-p3-r2')
    with pytest.raises(ValueError):task('ly-story-replay-b41816afd9-p1-r2')
