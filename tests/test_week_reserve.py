"""Boundary checks for the rolling publication horizon, with no live I/O."""
from datetime import datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
from week_reserve import BEIJING, plan


NOW = datetime(2026, 12, 29, 18, tzinfo=BEIJING).timestamp()


def rows(kinds):
    return [dict(sha256=f'{i:064x}', full=k == 'F', landscape=k in 'WLA',
                 treatment=k in 'WTA', dialogue=k in 'AD')
            for i, k in enumerate(kinds)]


def stock(kinds, **kwargs):
    return plan(rows(kinds), NOW, lambda _: False, **kwargs)


class WeekReserveTests(unittest.TestCase):
    def test_partial_day_includes_makeups_skips_receipts_and_crosses_year(self):
        published = datetime(2026, 12, 29, 14, tzinfo=BEIJING).timestamp()
        result = plan([], NOW, lambda stamp: stamp == published, today_remaining=3)
        labels = [s['slot'] for s in result['slots']]
        self.assertEqual(labels[:3], ['2026-12-29 10', '2026-12-29 16', '2026-12-29 21'])
        self.assertEqual(labels[-1], '2027-01-05 10')
        self.assertEqual(len(set(labels)), 28)
        self.assertEqual(result['treatment_deficits'], dict(portrait=7, landscape=6))
        self.assertEqual(result['ordinary_deficits'], dict(portrait=15, landscape=0))
        self.assertEqual(result['shortfall'], 28)
        self.assertEqual(result['priority_target'], 13)
        self.assertEqual(result['priority_shortfall'], 13)

    def test_daily_cap_with_legacy_counter_starts_tomorrow(self):
        result = stock('', today_remaining=0)
        self.assertEqual(result['slots'][0]['slot'], '2026-12-30 10')
        self.assertEqual(result['slots'][-1]['slot'], '2027-01-05 21')

    def test_exact_full_week_and_multiple_native_layouts(self):
        for kinds in ('W'*7 + 'T'*7 + 'P'*14, 'L'*13 + 'W'*14 + 'F',
                      'P'*14 + 'D'*7 + 'W'*7, 'W'*7 + 'T'*21):
            with self.subTest(kinds=kinds):
                result = stock(kinds)
                self.assertTrue(result['full'])
                self.assertEqual(result['covered'], 28)
                self.assertEqual(result['shortfall'], 0)
                self.assertTrue(all(s['covered'] for s in result['slots']))

    def test_total_without_field_coverage_cannot_stop_production(self):
        result = stock('L'*40 + 'P'*40)
        self.assertFalse(result['full'])
        self.assertEqual(result['treatment_deficits'], dict(portrait=7, landscape=7))
        self.assertEqual(result['covered'], 14)
        self.assertEqual(result['priority_covered'], 0)
        self.assertEqual(stock('T'*40)['treatment_deficits'], dict(portrait=0, landscape=7))

    def test_dual_qualified_story_and_dialogue_cannot_fill_two_slots(self):
        result = stock('P'*21 + 'A'*7)
        self.assertEqual(result['treatment_deficits'], dict(landscape=0, portrait=7))
        self.assertEqual(result['covered'], 21)
        result = stock('P'*13 + 'D'*7 + 'W'*7)
        self.assertEqual(result['shortfall'], 1)
        self.assertEqual(result['ordinary_deficits']['portrait'], 1)
        self.assertFalse(any(result['treatment_deficits'].values()))

    def test_sunday_only_full_or_portrait_fallback(self):
        result = stock('W'*14 + 'L'*14)
        self.assertEqual([s['slot'] for s in result['slots'] if not s['covered']], ['2027-01-03 16'])
        self.assertEqual(result['ordinary_deficits']['portrait'], 1)
        self.assertEqual(result['weekly_shortfall'], 1)
        self.assertEqual(stock('F'*40)['covered'], 1)
        self.assertTrue(stock('W'*14 + 'L'*13 + 'P')['full'])

    def test_expiration_at_slot_and_augmenting_path(self):
        pool = rows('W'*7 + 'D'*7 + 'P'*14)
        # The last wide can only serve today's due 14:00. Matching must
        # move a longer-lived file out of that slot to achieve capacity.
        pool[6]['expires_at'] = '2026-12-30T06:00:00Z'
        self.assertTrue(plan(pool, NOW, lambda _: False)['full'])
        pool[5]['expires_at'] = '2026-12-30T14:00:00+08:00'
        for order in (pool, list(reversed(pool))):
            result = plan(order, NOW, lambda _: False)
            self.assertEqual(result['treatment_deficits']['landscape'], 1)
            self.assertEqual(result['shortfall'], 1)

    def test_expired_now_cannot_fill_earlier_makeup_slot(self):
        for expiry in ('2026-12-29T10:00:00Z', 'bad', '2026-12-30T10:00:00'):
            self.assertEqual(plan([dict(rows('W')[0], expires_at=expiry)], NOW,
                                  lambda _: False)['covered'], 0)

    def test_duplicate_file_and_invalid_classification_do_not_add_capacity(self):
        item = rows('A')[0]
        pool = [item, item.copy(), dict(item, sha256=''), dict(item, sha256='a'*64, treatment='yes')]
        self.assertEqual(plan(pool, NOW, lambda _: False)['covered'], 1)
