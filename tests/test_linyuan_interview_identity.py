from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
from interview_identity import sustained_span, confirmed


def test_select_longest():
    assert sustained_span([(i*2, i!=11) for i in range(26)]) == (24,50)


@pytest.mark.parametrize('rows', [
    [(i,True) for i in range(20)],
    [(i*2, i!=6) for i in range(12)],
    [(i*2,True) for i in range(14) if i!=7],
    [(i*4,True) for i in range(12)],
    [(3,True)]*100, []])
def test_fragmented(rows):
    assert sustained_span(rows) is None


@pytest.mark.parametrize('matches,other,allowed,passed', [
    (6,[],True,True), (6,[],False,False), (5,[],True,False), (6,[2],True,False)])
def test_confirm(matches,other,allowed,passed):
    verdict=dict(same_person_frames=list(range(1,matches+1)), different_person_frames=other)
    assert confirmed(verdict, [0,4,8,12,16,20], lambda v,n: allowed and n==6) is passed
    assert not confirmed(verdict, [0,4,8,12,16,19], lambda v,n: True)
