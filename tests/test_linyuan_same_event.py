from pathlib import Path
import sys
import pytest
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from same_event import evidence,locate,select
from story_replay import task,select_ranges,digest


def test_unique_consistent_offset_required():
    pytest.importorskip('scipy.signal')
    a=np.random.default_rng(3).normal(0,150,5000)
    b=np.r_[np.zeros(490),a*.75,np.zeros(440)]
    proof=locate(a,b,20,rate=100)
    assert proof['start']==24.9 and len(proof['hits'])==10
    for bad in (np.r_[b,b],np.roll(b,1800),np.r_[b[:2600],np.zeros(52),b[2600:]],np.zeros_like(b)):
        with pytest.raises(ValueError):locate(a,bad,20,rate=100)


def test_alternate_needs_actual_cues_and_master():
    row=task('ly-story-replay-0e494a6351')
    report=dict(passed=True,source_sha256=row['sha'],duration_sec=2578)
    with pytest.raises(ValueError):select_ranges(row,report,row['url'],[],[])
    with pytest.raises(ValueError):select_ranges(row,dict(report,source_sha256=row['reference_sha']),row['url'],[],[])
    with pytest.raises(ValueError):select_ranges(row,report,'another',[],[])


def test_rebind_quotes_from_new_mother_only():
    parts=['您是从什么时候开始关注贵州茅台这家企业的？','我在十多年前就买过茅台的股票。',
           '当时去过几次公司，了解了它的产品和当时的销售情况。']
    text=''.join(parts)
    rows=[dict(start=i*10,end=(i+1)*10,text=t) for i,t in enumerate(parts)]
    span=dict(start=0,end=30,kind='company_case',text_sha=digest(text),
              quotes=[[text.index(q),text.index(q)+len(q)] for q in parts])
    r=evidence(rows,span,dict(start=4,end=34,hits=[[4,.91]]*10))
    other=[dict(c,start=c['start']+4,end=c['end']+4) for c in rows]
    other[1]['text']=other[1]['text'].replace('十多年','十几年')
    result=select(other,r)
    assert result['story_selection']['event_quote']==other[1]['text']
    assert result['story_selection']['transcript_sha256']!=span['text_sha']
    with pytest.raises(ValueError):select(other[:2],r)
    with pytest.raises(ValueError):select(other,dict(r,hits=[[5,.99]]*10))



def test_recording_shortlist_requires_single_date_duration_and_admission():
    from same_event import recording_candidates
    data = dict(title='2025年6月9日林园对谈', pages=[dict(duration=1800)],
                bvid='BV1abcdefghj', url='https://www.bilibili.com/video/BV1abcdefghj',
                direct_dispatch=True, no_reprint=0)
    def find(*ss):
        return recording_candidates('林园专访 20250609', 1850, ss)
    assert find(data, data) == [data['url']]
    for change in (dict(title='2025-06-09到2025-06-10林园'), dict(title='20250608林园'),
                   dict(title='20250609另一人'), dict(no_reprint=1), dict(no_reprint=None),
                   dict(direct_dispatch=False), dict(pages=[dict(duration=1200)]),
                   dict(pages=data['pages']*2), dict(source_role='reference')):
        assert find(dict(data, **change)) == []
    assert find(data, dict(data, no_reprint=1)) == []


def test_framing_report_is_only_a_source_bound_hint():
    from same_event import recovery_hint
    cues = [dict(start=1, end=28, text='你怎么买的？我买过。去年去过。')]
    claim = dict(subject_quote='你怎么买的？', event_quote='我买过。', detail_quote='去年去过。',
                 kind='personal_story', transcript_sha256=digest(cues[0]['text']))
    pick = dict(start=0, end=0, selection_method='source_question_answer_v2', story_selection=claim)
    src = dict(source_sha256='a'*64, passed=True, duration_sec=2522)
    seed = dict(title='林园20260708', pages=[dict(duration=2530)], no_reprint=0, direct_dispatch=True,
                url='https://www.bilibili.com/video/BV1abcdefghj', bvid='BV1abcdefghj')
    def hint(url):
        return recovery_hint('20260708林园', src, url, cues, pick, [seed])
    row = hint('https://m.weibo.cn/detail/12345678')
    assert row['media_approved'] is False and row['candidates'] == [seed['url']]
    assert row['ranges'][0]['quotes'][0] == [0, 6]
    assert hint(seed['url']) is None
    cues[0]['text'] += '还有呢。'
    assert hint('https://m.weibo.cn/detail/12345678') is None


