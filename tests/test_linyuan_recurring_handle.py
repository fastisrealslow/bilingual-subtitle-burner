from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from recurring_handle import account_marks


def hit(frame, text='@园园滚雪球', score=.999):
    return dict(frame=frame, text=text, confidence=score, rect=[frame/10,.8,.9,.9])


def test_reappears_across_shots():
    assert account_marks([hit(2),hit(3,'＠园园滚雪球')]) == [(.2,.8,.9,.9),(.3,.8,.9,.9)]


def test_do_not_vote_twice_or_match_email():
    for other in (hit(2),hit(3,score=.93),hit(3,'@别的账号')):
        assert not account_marks([hit(2),other])
    assert not account_marks([hit(2,'name@example.org'),hit(3,'name@example.org')])


def test_single_shot_only_constrains_that_shot():
    assert not account_marks([hit(2)])
    assert account_marks([hit(2)],shot_local=True) == [(.2,.8,.9,.9)]
