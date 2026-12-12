from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import publishing_experiment as e
from source_profile_feasibility import ordinary_retry_ready as ready,profile_for_source


def test_small_source_remains_a_control_even_after_retry(tmp_path,monkeypatch):
    monkeypatch.setenv('LINYUAN_EDITORIAL_PROFILE',e.TREATMENT)
    request=profile_for_source(dict(passed=True,source_sha256='9'*64,
                                   resolution=dict(width=1058,height=480)),tmp_path)
    assert request==e.TREATMENT and e.profile()==e.BASELINE
    assert ready(request,e.profile(),e.profile(),{},[{}],None)
    result=e.production_result(request,[dict(editorial_profile=e.BASELINE)],{})
    assert result['fallback'] and result['baseline_accepted']==1
    assert result['experiment_accepted']==0 and not result['experiment_complete']


def test_ordinary_retry_never_competes_with_selected_or_pending_stories():
    b,t=e.BASELINE,e.TREATMENT
    done=dict(requested_profile=t,selected=[],selection_completed=True,retryable=False)
    assert ready(t,t,b,done,[{}],None)
    assert ready(b,b,b,{},[{}],None)
    assert not ready(t,t,b,{},[{}],None)
    assert not ready(t,t,t,done,[{}],None)
    assert not ready(t,t,b,done,[{}],0)
    assert not ready(t,t,b,done,[dict(story_selection={'story':True})],None)
    for change in [dict(retryable=True),dict(unresolved=['timeout']),dict(selected=[{}]),dict(selection_completed=False)]:
        assert not ready(t,t,b,{**done,**change},[{}],None)
