import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from presentation import trim_display_overlap


def test_small_display_overlap_only():
    a=dict(start_sec=2,end_sec=4.08,zh='原文',caption_chars=[['原',2,3],['文',3,4.08]])
    b=dict(start_sec=4,end_sec=6,zh='下一句')
    assert trim_display_overlap([a,b])==[dict(a,end_sec=4),b]
    assert a['end_sec']==4.08
    for bad in (dict(a,end_sec=4.12),dict(a,start_sec=3.5)):
        assert trim_display_overlap([bad,b])==[bad,b]
