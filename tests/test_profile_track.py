import unittest
import numpy as np
from profile_track import verify


class TestProfileTrack(unittest.TestCase):
    def setUp(self):
        self.ref=np.array([1.,0.,0.])
        self.box=(50.,50.,120.,150.)
        self.anchor=(self.box,np.array([.60,.80,0.]))
        self.side=(self.box,np.array([.30,np.sqrt(.91),0.]))
        self.host=(self.box,np.array([0.,0.,1.]))
        self.rows=[None]*75+[self.anchor if i%3==0 else self.side for i in range(480)]+[None]*45
        self.indices=[72,143,215,286,358,429]
        self.samples=[self.rows[i] for i in self.indices]

    def result(self,threshold=.45):
        return verify(self.rows,self.samples,self.indices,self.ref,24,threshold)

    def test_fixed_six(self):
        proof=self.result()
        self.assertEqual(list(proof['sample_group_scores']),[2,3,4,5,6])
        self.assertEqual(proof['direct_matches'],160)
        self.assertFalse(proof['final_quality_approved'])

    def test_missing_detection(self):
        self.rows[310]=None
        self.assertIsNone(self.result())

    def test_switch(self):
        self.rows[310]=self.host
        self.assertIsNone(self.result())

    def test_geometry_cut(self):
        self.rows[310]=((300.,50.,120.,150.),self.side[1])
        self.assertIsNone(self.result())

    def test_no_borrowing_from_neighboring_thirds(self):
        self.rows[235:395]=[self.side]*160
        self.assertIsNone(self.result())

    def test_no_substitute_sample(self):
        self.samples[1]=self.host
        self.assertIsNone(self.result())

    def test_two_missing_samples(self):
        self.samples[2]=None
        self.assertIsNone(self.result())

    def test_threshold(self):
        self.assertIsNone(self.result(.44))
        self.assertIsNone(self.result(.61))

    def test_no_gradual_drift(self):
        for i in range(101):
            angle=np.sin(np.pi*i/100)*np.pi/2
            self.rows[250+i]=(self.box,self.side[1]*np.cos(angle)+self.host[1]*np.sin(angle))
        self.assertIsNone(self.result())
