from guest_panel import caption_retry
from copy import deepcopy
import pytest


def example():
    return dict(passed=True,frames=300,matched_frames=300,decoded_frames=300,encoded_frames=300,
                other_face_frames=0,framing=dict(caption_fit=dict(verified_frames=300,source_frames=300,
                  method='uniform_caption_clearance',active_size=[564,624],output_size=[680,752])))


REGION=dict(x=20,y=256,width=680,height=752)
ERROR=ValueError('画内字幕在第 57 个抽检帧可能遮住人物面部')


def test_retry_keeps_first_objection_and_measurements():
    before=example()
    record=deepcopy(before)
    proposal=caption_retry(before,REGION,888,ERROR)
    assert record==before
    assert 'caption_fit' not in proposal['framing']
    assert proposal['framing']['prior_caption_fit']['objection']==str(ERROR)
    assert not caption_retry(proposal,REGION,888,ERROR)


@pytest.mark.parametrize('change',[
    dict(passed=False),dict(matched_frames=299),dict(other_face_frames=1),
    dict(mode='interview'),dict(encoded_frames=299),dict(framing={})])
def test_reject_incomplete_or_conflicting_evidence(change):
    assert not caption_retry(dict(example(),**change),REGION,888,ERROR)


def test_no_resize_for_another_issue():
    assert not caption_retry(example(),REGION,888,ValueError('头顶部不足'))
    assert not caption_retry(example(),REGION,876,ERROR)
    item=example()
    item['framing']['caption_fit']['background']='plain'
    assert not caption_retry(item,REGION,888,ERROR)


@pytest.mark.parametrize('condition', ['valid','shared','short','extra','late_face','small','unverified'])
def test_measure_real_caption_pixels(monkeypatch,tmp_path,condition):
    import cv2
    import numpy as np
    from guest_panel import verify_empty_footer
    f=np.full((752,680,3),[43,28,16],dtype=np.uint8)
    f[:620]=191
    frames=[f.copy() for _ in range(3)]
    if condition=='late_face':frames[-1][631,341]=125
    if condition=='short':frames.pop()
    if condition=='extra':frames.append(f)
    class Stream:
        def read(self):return (True,frames.pop(0)) if frames else (False,None)
        def release(self):pass
    monkeypatch.setattr(cv2,'VideoCapture',lambda *args:Stream())
    t=example()
    t.update(frames=3,matched_frames=3)
    fit=t['framing']['caption_fit']
    fit.update(active_size=[560,620],background='plain',verified_frames=3,source_frames=3)
    if condition=='small':fit['active_size']=[550,608]
    if condition=='unverified':t['matched_frames']=2
    out=tmp_path/'plate.mp4'
    out.write_bytes(b'plate')
    def check():
        return verify_empty_footer(out,t,REGION,880 if condition=='shared' else 888)
    if condition=='valid':
        proof=check()
        assert proof['frames']==3 and proof['top']-proof['solid_from']==8
    else:
        with pytest.raises(ValueError):check()
