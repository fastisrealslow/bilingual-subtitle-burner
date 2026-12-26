"""Audit the original Beijing slot even if publication is delayed."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import daily_publication_audit as audit
import publishing_experiment as E
from test_linyuan_publishing_experiment import treatment
from test_linyuan_treatment_public_day import creator

DAY = '2026-12-27'
NOW = datetime(2026, 12, 27, 22, tzinfo=E.CST)


def dialogue(dual=False):
    meta = treatment()[0] if dual else dict(
        render_mode='direct', content_type='short_argument', duration_sec=40,
        source_sha256='a'*64, fingerprints=dict(sha256='b'*64))
    return dict(meta, column=E.DIALOGUE, field_dialogue=dict(
        version=1, answer_sec=8, source_sha256=meta['source_sha256']))


def published(evening):
    parts = []
    for index, (hour, meta) in enumerate(zip(E.HOURS, ({}, treatment()[0], {}, evening))):
        stamp = NOW.replace(hour=hour).timestamp()
        parts.append(dict(status='published', ts=stamp, bvid=f'BV{hour}',
                          fingerprints=dict(sha256=str(index)*64),
                          publishing_experiment=E.receipt(meta, stamp)))
    return dict(published=dict(batch=dict(parts=parts)))


def test_assignment_uses_original_beijing_slot_and_keeps_historical_policy():
    for slot in ('2026-10-18 21', '2026-12-26 21', DAY+' 14', DAY+' 16', DAY+' 10'):
        row = E.receipt(dialogue(), NOW.timestamp(), slot)
        assert 'planned_column' not in row and 'actual_column' not in row
        assert row['compliant'] == (row['planned'] == E.BASELINE)
    plan = E.production_assignment(NOW.timestamp(), DAY+' 21')
    assert plan['planned'] == E.TREATMENT and plan['planned_column'] == E.DIALOGUE
    assert plan['delivery_policy_id'] == E.DELIVERY_POLICY_ID
    assert plan['delivery_policy_version'] == E.DELIVERY_POLICY_VERSION
    assert not E.delivery_receipt_matches(dict(plan, planned_column=E.TREATMENT))


@pytest.mark.parametrize('dual', [False, True])
def test_evening_dialogue_counts_once_without_changing_profile(dual):
    state = published(dialogue(dual))
    original = deepcopy(state)
    row = state['published']['batch']['parts'][-1]['publishing_experiment']
    assert row['actual'] == (E.TREATMENT if dual else E.BASELINE)
    assert row['actual_column'] == E.DIALOGUE and row['compliant'] and not row['reason']
    total = E.daily_requirement(state, NOW.timestamp())
    assert total['today_passed'] and total['actual_treatment'] == 2
    assert total['actual_dialogue'] == total['actual_story'] == 1
    assert not total['story_fallbacks']
    health = E.operational_status(state, dict(landscape=2, portrait=2), NOW.timestamp())
    assert health['actual_treatment_published'] == 2 and not health['consecutive_fallbacks']
    assert health['daily'][0]['story'] == health['daily'][0]['dialogue'] == 1
    report = audit.experiment_receipts(state, NOW)
    assert report['passed'] and report['treatment_published'] == 2
    assert report['dialogue_published'] == report['story_published'] == 1
    assert not report['story_fallback_slots']
    assert audit.prior_treatment_bvids(state, DAY) == ['BV14', 'BV21']
    public = audit.public_treatment_day(state, creator(state['published']['batch']['parts']),
                                        DAY, NOW.replace(day=28))
    assert public['passed'] and public['confirmed_same_day_treatment'] == 2
    assert public['confirmed_story'] == public['confirmed_dialogue'] == 1
    assert state == original


def test_evening_story_fallback_is_explicit_and_counts_once():
    state = published(treatment()[0])
    row = state['published']['batch']['parts'][-1]['publishing_experiment']
    assert row['actual_column'] == row['actual'] == E.TREATMENT
    assert row['compliant'] and row['reason'] == E.STORY_FALLBACK
    total = E.daily_requirement(state, NOW.timestamp())
    assert total['actual_story'] == total['actual_treatment'] == 2
    assert total['actual_dialogue'] == 0 and total['story_fallbacks'] == 1
    report = audit.experiment_receipts(state, NOW)
    assert report['passed'] and report['story_fallback_slots'] == [DAY+' 21']


@pytest.mark.parametrize('change', [dict(preview=True), dict(field_dialogue={}),
                                    dict(render_mode='audio_card'), dict(publishable=False)])
def test_invalid_dialogue_cannot_fill_the_evening(change):
    state = published(dict(dialogue(), **change))
    assert not audit.experiment_receipts(state, NOW)['passed']
    assert E.daily_requirement(state, NOW.timestamp())['actual_treatment'] == 1


def test_dialogue_does_not_bypass_file_dedup_or_wrong_slot():
    state = published(dialogue())
    parts = state['published']['batch']['parts']
    parts[3]['fingerprints'] = parts[1]['fingerprints']
    assert E.daily_requirement(state, NOW.timestamp())['actual_treatment'] == 1
    assert not audit.experiment_receipts(state, NOW)['passed']
    row = dict(parts[1]['publishing_experiment'], actual_column=E.DIALOGUE)
    assert E.delivered_field_column(row) is None


def test_stock_audit_reserves_a_wide_story_and_never_double_counts_dual_eligibility():
    stock = dict(inventory_fresh=True, experiment_ready=dict(landscape=1, portrait=0),
                 dialogue_ready=1, dialogue_only_ready=0)
    morning = NOW.replace(hour=9)
    assert not audit.experiment_stock_check(stock, morning)['passed']
    stock['dialogue_only_ready'] = 1
    assert audit.experiment_stock_check(stock, morning)['passed']
    assert not audit.experiment_stock_check(stock, morning.replace(day=26))['passed']
    stock['experiment_ready']['landscape'] = 0
    assert not audit.experiment_stock_check(stock, morning)['passed']
    assert audit.experiment_stock_check(stock, NOW.replace(hour=20))['passed']
