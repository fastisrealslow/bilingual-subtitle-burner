from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from exhausted_stories import exhausted_ranges
from publishing_experiment import TREATMENT as T, BASELINE
from story_production_backups import plan, writer_profile
import publishing_experiment as experiment


def example():
    cues=[dict(start=i*5,end=i*5+4,text='行业需求还会增长。') for i in range(30)]
    originals=[dict(start=2,end=7),dict(start=17,end=23)]
    selected=[dict(originals[0],story_selection={'approved':True})]
    picks,start=plan(originals,selected)
    review=dict(selected=selected,candidates=originals[:1],excluded_published=originals[1:],
                requested_profile=T,unresolved=[],selection_completed=True,retryable=False)
    reasons=['封面生成/人物/角标复检失败：持续黑区超过安全裁边范围',
             '整段取景预检：源 18.00s，原始画面不足以保留完整人脸及头顶余量',
             '与已发布内容文字指纹重复：转写片段重合 89%（BVexample）']
    failures=[dict(stage='part-quality',part=i,reason=r,retryable=False)
              for i,r in enumerate(reasons,1)]
    return [cues,picks,failures,start,review,T,T,T]


def test_excludes_whole_answers_and_stays_baseline(monkeypatch):
    args=example()
    assert exhausted_ranges(*args)==((2,7),(17,23))
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE',T)
    with writer_profile(True):
        assert experiment.profile()==BASELINE
    assert experiment.profile()==T
    result=experiment.production_result(T,[dict(editorial_profile=BASELINE)],args[4])
    assert result['baseline_accepted']==1 and result['experiment_accepted']==0


def test_never_retry_incomplete_or_unknown_failures():
    for i in range(3):
        for patch in (dict(part=4),dict(retryable=True),dict(stage='other'),dict(reason='服务状态未知')):
            args=example()
            args[2][i].update(patch)
            assert not exhausted_ranges(*args)
    args=example()
    args[2].pop()
    assert not exhausted_ranges(*args)


def test_never_compete_with_pending_story_or_missing_control():
    for patch in (dict(selection_completed=False),dict(retryable=True),dict(unresolved=['pending']),
                  dict(selected=[]),dict(excluded_published=[])):
        args=example()
        args[4].update(patch)
        assert not exhausted_ranges(*args)
    args=example()
    args[1][1]['end']=6
    assert not exhausted_ranges(*args)
    for i in (5,6,7):
        args=example()
        args[i]=BASELINE
        assert not exhausted_ranges(*args)
