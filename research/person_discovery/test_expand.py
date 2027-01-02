import unittest
from expand import expand, plan

class TestExpand(unittest.TestCase):
    def test_reuse_native_cursor(self):
        events=[{'query':str(i),'long':i<4} for i in range(6)]
        state={}
        self.assertEqual(['0','1','4'],plan('munger',events,state))
        self.assertEqual(['2','3','5'],plan('munger',events,state))
        self.assertEqual(['0','1','4'],plan('munger',events,state))
    def test_exact_dedup_and_no_promotion(self):
        row={'title':'芒格访谈','url':'https://www.bilibili.com/video/BVx/'}
        snap={'groups':[{'query':'q','rows':[row]}]}
        state={}; events=[]
        a=expand('munger',[snap,snap],state,events)
        b=expand('munger',[snap],state,events)
        self.assertEqual((1,1,0),(a['unique_link_count'],a['new_links'],b['new_links']))
        self.assertEqual(0,a['media_verified']);self.assertFalse(a['rows'][0]['dispatch_allowed'])
