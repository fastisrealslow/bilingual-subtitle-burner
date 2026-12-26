"""Catch deliveries finalized while the previous stock was being inspected.

This is a wake-up hint only. No record is created here: source_supply reloads
dispatches, resolves exact artifacts and runs all normal admission checks.
"""
from datetime import datetime
import json
import subprocess
import sys
import time

import source_supply as supply


def arrivals(snapshot, started, fetch):
    known={r['artifact_id'] for r in snapshot['artifacts']}
    for page in range(1,4):
        rows=fetch(f'actions/artifacts?per_page=100&page={page}')['artifacts']
        for row in rows:
            if (not row.get('name','').startswith('deliver-') or row['id'] in known
                    or not supply.fc.inventory_record_current(row)):
                continue
            created=datetime.fromisoformat(row['created_at'].replace('Z','+00:00'))
            if created.tzinfo and created.timestamp()>=started:
                return True
        if len(rows)<100:break
    return False


def refresh(started, replay_args, *, run=subprocess.run):
    snapshot=json.loads(supply.INVENTORY.read_bytes())
    # Never hold an slot with a verified delivery for a second review. Also leave
    # headroom for committing, catch-up, and status on the 120-minute runner.
    if snapshot['inventory']['publishable_now']>0:return 'ready_now'
    if time.time()-started>75*60:return 'next_cycle'
    if not arrivals(snapshot,started,supply.api):return 'no_arrivals'
    state=supply.fc.load_state()
    if supply.fc.source_inventory(state,snapshot)['publishable_now']>0:return 'ready_now'
    print('Delivery completed during stock audit. Running one incremental audit.',flush=True)
    paths=[supply.INVENTORY,supply.production_status.STATUS_PATH]
    saved=[p.read_bytes() for p in paths]
    try:
        run([sys.executable,supply.__file__,'--max-new','12',*replay_args],
            check=True,timeout=720)
    except Exception:
        # The caller commits even on failure. Keep the complete first pass.
        for path,data in zip(paths,saved):path.write_bytes(data)
        raise
    return 'rechecked'


if __name__=='__main__':
    try:
        print('inventory follow-up:',refresh(int(sys.argv[1]),sys.argv[2:]))
    except Exception as error:
        print('::warning::Incremental review deferred to next cycle: '+type(error).__name__)

