"""Render a private summary of actual receipts. Never include source URLs or unposted titles."""
import datetime as dt
from pathlib import Path
import html,json,re,os
CN=dt.timezone(dt.timedelta(hours=8))
def board(state,metrics,now):
    rows={};days=[now.date()-dt.timedelta(days=i)for i in range(14)]
    for batch in state['published'].values():
        for part in batch.get('parts',[]):
            bv=part.get('bvid','')
            if part.get('status')!='published' or not re.fullmatch('BV[A-Za-z0-9]{10}',bv):continue
            stamp=dt.datetime.fromtimestamp(part.get('ts') or 0,CN)
            if stamp.date() not in days or stamp>now:continue
            title=html.escape(' '.join(str(part.get('title')or bv).split()))[:150]
            for c in '|[]()!*_~`\\':title=title.replace(c,'&#'+str(ord(c))+';')
            rows[bv]=(stamp,title)
    scored={v['bvid']:v for v in metrics.get('videos',[]) if v.get('bvid') in rows}
    lines=['# 园来滚雪球 · 近两周投稿','',f'北京时间 {now:%Y-%m-%d %H:%M} 更新。以收到稿号的时间为准，含待审核稿件，按 BV 号去重。播放与直接关注来自最近一次创作后台快照，空缺显示为 —。','', '| 日期 | 已投稿 | 发稿时间 |','|---|---:|---|']
    for d in days:
        stamps=sorted(t.strftime('%H:%M') for t,_ in rows.values() if t.date()==d)
        lines.append(f'| {d} | {len(stamps)} | '+('　'.join(stamps) or '—')+' |')
    lines+=['','## 稿件明细','','| 投稿时间 | 视频 | 播放 | 直接关注 |','|---|---|---:|---:|']
    for b,(stamp,title)in sorted(rows.items(),key=lambda it:it[1][0],reverse=True):
        def value(k):
            x=scored.get(b,{}).get(k)
            return str(x) if type(x)is int and x>=0 else '—'
        lines.append(f"| {stamp:%m-%d %H:%M} | [{title}](https://www.bilibili.com/video/{b}) | {value('plays')} | {value('new_follows')} |")
    return '\n'.join(lines)+'\n'
if __name__=='__main__':
    if os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('PRIVATE_REPO')!='true':raise SystemExit('Private output only')
    read=lambda name:json.loads(Path(name).read_bytes())
    result=board(read('linyuan/.automation/fc_state.json'),read('site/creator_metrics.json'),dt.datetime.now(CN))
    Path('site/DAILY.md').write_text(result)
