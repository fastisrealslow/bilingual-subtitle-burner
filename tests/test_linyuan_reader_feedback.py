from pathlib import Path
from datetime import datetime, timezone
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
import reader_feedback as fb
import source_priority as sp

NOW = 1797076500
STAMP = datetime.fromtimestamp(NOW,timezone.utc).isoformat()


def sample():
    parts,views,metrics=[],[],[]
    for i in range(16):
        bvid='BV%010d'%i
        title='林园：'+('医药' if i<8 else '普通话题')+str(i)
        part=dict(title=title,bvid=bvid,ts=NOW-4*86400,status='published',
                  duration_sec=80,source_sha256=str(i),cover_style='scene' if i<8 else 'dark')
        parts.append(part)
        views.append(dict(bvid=bvid,title=title,pubdate=part['ts'],observed_at=NOW-86400,
                          age_hours=72,window=72,play=1500 if i<8 else 500))
        metrics.append(dict(bvid=bvid,title=title,plays=1000,new_follows=1,
                            thumbnail_ctr_bps=2000 if i<8 else 1000,
                            completion_bps=6000,early_exit_bps=2000))
    return (dict(published={'x':dict(parts=parts)}),
            dict(up_name='园来滚雪球', generated_at=STAMP, packaging_observations=dict(samples=views)),
            dict(source='bilibili_creator_archive_diagnose', observed_at=STAMP, videos=metrics))


def test_matched_receipts_flow_into_order_without_overriding_tiers():
    state,stats,metrics=sample()
    report=fb.build(state,stats,metrics,NOW)
    assert report['weights']['cover/scene']==2 and report['weights']['topic/health']==1
    base=sp.TopicPublicationPriority({},NOW)
    new=sp.TopicPublicationPriority({},NOW,report)
    part=dict(title='医药',cover_style='scene')
    assert 3<new.rank(part)<base.rank(part)
    assert new.source_bonus('医药')>base.source_bonus('医药')
    assert new.rank(dict(title='港股'))<new.rank(part)
    assert sp.TopicPublicationPriority({},NOW+86400,report).rank(part)==base.rank(part)
    assert new.rank(dict(part,editorial_profile='field-story-v1'))==4


def test_high_exits_counteract_clicks_and_one_hit_does_not_drive_follows():
    state,stats,m=sample()
    m['videos'][0]['new_follows']=100
    assert fb.build(state,stats,m,NOW)['weights']['topic/health']==1
    for r in m['videos'][:8]:r['early_exit_bps']=3000
    assert fb.build(state,stats,m,NOW)['weights']['topic/health']<0


def test_wrong_titles_zero_metrics_duplicates_and_stale_windows_are_not_evidence():
    s,a,m=sample()
    for r in m['videos']:r['early_exit_bps']=0
    rows=a['packaging_observations']['samples']
    rows[0]['window']=24
    rows[1]['pubdate']-=86400
    rows[2]['title']='另一个标题'
    rows[3]['observed_at']=NOW+1
    rows.extend([rows[5]]*40)
    report=fb.build(s,a,m,NOW)
    assert (report['samples_72h'],report['creator_samples'],report['weights'])==(12,0,{})
    assert fb.build(*sample(),NOW+4*86400)['weights']=={}
    for p in s['published']['x']['parts']:p['source_sha256']='same'
    assert fb.build(s,*sample()[1:],NOW)['weights']=={}


def test_missing_sources_and_invalid_weights_are_neutral(tmp_path):
    assert fb.current({},NOW,tmp_path)['weights']=={}
    (tmp_path/'stats.json').write_text('{')
    assert fb.current({},NOW,tmp_path)['weights']=={}
    report=dict(version=1,generated_at=NOW,weights={'voice/personal':True,'topic/moat':99})
    assert not sp.TopicPublicationPriority({},NOW,report).weights


def test_learned_preference_cannot_promote_unqualified_promises():
    row=dict(title='林园：投资医药一定不会错',duration_sec=82)
    assert sp.reader_order(row,[],adjustment=2)==sp.reader_order(row,[],adjustment=0)


def test_same_age_decisions_are_diagnostic_only():
    state,stats,m=sample()
    parts=state['published']['x']['parts']
    for part in parts:
        part['ts']=NOW-7*86400
    parts[0]['title']='林园：大跌后我只买龙头股'
    parts[1]['title']='林园：白酒股息率达到百分之四'
    before=fb.build(state,stats,m,NOW)
    first=dict(bvid=parts[0]['bvid'],title=parts[0]['title'],plays=2000,new_follows=4,
               pubdate=parts[0]['ts'],observed_at=NOW,average_watch_seconds=60)
    second=dict(first,bvid=parts[1]['bvid'],title=parts[1]['title'],new_follows=0,average_watch_seconds=None)
    m['week_one']=[dict(first,observed_at=NOW-1),dict(first,title='edited'),dict(first,observed_at=NOW+1),
                   first,first,second]
    after=fb.build(state,stats,m,NOW)
    assert after['weights']==before['weights']
    a,b=(after['decision_168_192h'][k] for k in ('context_choice','other'))
    assert a['videos']==b['videos']==1 and a['direct_follows']==4
    assert a['per_1000']==2 and b['per_1000']==0 and b['median_average_watch_seconds'] is None
