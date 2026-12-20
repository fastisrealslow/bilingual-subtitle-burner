import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import title_rewrite as T


@pytest.mark.parametrize('title,cover,term', [
    ('股市上涨促进新生儿出生是长期新景象，但老龄化仍麻烦','股市上涨促新生，老龄化仍麻烦','新生儿'),
    ('持有人要看现金流','持有人要看现金','现金流'),
    ('公司提高股息率','公司提高股息','股息率'),
    ('大跌之后关注可转债','大跌后关注可转','可转债'),
    ('最重要的是消费者','最重要的是消费','消费者'),
])
def test_ambiguous_compaction(title,cover,term):
    assert T.truncated_cover_term(title,cover)==term
    assert T.truncated_cover_term(title,title) is None


def test_different_objects_are_not_conflated():
    assert T.truncated_cover_term('手上有现金，也要看现金流','手上有现金') is None
    assert T.truncated_cover_term('行业迎来新生','行业迎来新生') is None


def test_generation_rejects_truncated_cover_before_review():
    proposal=dict(title='林园：股市上涨促进新生儿出生是长期新景象，但老龄化仍麻烦',
                  cover_title='股市上涨促新生，老龄化仍麻烦')
    assert '新生儿' in T._candidate_error(proposal, proposal['title'], '林园', ())
