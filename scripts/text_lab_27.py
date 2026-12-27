import os,time,json
from fc import index as fc
for k in ['publish-runner','dispatch-runner','source-inventory','produce-cn']:
    page=fc.gh('GET',f'/actions/workflows/linyuan-{k}.yml/runs?per_page=4&branch=main')
    print('CLOCK',k,[(r['id'],r['created_at'],r['conclusion'] or r['status']) for r in page['workflow_runs'][:3]])
state=fc.load_state()
s=json.loads(fc.gh('GET',f'/contents/{fc.SOURCE_INVENTORY_KEY}?ref=main',raw=True))
d=fc.source_inventory(state,s)
print('LEDGER',state['daily_publish'])
print('SUPPLY',s['updated_at'],d['daily_mix_usable'],d['inventory_fresh'],d['experiment_ready'],fc.inventory_targets.field_reserve(d))
