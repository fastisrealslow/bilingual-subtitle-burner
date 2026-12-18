from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from title_rewrite import reported_position_error as issue


def test_position():
    src='后来没关注。几年前我买了，查账我还有几百股，他都卖了。'
    assert issue('已经退出','',src)
    assert issue('','因负债清仓',src)
    assert not issue('我没有退出','仍有持仓',src)
    assert not issue('后来清仓','',src+'我后来清仓。')


def test_joke():
    src='我开玩笑说我要赚八倍。'
    assert issue('目标赚八倍','',src)
    assert issue('开玩笑说赚八倍','想赚八倍',src)
    assert not issue('开玩笑说赚八倍','当时的玩笑',src)
    assert not issue('想赚八倍','', '我要赚八倍。')
