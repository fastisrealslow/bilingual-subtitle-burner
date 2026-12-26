from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from story_seat import seat_crop,corner_zones

CORNERS = [(.025,0,.114,.072),(.833,.061,.973,.115),(.886,.121,.973,.157)]
SEAT = [(.032,0,.182,.10),(.769,.192,.87,.278),(.797,.240,.864,.284)]


@pytest.mark.parametrize('width,height', [(1280,720),(1920,1080),(1600,900)])
def test_measure_seat_from_track_and_rescan_inward(width,height):
    k=width/1280
    faces=[(380*k,52*k,108*k,165*k),(403*k,49*k,110*k,165*k)]
    left=seat_crop(width,height,CORNERS,faces)
    right=seat_crop(width,height,CORNERS,[(width-u-a,v,a,b) for u,v,a,b in faces])
    assert left and right and left[0]+right[0]+left[2]==width
    assert len(corner_zones(left,SEAT))==2
    assert not corner_zones(left,SEAT+[(.47,.15,.5,.2)])
    assert not corner_zones(left,SEAT[:1])
    assert not seat_crop(width,height,CORNERS,faces+[(900*k,50*k,108*k,165*k)])
    assert not seat_crop(width,height,CORNERS,faces+[(380*k,1,108*k,165*k)])
    assert not seat_crop(width,height,CORNERS[1:],faces)


def test_measure_again_if_wide_keeps_letters_and_never_cut_a_second_guest(tmp_path,monkeypatch):
    import cv2
    import numpy as np
    import story_window
    sample=tmp_path/'source-sample.mp4'
    writer=cv2.VideoWriter(str(sample),cv2.VideoWriter_fourcc(*'mp4v'),2,(1280,720))
    for _ in range(24):
        writer.write(np.full((720,1280,3),117,np.uint8))
    writer.release()
    monkeypatch.setattr(story_window.subprocess,'run',lambda *a,**k:None)
    def attempt(faces,unclean=False):
        scans=[]
        def logos(path,frames,strict):
            assert strict and frames==12
            if path==sample:return CORNERS
            if path.name=='seat-check.mp4':return SEAT
            return []
        def text(path,frames,strict):
            scans.append(path.name)
            return unclean or len(scans)==1
        return story_window.propose(tmp_path,dict(passed=True,source_sha256='3'*64),
            1280,720,0,12,lambda:lambda f:faces,text,logos)
    guest=(385,53,110,165)
    assert attempt([guest])['native_context_proof']['crop_xywh'][2]<800
    assert not attempt([guest],True)
    assert not attempt([guest,(840,55,113,169)])
