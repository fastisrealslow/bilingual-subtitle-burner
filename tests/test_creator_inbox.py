from pathlib import Path
import sys
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import creator_inbox as inbox

def row(i,root=0,parent=0,mid=7,oid=90):
    return dict(rpid=i,type=1,root=root,parent=parent,ctime=i,oid=oid,
                title='旧稿',bvid='BV17YSYzYENj',mid=mid,state=0,content={'message':'观众'+str(i)})

class TestInbox(unittest.TestCase):
    def test_parent_not_thread(self):
        a=row(1)
        b=row(2,1,1)
        c=row(3,1,2,inbox.OWNER_MID)
        d=row(4,1,3)
        self.assertEqual(inbox.pending([a,b,c,d]),[a,d])
        self.assertEqual(inbox.pending([a,row(9,1,1,inbox.OWNER_MID,100)]),[a])
        self.assertEqual(inbox.pending([a,row(8,1,0,inbox.OWNER_MID)]),[])

    @patch('creator_inbox.time.sleep')
    def test_all_pages(self,sleep):
        client=Mock()
        client.call.side_effect=[dict(page={'total':3,'size':2},list=[row(4),row(3)]),
                                 dict(page={'total':3,'size':2},list=[row(3),row(1)])]
        self.assertEqual([x['rpid'] for x in inbox.scan(client)],[4,3,1])
        self.assertEqual([a.kwargs['params']['pn'] for a in client.call.call_args_list],[1,2])
        client.identity.assert_called_once()

    def test_held_and_invisible(self):
        r=row(10)
        self.assertFalse(inbox.allowed(r,{inbox.receipt_key(r):dict(status='reserved')}))
        self.assertFalse(inbox.allowed(dict(r,state=5,invisible=True),{}))
        self.assertEqual(inbox.report([r],{},{inbox.digest(r):'已经拟好'}),[])
        self.assertNotEqual(inbox.digest(r),inbox.digest(dict(r,content={'message':'变更'})))

    def test_precise_target(self):
        c=Mock()
        c.call.return_value={'rpid':8}
        for r in (row(1),row(5,1,3)):
            self.assertEqual(inbox.submit(c,r,'谢谢补充'),8)
            payload=c.call.call_args.kwargs['payload']
            self.assertEqual((payload['oid'],payload['root'],payload['parent']),(90,1,r['rpid']))

    @patch('creator_inbox.time.sleep')
    def test_check_nested_all_pages(self,sleep):
        client=Mock()
        r=row(2,1,1)
        client.video.return_value=dict(aid=90,state=0,bvid=r['bvid'])
        client.call.side_effect=[dict(root=row(1),page={'count':2},replies=[r]),
            dict(root=row(1),page={'count':2},replies=[row(3,1,2,inbox.OWNER_MID)])]
        self.assertEqual(inbox.check(client,r),'already_replied')

    @patch('creator_inbox.Client')
    @patch.dict('os.environ',{'BILIBILI_COOKIES':'test'})
    @patch('creator_inbox.check',return_value='ready')
    @patch('creator_inbox.submit',side_effect=TimeoutError)
    def test_timeout_does_not_send_twice(self,post,*_):
        r=row(3)
        h={}
        def record(key,status):h[key]=dict(status=status)
        args=(Mock(),[r],{inbox.digest(r):'谢谢提醒'},record,h)
        with self.assertRaises(TimeoutError):inbox.deliver(*args)
        inbox.deliver(*args)
        post.assert_called_once()

    def test_state_five_requires_matching_logged_out_view(self):
        client=Mock()
        client.video.return_value=dict(aid=90,state=0,bvid='BV17YSYzYENj')
        r=dict(row(2,1,1),state=5)
        public=Mock()
        public.call.return_value=dict(root=row(1),page={'count':1},replies=[r])
        self.assertEqual(inbox.check(client,r),'unavailable')
        self.assertEqual(inbox.check(client,r,public),'ready')
        public.call.return_value=dict(root=row(1),page={'count':0},replies=[])
        self.assertEqual(inbox.check(client,r,public),'unavailable')
        client.call.assert_not_called()

    @patch('creator_inbox.Client')
    @patch.dict('os.environ',{'BILIBILI_COOKIES':'test'})
    @patch('creator_inbox.check',return_value='ready')
    @patch('creator_inbox.submit')
    def test_skip_blocked_without_changing_relations(self,post,*_):
        from platform_collections import CollectionError
        post.side_effect=CollectionError('api_12054')
        r=row(3)
        h={}
        def record(key,status):h[key]=dict(status=status)
        args=(Mock(),[r],{inbox.digest(r):'谢谢提醒'},record,h)
        inbox.deliver(*args)
        self.assertEqual(h[inbox.receipt_key(r)]['status'],'blacklisted')
        inbox.deliver(*args)
        post.assert_called_once()

    @patch('creator_inbox.time.sleep')
    def test_follow_up_matches_digest_not_video_age(self,sleep):
        c=Mock()
        c.call.side_effect=[dict(page=dict(total=4,size=1),list=[row(5)]),
                            dict(page=dict(total=4,size=1),list=[row(3)])]
        rows=inbox.scan(c,[inbox.digest(row(3))])
        self.assertEqual([x['rpid'] for x in rows],[5,3])
        self.assertEqual(c.call.call_count,2)
