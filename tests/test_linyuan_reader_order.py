"""Regression tests for ordering eligible releases without changing acceptance."""
from copy import deepcopy
from pathlib import Path
import sys
import pytest
root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root/'linyuan'), str(root/'linyuan/fc')]
import index as fc
import source_priority as priority
import source_selection as selection
import title_rewrite as rewrite


def test_tier_and_eligibility_are_distinct():
    plan = priority.TopicPublicationPriority({}, 1800000000)
    def rank(title, **kwargs):
        return plan.rank(dict(title=title, **kwargs))
    assert rank('牙科需求如何') < rank('港股便宜吗') < rank('垄断企业我只看现金流', duration_sec=87)
    assert rank('我不买高杠杆的企业') < rank('坚持投资理念')
    assert rank('我不买高杠杆的企业', editorial_profile='field-story-v1') == 4
    assert plan.receipt(dict(title='杠杆')) is None
    assert 0 < plan.source_bonus('中成药怎么选') < plan.source_bonus('港股')
    assert priority.editorial_topic('PE越高越好吗') == 'valuation'
    assert priority.editorial_topic('OPEN') is None


def test_cover_and_source_rotation_require_real_receipts():
    now = 1800000000
    x = dict(cover_style='scene', source_sha256='a'*64, title='医药企业',
             cover_person_image_verified=True, cover_person_image_source='verified_source_frame')
    y = dict(x, cover_style='editorial', source_sha256='b'*64)
    parts = [dict(x, status='published', bvid='BV'+str(i), ts=now-i) for i in (1,2)]
    for i in (3,4):
        parts.append(dict(y, status='skipped', bvid='skip'+str(i),ts=now))
    plan = priority.TopicPublicationPriority({'published': {'b': {'parts':parts}}}, now)
    assert plan.rank(y) < plan.rank(dict(y,cover_style='scene')) < plan.rank(x)
    assert plan.rank(y) < plan.rank(dict(y,cover_person_image_verified=False))
    assert priority.reader_order(dict(y,cover_style='scene'),[]) == priority.reader_order(x,[])


def test_bound_slot_keeps_only_the_inspected_part_without_mutation():
    parts = [dict(status='verified',index=i,sha256=str(i)*64) for i in (1,6)]
    records = [dict(slug='batch', parts=parts+[dict(parts[-1],status='rejected')])]
    old = deepcopy(records)
    assert fc.bound_slot_records(records,'6'*64)[0]['parts']==[parts[-1]]
    assert fc.bound_slot_records(records,'7'*64)[0]['parts']==[]
    assert old==records


@pytest.mark.parametrize('copy,text',[
    ('毛利率将从百分之一涨到百分之四','十年前毛利率只有百分之一，现在毛利率是百分之四。'),
    ('现在就是牛市初期','二零二三年开年，您怎么看？'),
    ('人口占比达到三十%','应该占到百分之三十。')])
def test_time_and_unit_feedback_is_applied_to_either_draft_field(copy,text):
    for field in ('title','cover_title'):
        assert rewrite.draft_time_issue({field:copy},text)


def test_authentic_forecast_and_historical_context_remain_available():
    assert not rewrite.draft_time_issue({'title':'股息率将升至百分之四'},'我预计股息率将升至百分之四。')
    assert not rewrite.draft_time_issue({'title':'2023年初访谈，现在是牛市吗'},'二零二三年开年，您怎么看？')
    assert not rewrite.draft_time_issue({'title':'人口占比达到30%'},'百分之三十')


def test_copy_ties_only_use_approved_pairs():
    rows=[dict(title='林园：有些东西值得长期持有',cover_title='有些东西值得长期拿着'),
          dict(title='林园：中药企业的利润比过去稳定',cover_title='中药利润稳吗'),
          dict(title='林园：港股太贵了',cover_title='港股太贵了')]
    assert rewrite.select_reviewed_candidate([dict(index=i,appeal=4) for i in (0,1)],rows)['index']==1
    assert rewrite.select_reviewed_candidate([dict(index=0,appeal=4)],rows)['index']==0


def test_opening_hint_preserves_context_and_never_reads_a_sibling():
    cues = [dict(start=0,text='大家好'),dict(start=8,text='港股的折价'),dict(start=11,text='可转债的好处')]
    old = deepcopy(cues)
    assert selection.opening_bonus(cues,dict(start=0,end=1))<0
    assert selection.opening_bonus(cues,dict(start=1,end=1))>0
    assert selection.opening_bonus([dict(start=0,text='开场'),dict(start=1,text='港股')],dict(start=0,end=0))==0
    assert cues==old


def test_requested_wide_release_precedes_portrait_in_both_publishers():
    from datetime import datetime
    stamp = datetime.fromisoformat("2026-12-13T10:00:00+08:00").timestamp()
    digest = '4c6f32c59c5e3fdfe43857ed03a47a90fa2d1930c9b0a1007e8ad95e727b545c'
    wide = dict(editorial_profile='baseline', sha256=digest,
                resolution={'width':1280, 'height':720}, render_mode='live_video_card')
    portrait = dict(wide, sha256='2'*64, resolution={'width':720,'height':1280})
    plan = priority.TopicPublicationPriority({}, stamp)
    assert fc.content_fits_slot(wide, {}, stamp)
    assert not fc.content_fits_slot(wide, {}, stamp+4*3600)
    assert not fc.content_fits_slot(wide, {}, stamp+11*3600)
    cached = dict(wide)
    cached['fingerprints'] = dict(sha256=cached.pop('sha256'))
    for part in (wide, cached):
        assert fc.slot_layout_rank(part, stamp) < fc.slot_layout_rank(portrait, stamp)
        assert plan.rank(part) < plan.rank(portrait)
        for other in (stamp-86400, stamp+86400):
            assert fc.slot_layout_rank(part, other) > fc.slot_layout_rank(portrait, other)
            assert priority.TopicPublicationPriority({}, other).rank(part) >= 0
    for update in (dict(sha256='a'*64),dict(editorial_profile='field-story-v1')):
        assert fc.slot_layout_rank(dict(wide,**update), stamp) > fc.slot_layout_rank(portrait, stamp)
