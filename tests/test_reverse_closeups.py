import unittest
import numpy as np

from reverse_closeups import classify


class TestReverseCloseups(unittest.TestCase):
    def setUp(self):
        self.ref=np.array([1.,0.,0.,0.,0.])
        self.box=(100.,50.,130.,150.)
        self.rows=self.shot(80,.55,1)+self.shot(40,.08,2)+self.shot(80,.57,1)+self.shot(40,.10,2)+self.shot(80,.47,1)
    def shot(self,n,score,axis):
        rows=[]
        for i in range(n):
            v=np.zeros(5)
            v[0]=score
            v[4]=.20*np.sin(i*.4)
            v[axis]=np.sqrt(1-score**2-v[4]**2)
            rows.append((self.box,v))
        return rows

    def check(self,threshold=.45):
        return classify(self.rows,self.ref,15,threshold)

    def test_guest_axis(self):
        ctx,idx,_=self.check()
        self.assertEqual(idx,[20,60,140,180,260,300])
        self.assertEqual(ctx['matched_frames'],240)
        self.assertEqual(ctx['other_face_frames'],80)
        self.assertEqual(ctx['roles'][4]['direct_matches'],80)
        self.assertEqual(ctx['roles'][4]['supporting_shots'],2)

    def test_threshold(self):
        with self.assertRaises(ValueError):self.check(.44)
        with self.assertRaises(ValueError):self.check(.48)

    def test_single_peak_is_not_enough(self):
        self.rows[:80]=self.shot(80,.47,1)
        with self.assertRaises(ValueError):self.check()

    def test_one_third_lacks_direct_anchor(self):
        self.rows[-30:]=self.shot(30,.37,1)
        with self.assertRaises(ValueError):self.check()

    def test_static(self):
        self.rows[:80]=[self.rows[0]]*80
        with self.assertRaises(ValueError):self.check()

    def test_missing(self):
        self.rows[99]=None
        with self.assertRaises(ValueError):self.check()

    def test_host_switch(self):
        self.rows[80:120]=self.shot(40,.08,3)
        with self.assertRaises(ValueError):self.check()

    def test_guest_switch_despite_direct_match(self):
        self.rows[:80]=self.shot(80,.55,3)
        with self.assertRaises(ValueError):self.check()

    def test_drift(self):
        for i in range(40):
            box,v=self.rows[10+i]
            angle=np.pi/2*np.sin(np.pi*i/40)
            v[3]=v[1]*np.sin(angle)
            v[1]*=np.cos(angle)
        with self.assertRaises(ValueError):self.check()

    def test_short_fade(self):
        self.rows.append(None)
        self.assertEqual(self.check()[0]['no_face_frames'],1)
        self.rows.extend([None,None])
        with self.assertRaises(ValueError):self.check()

    def test_negative_control(self):
        for i in [*range(80,120),*range(200,240)]:
            v=self.rows[i][1]
            v[1]=.52
            v[2]=np.sqrt(v[2]**2-v[1]**2)
        with self.assertRaises(ValueError):self.check()

    def test_publication_proof(self):
        import index as fc
        import copy
        from reverse_closeups import ENGINE
        ctx,idx,_=self.check()
        ctx.update(media_sha256='a'*64,source_sha256='b'*64,reference_sha256='c'*64,passed=True,
                   question_times=[[0,7.5],[13.5,16]],
                   jpeg_checks=[dict(frame=i,jpeg_sha256=f'{k:064x}',minimum_support=.55,
                      supporting_shots=2,per_shot_support=[.55,.60],minimum_margin=.2,
                      max_opposite=.2) for k,i in enumerate(idx)])
        meta=dict(render_mode='crop',editorial_profile=fc.experiment.BASELINE,interview_context=ctx,
                  duration_sec=ctx['encoded_duration'],source_sha256='b'*64,fingerprints=dict(sha256='a'*64),
                  layout_proof=dict(mode='landscape',subtitle_position='dedicated_footer'),
                  final_live_identity=dict(sampling_scope='verified_guest_turns',sample_count=6,
                     sample_times=ctx['target_sample_times'],primary_face=True,confidence=.85,
                     motion=dict(passed=True),media_sha256='a'*64,speaker='林园',
                     same_person_frames=[1,2,3,4,5,6],engine=ENGINE))
        self.assertTrue(fc.final_person_verified(meta,delivery=True))
        for change in (lambda m:m['interview_context']['roles'][2].update(direct_matches=0),
                       lambda m:m.update(source_sha256='d'*64),
                       lambda m:m['interview_context'].update(question_times=[[0,1],[2,3]]),
                       lambda m:m['interview_context']['jpeg_checks'][2].update(minimum_support=.2),
                       lambda m:m['final_live_identity'].update(sampling_scope='whole_timeline'),
                       lambda m:m.update(editorial_profile=fc.experiment.TREATMENT),
                       lambda m:m['interview_context']['jpeg_checks'].pop()):
            invalid=copy.deepcopy(meta)
            change(invalid)
            self.assertFalse(fc.final_person_verified(invalid,delivery=True))
