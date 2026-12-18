from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from historical_queue import portrait_batch,task
from native_portrait_search import clean_bottom


def test_only_original_portrait_interval():
    rows=portrait_batch()
    assert len(rows)==1
    assert task(rows[0]['child'])==rows[0]
    assert rows[0]['ranges']==rows[0]['retry']['ranges']


def test_ocr_forbids_text_over_face_and_removes_captions():
    import numpy as np
    frame=np.zeros((700,600,3),dtype=np.uint8)
    def check(boxes):
        return clean_bottom(frame,lambda *a,**kw:(boxes,None),lambda f,b,e:b)
    assert check([])==700
    assert check([[(30,600),(70,620)]])==592
    assert check([[(50,350),(90,400)]])==0
