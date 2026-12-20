import time,os
from urllib.parse import urlsplit
from pathlib import Path
import index as fc
from check import sha
from reviewed_updates import creator_detail,payload_for
from replace_reported_tracking import client_from_cookies
from produce_cn import _video_frame_fingerprints
BV='BV1GwUVzFELU'
TITLE='林园：不像汽车可存放，白酒积压麻烦'
AID=117811959633822
CID=44582374334
MID=275211725
SEASON=9733492
COVER='/bfs/archive/219f907c93779e0bb2c55cffd40cac3046339942.jpg'
SLUG='ly-hist5-1201-bbbeca'
OLD='c9e9814630146aa24236f12e5e01e4733c7972b0d31c3a45d67bf1745fecd3ef'
src=Path('/tmp/new.mp4')
digest=sha(src)
frames=_video_frame_fingerprints(src)
def work():
    state=fc.load_state()
    batch=state['published'][SLUG]
    part,=batch['parts']
    assert batch['bvid']==part['bvid']==BV and part['title']==TITLE
    assert part['fingerprints']['sha256']==OLD and part['source_sha256']==sha('/tmp/source/video.mp4')
    client,csrf=client_from_cookies(MID)
    s=client._BiliBili__session
    def read():
        data=creator_detail(s,BV)
        a=data.get('archive') or data['Archive']
        v,=data['videos']
        assert a['aid']==AID and a['bvid']==BV and a['title']==TITLE
        assert urlsplit(a['cover']).path==COVER
        print('studio',a['state'],v.get('cid'))
        return data,a,v
    data,a,v=read()
    assert a['state']==0 and v['cid']==CID
    view=s.get('https://api.bilibili.com/x/web-interface/view',params=dict(bvid=BV),timeout=30).json()['data']
    assert view['owner']['mid']==MID and view['aid']==AID and view['cid']==CID and view['season_id']==SEASON
    assert view['title']==TITLE and urlsplit(view['pic']).path==COVER and len(view['pages'])==1
    key='wine_portrait_revision'
    assert not part.get(key)
    name=client.upload_file(str(src),lines='qn',tasks=1)['filename']
    assert name and name!=v['filename']
    data,a2,v2=read()
    assert a2['state']==0 and v2['cid']==CID and v2['filename']==v['filename']
    assert all(a.get(k)==a2.get(k) for k in ('desc','tag','tid','copyright','source','is_only_self'))
    payload=payload_for(data,dict(bvid=BV,old_title=TITLE,title=TITLE),a['cover'],name)
    payload['season_id']=SEASON
    if a.get('section_id'):payload['section_id']=a['section_id']
    if v.get('title'):payload['videos'][0]['title']=v['title']
    txn=dict(status='edit_requested',old_cid=CID,previous_sha256=OLD,video_sha256=digest,run_id=os.environ['GITHUB_RUN_ID'],layout='in_picture',ts=int(time.time()))
    part[key]=txn
    assert fc.save_state(state) is not False and fc.load_state()['published'][SLUG]['parts'][0][key]==txn
    reply=s.post('https://member.bilibili.com/x/vu/web/edit',params=dict(csrf=csrf),json=payload,timeout=60).json()
    print('archive edit',reply.get('code'),str(reply.get('message'))[:85])
    assert reply['code']==0
    for _ in range(12):
        time.sleep(5)
        _,new,vid=read()
        if vid.get('filename')==name and vid.get('cid') not in (None,0,CID):break
    assert vid.get('filename')==name and vid.get('cid') not in (None,0,CID)
    state=fc.load_state()
    batch=state['published'][SLUG]
    part,=batch['parts']
    assert part[key]==txn
    part[key].update(new_cid=vid['cid'],status='studio_verified',previous_dhash=part['fingerprints'].get('video_dhash'))
    for row in (part,batch):
        row['fingerprints'].update(sha256=digest,video_dhash=frames)
    assert fc.save_state(state) is not False
    assert fc.load_state()['published'][SLUG]['parts'][0][key]['new_cid']==vid['cid']
    print('verified original BV and updated media receipt')
    return True
assert fc.run_with_lease('publish',work) is True
