import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import headline_policy as policy
import title_rewrite as writer
import pytest


def test_realised_return_only():
    assert policy.complete('股息我的本金已经回来了')
    assert not policy.personal_dividend_receipt('股息我的本金还没回来')
    assert not policy.personal_dividend_receipt('如果分红我的本金回来了')


def test_still_requires_independent_review():
    source='公司有分配。股息我的本金已经回来了。'
    calls=[]
    def review(prompt,schema):
        calls.append(prompt)
        raise RuntimeError('offline')
    with pytest.raises((RuntimeError,ValueError)):
        writer._extractive(source,'嘉宾',[],guest_passages=[source],reviewer=review)
    assert calls and '股息我的本金已经回来了' in calls[0]
