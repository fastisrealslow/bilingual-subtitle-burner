import numpy as np
from static_corner_repair import upper_band_edge, persistent_upper_band


def test_locked_strip_above_moving_speaker():
    image=np.full((470,632,3),140,dtype='uint8')
    image[:34]=18
    image[:4,20:460]=[5,210,245]
    edge=upper_band_edge(image)
    assert 33<=edge<=35
    assert persistent_upper_band([edge]*5+[None],470)==(0,0,1,(edge+1)/470)
    assert not persistent_upper_band([edge]*4+[None]*2,470)
    assert not persistent_upper_band([edge]*5+[edge+4],470)
    assert not persistent_upper_band([edge]*4,470)


def test_partial_edges_and_featureless_backdrops_are_not_cropped():
    image=np.full((470,632,3),18,dtype='uint8')
    assert upper_band_edge(image) is None
    image[34:,100:]=170
    assert upper_band_edge(image) is None
    image[34:]=170
    image[:34]=90
    assert upper_band_edge(image) is None
