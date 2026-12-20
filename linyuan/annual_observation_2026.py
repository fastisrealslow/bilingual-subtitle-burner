"""Edit one existing archive only. No changes to regular queues."""
import base64
import contextlib
import hashlib
import io
import json
import logging
import os
import zipfile
from fc.reviewed_updates import payload_for
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from ci_upload import checksum, sdk, deadline
from platform_collections import Client, OWNER_MID, CREATOR

OLD = '一件衣服打九折，要多卖几件才能保住毛利？｜2027消费展望'
TOPIC = '商业财经哔门会'
TOPIC_ID, MISSION = 1327208, 4074873
TITLE = '林园：效率提高成本降，生产型企业照样能赚钱'
AID,BVID = 117816539744225,'BV17sUpzNEfq'
VIDEO = 'a7514dcf2e38dfbf363fc93a183cf1f5f38178198151496651b0dadb188d7f2d'
COVER = '59b55cdedb94f4d19198afe4dbd23951ff88db6d6856dea132066943fb3c8901'
SOURCE = 'https://m.weibo.cn/detail/5235747051277794'
DESC = """#商业财经哔门会#
一件衣服只卖二三十块，服装厂怎么还能赚钱？林园聊了聊生产效率和成本，又拿汽车和白酒举了例子。

00:00 生产型企业怎么赚钱
00:17 服装厂的生产效率
01:36 汽车降价的例子
02:05 白酒的成本和售价

林园公开访谈节选，个人观点，仅供参考。
素材来源：""" + SOURCE

def materialize():
    r=requests.get('https://api.github.com/repos/fastisrealslow/bilingual-subtitle-burner/actions/artifacts/17215195450/zip',
                   headers={'Authorization':'Bearer '+os.environ['GH_TOKEN']},timeout=60)
    r.raise_for_status()
    path=Path(os.environ['RUNNER_TEMP'])/'final_3.mp4'
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        cover=z.read('cover_3.jpg')
        path.write_bytes(z.read('final_3.mp4'))
    if checksum(path) != VIDEO or hashlib.sha256(cover).hexdigest() != COVER:
        raise ValueError('Media mismatch')
    return path, cover


def detail(c):
    view=c.call('/x/vupre/web/archive/view',params=dict(aid=AID))
    a=view['archive']
    if (a['aid']!=AID or a['bvid']!=BVID or a['title']!=OLD or a['mission_id']!=MISSION
        or a['topic_id']!=TOPIC_ID or len(view['videos'])!=1 or int(view['videos'][0]['cid'])!=44603671207):
        raise ValueError('Archive changed')
    return view

def upload(raw, video, cover,c):
    jar = {r['name']:r['value'] for r in json.loads(raw.lstrip('\ufeff'))['cookie_info']['cookies']}
    client,data = sdk()
    session = client._BiliBili__session
    session.mount('https://', requests.adapters.HTTPAdapter(max_retries=0))
    client.login_by_cookies(jar)
    if session.get('https://api.bilibili.com/x/web-interface/nav',timeout=12).json()['data']['mid'] != OWNER_MID:
        raise ValueError('Wrong uploader')
    uploaded = client.upload_file(str(video),lines='qn',tasks=1)
    if not uploaded.get('filename') or checksum(video) != VIDEO:
        raise ValueError('Transfer failed')
    res = session.post(CREATOR+'/x/vu/web/cover/up',data={
        'cover': b'data:image/jpeg;base64,'+base64.b64encode(cover),
        'csrf':jar['bili_jct']},timeout=30,allow_redirects=False).json()
    if res.get('code') != 0 or not res.get('data',{}).get('url'):
        raise ValueError('Cover not accepted')
    submission=payload_for(detail(c),dict(bvid=BVID,old_title=OLD,title=TITLE),
                           res['data']['url'],uploaded['filename'])
    submission.pop('desc_v2',None)
    submission.update(desc=DESC,dynamic='',copyright=3,source=SOURCE,tid=207,
        creation_statement={'id':4},tag=TOPIC+',林园,价值投资,企业经营,消费行业,服装,白酒,行业研究',
        topic_id=TOPIC_ID,mission_id=MISSION,topic_detail=dict(from_topic_id=TOPIC_ID,from_source='arc.web.activity'),
        is_only_self=0)
    Path('/tmp/annual-result.json').write_text('{"status":"submit_pending"}')
    r=session.post(CREATOR+'/x/vu/web/edit',params={'csrf':jar['bili_jct']},json=submission,
                   timeout=30,allow_redirects=False).json()
    info=r.get('data') or {}
    return dict(code=r.get('code'),bvid=info.get('bvid'),aid=info.get('aid'),
                message=str(r.get('message',''))[:100])


def main():
    raw=os.environ['BILIBILI_COOKIES']
    client=Client(raw)
    client.identity()
    detail(client)
    if (os.environ['GITHUB_RUN_ATTEMPT']!='1' or
            datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d')!='20261220'):
        raise ValueError('One-off window closed')
    topic=client.call('/x/vupre/web/topic/info',params=dict(topic_id=TOPIC_ID))
    link=client.call('/x/vupre/web/topic/mission/check',params=dict(topic_id=TOPIC_ID))
    allowed=client.call('/x/vupre/web/topic/type/check',params=dict(topic_id=TOPIC_ID,type_id=207))
    marks=client.call('/x/vupre/web/archive/pre',params=dict(lang='ch'))['neutral_mark']['mark_list']
    if (topic['name']!=TOPIC or topic['is_valid'] is not True or topic['mission_id']!=MISSION
            or link['mission_id']!=MISSION or link['state']!=1 or allowed['code']!=0
            or not any(i['id']==4 and i['content']=='个人观点，仅供参考' for i in marks)):
        raise ValueError('Topic or declaration changed')
    video,cover=materialize()
    logging.disable(logging.CRITICAL)
    with deadline(300),contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
        result=upload(raw,video,cover,client)
    return result


if __name__=='__main__':
    try:
        result=main()
    except Exception as exc:
        import traceback
        print('Stopped:',type(exc).__name__,[(t.name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)])
        raise SystemExit(1) from None
    Path('/tmp/annual-result.json').write_text(json.dumps(result,ensure_ascii=False))
    if result.get('code') != 0:
        raise SystemExit(1)
