import unittest, json
from unittest.mock import patch
from pathlib import Path
from discover import *
class TestDiscovery(unittest.TestCase):
    def setUp(self):self.p=load_profile('munger')
    def test_canonical(self):
        self.assertEqual(canonical('https://www.bilibili.com/video/BV123/?p=2&utm_source=x'),'https://www.bilibili.com/video/BV123?p=2')
        self.assertEqual(canonical('https://haokan.baidu.com/v?pd=abc&vid=12'),'https://haokan.baidu.com/v?vid=12')
        self.assertFalse(canonical('http://example.com/'))
    def test_routes_cover_existing(self):
        src=json.loads((ROOT/'linyuan/monitor_v2_config.json').read_text())
        self.assertEqual(18,len(src));self.assertTrue(set(x['type'] for x in src)<=set(ROUTES))
    def test_subject_and_dedup(self):
        s={'groups':[{'query':'bili','rows':[{'url':'https://www.bilibili.com/video/BVx/?source=a','title':'芒格完整访谈'},{'url':'https://www.bilibili.com/video/BVx/','title':'芒格完整访谈'},{'url':'https://www.bilibili.com/video/BVy/','title':'林园完整访谈'}]}]}
        rows,_=index_rows(s,self.p);self.assertEqual(1,len(rows));self.assertFalse(list(rows.values())[0]['dispatch_allowed'])
    def test_redirect_policy(self):
        # The request wrapper follows only ordinary same-host redirects; an
        # access denial is recorded and never retried.
        import discover
        u='https://buffett.cnbc.com/a'
        bad=HTTPError(u,308,'redirect',{'Location':'https://example.com/b'},None)
        with patch.object(discover.OPENER,'open',side_effect=bad) as req:
            with self.assertRaises(HTTPError):request_html(u,robots=False)
            self.assertEqual(1,req.call_count)
        denied=HTTPError(u,412,'precondition',{},None)
        try:
            with patch.object(discover.OPENER,'open',side_effect=denied) as req:
                with self.assertRaises(HTTPError):request_html(u,robots=False)
                with self.assertRaises(ValueError):request_html(u,robots=False)
                self.assertEqual(1,req.call_count)
        finally:BLOCKED.discard(domain(u))
    def test_offhost(self):
        self.assertEqual([],routes_for('https://youtube.com.evil.example/watch?v=1','Munger'))
    def test_speaker_not_verified(self):
        p=parse_page('<script type="application/ld+json">{"@type":"VideoObject","name":"Charlie Munger","duration":"PT32S"}</script>')
        self.assertEqual('publisher_attribution_only',video_metadata(p,self.p)['speaker_status'])
        self.assertIsNone(video_metadata(p,load_profile('linyuan')))
    def test_short_or_unknown(self):
        for d in ['PT19S','',0]:
            p=parse_page('<script type="application/ld+json">'+json.dumps({'@type':'VideoObject','name':'Charlie Munger','duration':d})+'</script>')
            self.assertIsNone(video_metadata(p,self.p))
    def test_random_no_replacement(self):
        rows={str(i):{'url':str(i),'status':'publisher_metadata_confirmed','duration_sec':60} for i in range(9)}
        a,n=sample(rows,9);b,_=sample(rows,9)
        self.assertEqual(a,b);self.assertEqual(4,len(set(r['url'] for r in a)));self.assertEqual(9,n)
    def test_no_false_production(self):
        r=run(self.p,{'groups':[]},123,False);self.assertEqual(0,r['eligible_for_production']);self.assertEqual([],r['random_four_preview_links'])
if __name__=='__main__':unittest.main()
