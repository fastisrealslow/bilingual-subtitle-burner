"""Read-only capacity for the next 56 Beijing publication slots.

The caller supplies inspected, deduplicated, unconsumed live files, with
actual story and dialogue eligibility computed by the publisher. Matching
does not reserve a file or grant publication permission.
"""
from datetime import datetime, timedelta, timezone
from math import inf
import re

from inventory_targets import FIELD_DAYS as DAYS


BEIJING = timezone(timedelta(hours=8))
HOURS = (10, 14, 16, 21)
TARGET = DAYS * len(HOURS)


def _slots(now, published, today_remaining):
    today = datetime.fromtimestamp(now, BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
    slots = []
    # Due but unfilled slots can still be made up until local midnight.
    # A partial first day extends the horizon into the following week.
    for offset in range(TARGET + 1):
        day = today + timedelta(days=offset)
        for hour in HOURS:
            if not offset and today_remaining <= 0:
                break
            local = day.replace(hour=hour)
            stamp = local.timestamp()
            if published(stamp):
                continue
            if not offset:
                today_remaining -= 1
            kind = {14: 'afternoon', 21: 'evening'}.get(hour, 'ordinary')
            if hour == 16 and day.weekday() == 6:
                kind = 'weekly'
            slots.append((local.strftime('%Y-%m-%d %H'), stamp, kind))
            if len(slots) == TARGET:
                return slots
    raise ValueError('Unable to establish an open publication horizon')


def _expiry(value):
    if value is None:
        return inf  # Non-expiring releases and already screened legacy records.
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is not None:
            return parsed.timestamp()
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        pass
    return -inf


def _kinds(row):
    if row['full']:
        yield 'weekly'
        return
    wide = row['landscape']
    story = row['treatment']
    if wide and story:
        yield 'afternoon'
    if story or row['dialogue']:
        yield 'evening'
    if not wide or not story:
        yield 'ordinary'
    if not wide:
        yield 'weekly'


def plan(rows, now, published, *, today_remaining=4):
    """Match each verified file once. published takes a Unix timestamp.

    Each row contains sha256, landscape, treatment, dialogue, full and
    optional ISO expires_at. Ordinary portrait demand is the scheduler's
    flexible auto-layout intent. Evening demand accepts either story layout.
    """
    slots = _slots(now, published, today_remaining)
    by_kind = {key: [] for key in ('afternoon', 'evening', 'weekly', 'ordinary')}
    for row in rows:
        sha = row.get('sha256')
        if (not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha)
                or any(type(row.get(k)) is not bool for k in ('landscape', 'treatment', 'dialogue', 'full'))):
            continue
        expiry = _expiry(row.get('expires_at'))
        if expiry <= now:
            continue
        for kind in _kinds(row):
            by_kind[kind].append((expiry, sha))

    # Reassign only when the displaced slot can still be filled. This keeps
    # scarce afternoon/evening capacity while finding a maximum matching,
    # even with expiring files or dialogues usable in more than one column.
    owner = {}

    def assign(index, seen):
        _, stamp, kind = slots[index]
        for expiry, sha in by_kind[kind]:
            if expiry <= stamp or sha in seen:
                continue
            seen.add(sha)
            if sha not in owner or assign(owner[sha], seen):
                owner[sha] = index
                return True
        return False

    # Prefer the nearest field slot over a later one when both depend
    # on the same wide shot. Then fill Sunday and ordinary positions.
    for group in (('afternoon', 'evening'), ('weekly',), ('ordinary',)):
        for index, (_, _, category) in enumerate(slots):
            if category in group:
                assign(index, set())
    matched = set(owner.values())
    missing = {kind: 0 for kind in by_kind}
    schedule = []
    for index, (label, _, kind) in enumerate(slots):
        if index not in matched:
            missing[kind] += 1
        schedule.append(dict(slot=label, kind=kind, covered=index in matched))

    priority_target = sum(kind in ('afternoon', 'evening') for _, _, kind in slots)
    priority_shortfall = missing['afternoon'] + missing['evening']
    return dict(planning_days=DAYS, target=TARGET, covered=len(matched), shortfall=TARGET-len(matched),
                priority_target=priority_target, priority_shortfall=priority_shortfall,
                priority_covered=priority_target-priority_shortfall, weekly_shortfall=missing['weekly'],
                full=len(matched) == TARGET, slots=schedule,
                ordinary_deficits=dict(portrait=missing['ordinary']+missing['weekly'], landscape=0),
                treatment_deficits=dict(portrait=missing['evening'], landscape=missing['afternoon']))
