from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from title_rewrite import reported_position_error as issue


def test_unresolved_order():
    s='我们在考虑是否应该加仓。'
    assert issue('决定加仓','',s)
    assert issue('','放弃加仓',s)
    assert not issue('是否加仓','',s)
    assert not issue('决定加仓','',s+'最后我决定加仓。')


def test_units():
    s='调查发现就诊量增加一倍。'
    assert issue('','药需翻倍',s)
    assert not issue('就诊量翻倍','',s)
    assert not issue('药需翻倍','',s+'药物需求也翻倍。')
