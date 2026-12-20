"""One metadata correction. Never upload or replace media."""
import os
import time
from fc.reviewed_updates import payload_for
from platform_collections import Client

BVID='BV17sUpzNEfq'
AID=117816539744225
CID=44603803906
TITLE='林园：效率提高成本降，生产型企业照样能赚钱'


def read(client):
    d=client.call('/x/vupre/web/archive/view',params=dict(aid=AID))
    a=d['archive']
    assert (a['bvid'],a['aid'],a['title'],a['topic_id'],a['mission_id'])==(BVID,AID,TITLE,1327208,4074873)
    assert len(d['videos'])==1 and int(d['videos'][0]['cid'])==CID
    return d


if __name__=='__main__':
    c=Client(os.environ['BILIBILI_COOKIES'])
    c.identity()
    view=read(c)
    a=view['archive']
    public=c.video(BVID)
    assert public['state']==0 and public['cid']==CID and public['desc'].strip()==a['desc'].strip()
    desc,sep,end=a['desc'].strip().rpartition('\n')
    assert sep and end.strip()=='素材来源：https://m.weibo.cn/detail/5235747051277794'
    payload=payload_for(view,dict(bvid=BVID,old_title=TITLE,title=TITLE),a['cover'])
    for key in ('desc_v2','creation_statement','copyright','source'):
        payload.pop(key,None)
    payload.update(desc=desc.rstrip(),topic_id=a['topic_id'],
                   topic_detail=dict(from_topic_id=a['topic_id'],from_source='arc.web.activity'))
    c.call('/x/vu/web/edit',payload=payload)
    print('edit accepted',flush=True)
    time.sleep(4)
    current=read(c)['archive']
    print('description matched',current['desc'].strip()==desc.rstrip(),
          'statement',current.get('creation_statement'),'copyright',current.get('copyright'))