def test_nearby_runtime_and_month_day_are_search_only():
    from same_event import recording_candidates
    data = dict(title='10月25日林园现场对谈',published_at='2024-10-25T09:30:00Z',
                pages=[dict(duration=3199)],bvid='BV1abcdefghj',
                url='https://www.bilibili.com/video/BV1abcdefghj',
                direct_dispatch=True,no_reprint=0)
    def discover(duration=3350,**change):
        return recording_candidates('林园采访 20241025',duration,[dict(data,**change)])
    assert discover()==[data['url']]
    assert discover(published_at='2024-10-24T20:12:30+00:00')==[data['url']]
    for values in [dict(published_at='2023-10-25T09:30:00Z'),dict(published_at=''),
                   dict(title='10月25日到10月27日林园'),dict(title='10月25日林园回顾2020年'),
                   dict(published_at='2024-10-25'),dict(title='10月26日林园'),
                   dict(pages=[dict(duration=3100)]),dict(no_reprint=1)]:
        assert not discover(**values)


def test_one_interior_interference_requires_both_flanks_and_unchanged_clock():
    pytest.importorskip('scipy.signal')
    a=np.random.default_rng(14).normal(0,180,8700)
    b=a.copy()
    noise=np.random.default_rng(33).normal(0,180,600)
    b[7200:7800]+=noise
    d=locate(a,b,offset=9,rate=100)
    assert d['window_support'][0]['index']==8 and len(d['hits'])==10
    assert all(clock==9 and score>=.8 for clock,score in d['hits'])
    for start in (0,900,8100):
        bad=b.copy()
        bad[start:start+600]+=noise
        with pytest.raises(ValueError):
            locate(a,bad,offset=9,rate=100)
    with pytest.raises(ValueError):
        locate(a,np.r_[b,b],offset=9,rate=100)


def test_tampered_peak_attribution_is_rejected():
    import same_event
    pair=dict(index=4,original=[100,.69],windows=[[100,.95],[100,.94]])
    evidence=dict(start=100,hits=[[100,.94] for i in range(10)],sample=list(range(31)),
                  anchors=[[],[],[]],window_support=[pair])
    for field,value in [('index',9),('index',True),('original',[100,.2]),
                        ('windows',[[100,.95],[100.03,.93]]),('windows',[[100,.99],[100,.99]])]:
        with pytest.raises(ValueError,match='invalid paired'):
            same_event.select([],dict(evidence,window_support=[dict(pair,**{field:value})]))


def test_measured_question_after_pause_does_not_inherit_previous_speaker():
    parts=['您是什么时候开始关注贵州茅台这家企业的？','我在十多年前就买过茅台的股票。',
           '后来我又去公司做过好几次调研。']
    rows=[dict(start=i*10,end=(i+1)*10,text=t) for i,t in enumerate(parts)]
    text=''.join(parts)
    span=dict(start=0,end=30,kind='company_case',text_sha=digest(text),
              quotes=[[text.index(q),text.index(q)+len(q)] for q in parts])
    match=evidence(rows,span,dict(start=20,end=50,hits=[[20,.91]]*10))
    other=[dict(start=7,end=18,text='这就是上一个话题。嗯，')]+[
        dict(c,start=c['start']+20,end=c['end']+20) for c in rows]
    assert select(other,match)['start']==1
    for altered in [dict(end=19.8),dict(text='上一个问题还没说完，'),dict(end=12)]:
        with pytest.raises(ValueError):
            select([dict(other[0],**altered)]+other[1:],match)
    with pytest.raises(ValueError):
        select(other,dict(match,start=20.4,hits=[[20.4,.94]]*10))


def test_only_an_exact_timed_quote_can_survive_a_merged_interjection():
    parts=['您是从什么时候开始关注贵州茅台这家企业的？','我在十多年前就买过茅台的股票。',
           '我那时候去过公司调研好几次。','我还看过他们的生产线。']
    rows=[dict(start=i*10,end=(i+1)*10,text=t) for i,t in enumerate(parts)]
    text=''.join(parts)
    span=dict(start=0,end=40,kind='company_case',text_sha=digest(text),
              quotes=[[text.index(q),text.index(q)+len(q)] for q in parts[:3]])
    match=evidence(rows,span,dict(start=10,end=50,hits=[[10,.95]]*10))
    other=[dict(c,start=c['start']+10,end=c['end']+10) for c in rows]
    other[2]['text']=other[2]['text'].rstrip('。')
    other[3]['text']='哦，'+other[3]['text']
    assert select(other,match)['story_selection']['detail_quote']==other[2]['text']
    for change in [dict(end=39),dict(text='我那时候去过别的公司调研好几次')]:
        altered=other[:2]+[dict(other[2],**change)]+other[3:]
        with pytest.raises(ValueError):
            select(altered,match)
