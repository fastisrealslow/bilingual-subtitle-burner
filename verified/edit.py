import base64,json,time,hashlib
from pathlib import Path
from urllib.parse import urlsplit
import index as fc
from reviewed_updates import creator_detail,payload_for
from replace_reported_tracking import client_from_cookies
BV='BV1jbmUzeEEN'
OLD='林园：外资推高消费股估值，投资者需等待错杀机会再入手'
NEW='林园：外资也跟着市场走，基金做配置靠什么？'
URL='https://www.bilibili.com/video/BV1AQ4y1f744'
TAGS='林园,价值投资,外资,资产配置,股票投资'
SLUG='ly-1213-e1034c'
CID=44497243993
AID=117794930692346
MID=275211725
SEASON=9733492
def path(x):return urlsplit(x).path
def work():
    st=fc.load_state()
    b=st['published'][SLUG]
    p,=b['parts']
    assert p['bvid']==BV
    m=json.load(open('/tmp/source/meta.json'))
    if isinstance(m,list):m=m[0]
    entry=next(x for x in fc._latest_dispatches(st) if x['slug']==m['slug'])
    client,csrf=client_from_cookies(MID)
    s=client._BiliBili__session
    def read():
        d=creator_detail(s,BV)
        a=d.get('archive') or d['Archive']
        v,=d['videos']
        assert a['aid']==AID and a['bvid']==BV
        print('studio',a.get('state'),a['title'],v.get('cid'))
        return d,a,v
    d,a,v=read()
    if a['title']==OLD:
        assert p['fingerprints']['sha256']=='fc9113a741c6967c0fcde83030968a8b1480c9090287f3425f68c7685af1183c'
        assert v['cid']==CID and a['state']==0 and path(a['cover'])=='/bfs/archive/efb65f17798b225607794daa7e04135fcb8b3567.jpg'
        view=s.get('https://api.bilibili.com/x/web-interface/view',params=dict(bvid=BV),timeout=30).json()['data']
        assert view['owner']['mid']==MID and view['aid']==AID and view['cid']==CID and view['season_id']==SEASON
        assert 0 not in fc.processed_part_indices(entry)
        uploaded=client.upload_file('/tmp/fixed.mp4',lines='qn',tasks=1)
        name=uploaded['filename']
        assert name
        r=s.post('https://member.bilibili.com/x/vu/web/cover/up',data={'cover':b'data:image/jpeg;base64,'+base64.b64encode(Path('verified/fixed.jpg').read_bytes()),'csrf':csrf},timeout=30).json()
        print('cover',r['code'])
        cover=r['data']['url']
        assert '/bfs/archive/' in cover
        d,a2,v2=read()
        assert a2['title']==OLD and v2['cid']==CID and v2['filename']==v['filename'] and a2['cover']==a['cover']
        payload=payload_for(d,dict(bvid=BV,old_title=OLD,title=NEW),cover,name)
        payload.update(season_id=SEASON,source=URL,desc='00:00 外资也跟着市场走\n00:28 基金做配置靠什么',tag=TAGS,dynamic='')
        payload.pop('desc_v2',None)
        payload['videos'][0]['desc']=''
        if a.get('section_id'):payload['section_id']=a['section_id']
        reply=s.post('https://member.bilibili.com/x/vu/web/edit',params=dict(csrf=csrf),json=payload,timeout=60).json()
        print('archive edit',reply.get('code'),str(reply.get('message'))[:100])
        assert reply['code']==0
        for _ in range(8):
            time.sleep(5)
            d,a,v=read()
            if a['title']==NEW and v['filename']==name:break
        assert v['filename']==name and path(a['cover'])==path(cover)
    assert a['title']==NEW and v.get('cid')!=CID
    if p['title']==NEW:return True
    fp=dict(m['fingerprints'],sha256=hashlib.sha256(Path('/tmp/fixed.mp4').read_bytes()).hexdigest(),similarity_reference='untrimmed parent')
    p['correction']=dict(old_title=OLD,old_cid=CID,old_source=b['source_url'],old_fingerprints=p['fingerprints'],new_cid=v.get('cid'),cover=path(a['cover']),source_slug=m['slug'],cover_time=50.445)
    fields=dict(title=NEW,duration_sec=53.2,resolution=dict(width=720,height=1280,short_edge=720),fingerprints=fp)
    p.update(**fields,source_segments=[dict(start=2047.16,end=2100.36)],source_sha256=m['source_sha256'],render_mode='live_video_card',tags=TAGS.split(','),cover_style='editorial',mother_source_resolution=m.get('mother_source_resolution'))
    b.update(**fields,vertical=True,source_url=URL,source_platform='bilibili')
    fc.mark_part_processed(entry,0)
    assert fc.save_state(st) is not False
    fresh=fc.load_state()
    assert fresh['published'][SLUG]['parts'][0]['title']==NEW
    assert 0 in fc.processed_part_indices(next(x for x in fc._latest_dispatches(fresh) if x['slug']==m['slug']))
    print('verified original BV and inventory')
    return True
assert fc.run_with_lease('publish',work) is True
