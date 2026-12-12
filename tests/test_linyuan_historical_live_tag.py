import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import cv2
import numpy as np
from reviewed_source_context import historical_tag
from static_corner_repair import upper_band_edge,light_strip_after_logo_failure


def test_year_bound_to_reviewed_source():
    key='1ac91815217231367391258d787fb949968bfd120b138930e6b2b0d19931a350'
    assert historical_tag(key,'林园')=='林园｜原帖标注2021年'
    assert not historical_tag('b'+key[1:],'林园')
    assert not historical_tag(key,'嘉宾')
    assert not historical_tag(None,'林园')


def test_only_persistent_sharp_light_edges(tmp_path):
    frame=np.full((470,632,3),100,np.uint8)
    frame[:22]=243
    assert not upper_band_edge(frame)
    files=[]
    for i in range(6):
        f=tmp_path/f'{i}.png'
        assert cv2.imwrite(str(f),frame)
        files.append(f)
    assert not light_strip_after_logo_failure(files[:5])
    assert light_strip_after_logo_failure(files)==(0,0,1,23/470)
    frame[:22]=100
    for f in files[:2]: assert cv2.imwrite(str(f),frame)
    assert not light_strip_after_logo_failure(files)
    frame[:22]=20
    assert upper_band_edge(frame)==22
    assert not upper_band_edge(frame,light=True)
