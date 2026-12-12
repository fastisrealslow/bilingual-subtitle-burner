from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from title_quantity_context import error


def test_nonzero_outlay():
    source='我每年不需要再很大的投入，我都能产出利润。'
    assert error('酒行业无需追加投入就能持续产出利润很特殊','',source)
    assert error('酒行业','零追加投入',source)
    assert not error('酒行业不需要很大投入就能产出利润','',source)
    assert not error('酒行业无需投入太多','',source)
    assert not error('酒行业无需追加投入','','不用再投入一分钱。')


def test_dividend_scope():
    source='并不是说高股息率就是最好的投资。'
    assert error('高股息率不是最好投资','',source)
    assert not error('高股息率不一定是最好的投资','',source)
    assert not error('高股息率不是最好投资','','高股息率不是最好的投资。')
