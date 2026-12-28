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


@pytest.mark.parametrize('marks',[[],[(.1,0,.24,.1)]])
def test_source_edge_is_not_reported_as_a_logo(marks):
    from stable_framing import StableFraming
    from story_turn import framing_failure
    with pytest.raises(ValueError) as exc:
        t.checked_shot_crop(StableFraming(25),[320,240,180,245],854,480,10,marks,90,25)
    record=exc.value.frame_obstruction
    assert record['kind']=='frame_edge' and record['edge_overflow_px']=={'bottom':7}
    assert 'source_mark' not in record and '角标' not in record['reason']
    assert record['frame']==100 and record['final_quality_approved'] is False
    assert framing_failure(str(exc.value))==4


def test_real_overlay_intersection_remains_distinct():
    from stable_framing import StableFraming
    with pytest.raises(ValueError) as exc:
        t.checked_shot_crop(StableFraming(25),[320,200,180,220],854,480,10,
                            [(.39,.4,.52,.55)],90,25)
    record=exc.value.frame_obstruction
    assert record['kind']=='overlay' and record['source_mark'] and not record['edge_overflow_px']
