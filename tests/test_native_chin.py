import unittest
from native_chin import remeasure

class Frame:
    shape=(720,1280,3)

class Detector:
    def __init__(self,bases):self.bases=iter(bases)
    def setInputSize(self,s):self.scale=s[0]/1280
    def detect(self,img):
        b=next(self.bases)
        if b is None:return 0,None
        row=list(FACE)
        row[3]=b-row[1]
        return 1,[[v*self.scale for v in row[:14]]+[.97]]

FACE=[620,358,200,272,690,450,780,470,724,524,670,548,749,566,.97]
MARK=[(0,631.2/720,1,1)]

class TestNative(unittest.TestCase):
    def run_case(self,bases,marks=MARK):
        import numpy as np
        return remeasure(np.zeros(Frame.shape,dtype=np.uint8),FACE,marks,Detector(bases),10)
    def test_clear(self):
        f,e=self.run_case([623,624])
        self.assertLessEqual(f[1]+f[3]+2,630)
        self.assertLessEqual(f[1]-.22*f[3],358-.22*272)
        self.assertEqual(f[4:],FACE[4:])
        self.assertEqual(e['frame'],10)
    def test_reject(self):
        for pair in ([None,623],[623,None],[620,626],[628,628],[610,609]):
            self.assertIsNone(self.run_case(pair))
        for marks in ([],[(0,.84,1,1)],[(.1,.875,1,1)],[(0,.9,1,1)]):
            self.assertIsNone(self.run_case([],marks))
