import time, json
from pathlib import Path
from unittest.mock import patch
import index as fc
import archived_story_dispatch as archive
base=Path('linyuan/.automation')
state=json.loads((base/'fc_state.json').read_text())
stock=json.loads((base/'source_inventory.json').read_text())
with patch.object(time,'time',return_value=stock['updated_at']):
    verified=set()
    inventory=fc.source_inventory(state,stock,ready_parts=verified)
    safety=fc.inventory_targets.field_reserve(inventory)
    ids=set()
    missing=[]
    for artifact in stock['artifacts']:
        for part in artifact['parts']:
            key=(artifact['artifact_id'],part['index'],part.get('sha256'))
            if key in verified and fc.automatic_cover_policy_current(part,time.time()) and part.get('content_type')!='full_interview':
                if not part.get('sha256') or len(part['sha256'])!=64:missing.append(key)
                ids.add(part.get('sha256'))
    print('SNAPSHOT',stock['updated_at'],inventory['daily_mix_usable'],len(ids),'MISSING',len(missing),'WEEK',safety)
    assert not missing and safety is not None and len(ids)==inventory['daily_mix_usable']
    print('IDLE ARCHIVE',archive.capacity(inventory,state,set(),time.time()),'FULL ARCHIVE',archive.capacity(inventory,state,set(range(fc.MAX_ACTIVE_SOURCES)),time.time()))
    assert not archive.capacity(inventory,state,set(range(fc.MAX_ACTIVE_SOURCES)),time.time())
    seeds=json.loads(Path('linyuan/bilibili_seeds.json').read_text())['seeds']
    print('ARCHIVE SOURCE CANDIDATES',len(list(archive.eligible_archive(state,stock,seeds))))