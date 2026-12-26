import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from story_replay import task,select_ranges,digest


def test_run_bounds():
    plan=json.loads((Path(__file__).resolve().parents[1]/'linyuan/story_replay_queue.json').read_text())
    unique=set()
    for slug in plan:
        row=task(slug)
        assert 1<=len(row['ranges'])<=2 and len(row['sha'])==64
        for r in row['ranges']:
            assert 20<=r['end']-r['start']<=330
            unique.add((row['sha'],r['start'],r['end']))
    assert len(unique)==sum(len(t['ranges']) for t in plan.values())
    with pytest.raises(ValueError):task('ly-story-replay-unknown')


def test_recheck_against_current_mother_and_question():
    cues=[dict(start=2.,end=32.,text='你当年为什么买入茅台？我当时买入了茅台。因为那时候产品供不应求。')]
    s=cues[0]['text']
    ranges=[dict(start=2.,end=32.,text_sha=digest(s),kind='company_case',
                 quotes=[[0,s.index('？')+1],[s.index('我'),s.index('。')+1],[s.index('因为'),len(s)]])]
    item=dict(url='original',sha='a'*64,ranges=ranges)
    mother=dict(passed=True,source_sha256=item['sha'],duration_sec=2200)
    proposals=[dict(selection_method='source_question_answer_v2',start=0,end=0)]
    picks,issues=select_ranges(item,mother,'original',cues,proposals)
    assert not issues and picks[0]['story_selection']['transcript_sha256']==digest(s)
    for bad in [dict(mother,passed=False),dict(mother,source_sha256='b'*64),dict(mother,duration_sec=800)]:
        with pytest.raises(ValueError):select_ranges(item,bad,'original',cues,proposals)
    with pytest.raises(ValueError):select_ranges(item,mother,'another',cues,proposals)
    for changed in [dict(cues[0],start=1.),dict(cues[0],text=s+'新内容')]:
        assert not select_ranges(item,mother,'original',[changed],proposals)[0]
    assert not select_ranges(item,mother,'original',cues,[])[0]

