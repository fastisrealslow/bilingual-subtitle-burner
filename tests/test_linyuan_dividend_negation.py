from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import title_rewrite as rewrite

def test_dividend_is_not_the_financing_negation():
    body='每年都分，你不要留钱，全部给我分了，你也不要融资。都分红了。'
    for title,cover in [('好企业只分红不分钱','分红'),('好企业的标准','分红却不分钱')]:
        assert rewrite.relation_error(title,cover,body)
    assert not rewrite.dividend_negation_error('把利润全分掉，也不要融资','分红',body)
    assert not rewrite.dividend_negation_error('分红不分钱','分红','有些企业分红不分钱，只送股。')
