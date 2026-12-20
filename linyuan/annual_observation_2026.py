"""One reviewed, hash-bound account original. No changes to regular queues."""
import base64
import contextlib
import hashlib
import io
import json
import logging
import os
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from ci_upload import checksum, sdk, deadline
from platform_collections import Client, OWNER_MID, CREATOR

TITLE = '一件衣服打九折，要多卖几件才能保住毛利？｜2027消费展望'
TOPIC = '商业财经哔门会'
TOPIC_ID, MISSION = 1327208, 4074873
BLOBS = ["8ba820625177e1c99f9427709d4549fb0fc9aacb","ef1fa82165f573b7362e8b47ce97e6eba0e4a455","e29fb95a630a0d420fa9a4eb383cc20b57ff7533","393b7dbb5e4d7cdf3c867eefe032dde86ed6c71c","9bff0019f65980b0d53669d59296187c79819eea","be67ba7164257f1d1872a58ea59c8eb11da6ef16","8bb906239a0d8990360d7052ea764ebae184e1b5","660dc8421d43ab3e30495d1fe1b5066b666057cb","59439a4a043db04d1bd21ae3ac3a5b853dc67c51"]
VIDEO = 'dd897f3cbce10bc11f80ef69d30c8576a541ca91b2822102577a2c989a2287d4'
COVER = 'dd55bd6b40cbc12d6c07bc8be2c1ef001e4e4d1d89085ab1b336b5de40418bee'
DESC = """#商业财经哔门会#
一家店把衣服从100元降到90元，哪怕多卖两成，毛利也可能少两成。进价再降5元，结果就变了。

用2026年前11个月的零售数据和一个假设算例，聊聊2027年观察消费企业时，为什么要把销量、库存周转和毛利放在一起看。

00:17 2026年消费数据
00:37 服装店的毛利账
01:12 进价降5元会怎样
01:29 2027年看什么

数据来源：国家统计局，2026年12月15日发布的1—11月份社会消费品零售数据，增速为名义同比。
https://www.stats.gov.cn/xxgk/sjfb/zxfb2020/202612/t20261215_1966080.html
园来滚雪球原创图解，含AI生成内容及配音。算例为假设，非真实企业数据。个人观点，仅供参考。"""


def materialize():
    def blob(sha):
        r = requests.get('https://api.github.com/repos/fastisrealslow/bilingual-subtitle-burner/git/blobs/'+sha,
                         headers={'Authorization':'Bearer '+os.environ['GH_TOKEN']}, timeout=25)
        r.raise_for_status()
        return base64.b64decode(r.json()['content'])
    cover = blob(BLOBS[0])
    path = Path(os.environ['RUNNER_TEMP']) / 'annual.mp4'
    path.write_bytes(b''.join(blob(s) for s in BLOBS[1:]))
    if checksum(path) != VIDEO or hashlib.sha256(cover).hexdigest() != COVER:
        raise ValueError('Media mismatch')
    return path, cover


def previous(c):
    rows = c.call('/x/web/archives', params=dict(status='pubed,not_pubed,is_pubing', pn=1,ps=50,coop=1,interactive=1))['arc_audits']
    if not rows:
        raise ValueError('No archive evidence')
    for row in rows:
        item = row.get('Archive') or row['archive']
        if item['mid'] != OWNER_MID:
            raise ValueError('Wrong account')
        if item['title'] == TITLE or '衣服打九折' in item['title']:
            return {k:item.get(k) for k in ('bvid','aid','state','is_only_self','no_public','copyright','duration')}


def upload(raw, video, cover):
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
    uploaded['title'] = TITLE
    data.append(uploaded)
    submission = asdict(data)
    submission.pop('source',None)
    submission.update(title=TITLE, desc=DESC, copyright=1, tid=207,
        creation_statement={'id':1},cover=res['data']['url'],
        tag=TOPIC+',商业财经年度观察,消费,零售,服装,商业分析,2027展望',
        topic_id=TOPIC_ID,mission_id=MISSION,topic_detail=dict(from_topic_id=TOPIC_ID,from_source='arc.web.activity'),
        is_only_self=0)
    Path('/tmp/annual-result.json').write_text('{"status":"submit_pending"}')
    r=session.post(CREATOR+'/x/vu/web/add',params={'csrf':jar['bili_jct']},json=submission,
                   timeout=30,allow_redirects=False).json()
    info=r.get('data') or {}
    return dict(code=r.get('code'),bvid=info.get('bvid'),aid=info.get('aid'),
                message=str(r.get('message',''))[:100])


def main():
    raw=os.environ['BILIBILI_COOKIES']
    client=Client(raw)
    client.identity()
    found=previous(client)
    if found:
        return dict(existing=found)
    if (os.environ['GITHUB_RUN_ATTEMPT']!='1' or
            datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d')!='20261220'):
        raise ValueError('One-off window closed')
    topic=client.call('/x/vupre/web/topic/info',params=dict(topic_id=TOPIC_ID))
    link=client.call('/x/vupre/web/topic/mission/check',params=dict(topic_id=TOPIC_ID))
    allowed=client.call('/x/vupre/web/topic/type/check',params=dict(topic_id=TOPIC_ID,type_id=207))
    marks=client.call('/x/vupre/web/archive/pre',params=dict(lang='ch'))['neutral_mark']['mark_list']
    if (topic['name']!=TOPIC or topic['is_valid'] is not True or topic['mission_id']!=MISSION
            or link['mission_id']!=MISSION or link['state']!=1 or allowed['code']!=0
            or not any(i['id']==1 and i['content']=='含AI生成内容' for i in marks)):
        raise ValueError('Topic or declaration changed')
    video,cover=materialize()
    logging.disable(logging.CRITICAL)
    with deadline(300),contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
        result=upload(raw,video,cover)
    return result


if __name__=='__main__':
    try:
        result=main()
    except Exception as exc:
        print('Stopped:',type(exc).__name__)
        raise SystemExit(1) from None
    Path('/tmp/annual-result.json').write_text(json.dumps(result,ensure_ascii=False))
    if not result.get('bvid') and not result.get('existing'):
        raise SystemExit(1)
