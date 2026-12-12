from unittest.mock import patch
import pytest
import live_tracking as t
from keynote_proposals import failed_picture_ranges


def test_obstruction_stays_local():
    with patch.object(t,'shot_crop',side_effect=ValueError('来源角标无法避开且保留完整人脸，须换取景或素材')):
        with pytest.raises(ValueError,match='源 42.68s') as err:
            t.checked_shot_crop(None,None,0,0,1035,(),32,25)
    cues=[dict(start=i*4,end=i*4+4) for i in range(15)]
    reason=dict(part=1,stage='part-quality',retryable=False,reason=str(err.value))
    assert failed_picture_ranges(cues,[dict(start=0,end=14)],[reason])==((10,10),)
    assert not failed_picture_ranges(cues,[dict(start=0,end=8)],[reason])


def test_other_errors_still_reject_whole_clip():
    with patch.object(t,'shot_crop',side_effect=ValueError('other')):
        with pytest.raises(ValueError,match='^other$'):
            t.checked_shot_crop(None,None,0,0,1035,(),32,25)
