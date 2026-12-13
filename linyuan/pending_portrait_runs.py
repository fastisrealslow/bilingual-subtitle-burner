"""Recover completed portrait and cover deliveries when a concurrent inventory dispatch was superseded."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

WORKFLOW = 'linyuan-stock-body-replay.yml'
COVER_WORKFLOW = 'linyuan-stock-cover-replay.yml'


def pending_runs(inventory, fetch, now, workflow=WORKFLOW):
    previous = {r['slug']:(r.get('created_at') or '',r['artifact_id']) for r in inventory['artifacts']}
    runs = fetch('actions/workflows/'+workflow+'/runs?branch=main&per_page=8')['workflow_runs']
    ids = []
    for run in runs:
        if (run.get('status')!='completed' or run.get('head_branch')!='main'
                or run.get('path')!='.github/workflows/'+workflow):
            continue
        # Allow recovery across interrupted or delayed inventory cycles.
        finished = datetime.fromisoformat(run['updated_at'].replace('Z','+00:00'))
        if not 0 <= (now-finished).total_seconds() <= 48*3600:
            continue
        run_id = int(run['id'])
        for page in range(1,6):
            rows = fetch(f'actions/runs/{run_id}/artifacts?per_page=100&page={page}')['artifacts']
            for item in rows:
                name = item['name']
                if (not name.startswith('deliver-') or item.get('expired')
                        or (item.get('workflow_run') or {}).get('id')!=run_id):
                    continue
                prior = previous.get(name.removeprefix('deliver-'))
                if not prior or (item['id']!=prior[1] and (item['created_at'],item['id'])>prior):
                    ids.append(run_id)
                    break
            if run_id in ids or len(rows)<100:
                break
    return ids


def main():
    from source_supply import api, INVENTORY
    try:
        inventory = json.loads(Path(INVENTORY).read_bytes())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, RuntimeError) as exc:
        print('::warning::Portrait replay lookup unavailable, keeping regular inventory verification: '
              +type(exc).__name__,file=sys.stderr)
        return
    # A cron refresh can displace a queued cover refresh just like a body
    # refresh. Re-discover both independently and keep the existing 8-run cap.
    ids = []
    now = datetime.now(timezone.utc)
    for workflow in (WORKFLOW, COVER_WORKFLOW):
        try:
            ids.extend(pending_runs(inventory, api, now, workflow))
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, RuntimeError) as exc:
            print('::warning::Replay lookup unavailable for '+workflow+': '+type(exc).__name__,file=sys.stderr)
    print(','.join(map(str,sorted(set(ids),reverse=True)[:8])))


if __name__=='__main__':
    main()
