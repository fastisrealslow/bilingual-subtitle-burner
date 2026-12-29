"""Keep shared GitHub API capacity for production receipts and publication.

This is only a preflight for background supply jobs. No ledger writes or
dispatch retries happen here. A stale inventory never receives a new date.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def budget():
    raw = subprocess.check_output(
        ['gh', 'api', 'rate_limit', '--jq', '.resources.core'], timeout=20)
    return json.loads(raw)


def available(kind, records, *, read=budget, now=time.time, sleep=time.sleep, manual=False):
    # A full audit can look up one run per historical receipt. Allow headroom
    # for concurrent work, and check *before* taking the shared writer lease.
    reserve = records + (550 if kind == 'inventory' else 400)
    for attempt in range(2):
        row = read()
        limit, remaining, reset = (row[k] for k in ('limit', 'remaining', 'reset'))
        if not (all(type(v) is int for v in (limit, remaining, reset))
                and limit > 0 and 0 <= remaining <= limit and reset > 0):
            raise ValueError('Invalid GitHub core budget')
        threshold = min(reserve, max(1, limit * 9 // 10))
        print(f'GitHub API {kind} remaining={remaining}/{limit} required={threshold} reset={reset}',flush=True)
        if remaining >= threshold:
            return True
        wait = reset - int(now()) + 8
        # No polling loop, no write lease while waiting. Scheduled work can
        # defer to the next tick. Explicit cover replay IDs must not get lost.
        if attempt or not 0 < wait <= (3700 if manual and kind == 'inventory' else 540):
            return False
        sleep(wait)


def main(kind):
    if kind not in ('inventory','dispatch'):
        raise ValueError('Unexpected supply job')
    path = Path(__file__).parent/'.automation/source_inventory.json'
    records = len(json.loads(path.read_text()).get('artifacts', []))
    manual = bool(os.environ.get('COVER_REPLAY_RUNS'))
    ok = available(kind,records,manual=manual)
    with open(os.environ['GITHUB_OUTPUT'],'a') as out:
        print('ready='+str(ok).lower(),file=out)
    if not ok:
        message = 'GitHub 接口余量不足，本轮补库延后，保留正式库存和原核验时间。'
        print(message)
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
            print(message,file=out)
        if kind == 'dispatch':
            Path('github-dispatch-receipt.json').write_text(json.dumps(dict(
                backend='github',run_id=os.environ.get('GITHUB_RUN_ID'),
                completed=False,admission_deferred='api_budget',dispatched=0)))
        if manual:
            raise RuntimeError('Explicit cover replay deferred before inventory audit')


if __name__ == '__main__':
    main(sys.argv[1])
