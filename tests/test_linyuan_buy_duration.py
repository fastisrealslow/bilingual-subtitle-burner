import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from title_quantity_context import error

def test_buy_time_not_holding_period():
    source='买入和持有是完全两个系统。茅台我买买入花了两年多时间。之后一直持有到今天。'
    assert error('林园：持有茅台两年多，现在觉得高了不买','',source)
    assert error('林园谈茅台','持股2年',source)
    assert not error('林园：买入茅台花了两年多','',source)
    assert not error('继续持有茅台','',source)
    assert not error('持有2年','',source+'后来我持有了两年。')
    assert not error('持有12年','','我建仓用了两年。')
    assert error('持有三个月','','我建仓用了3个月。')
    assert not error('持有三年','','我建仓用了3个月。')
