import hashlib,os,sys,json,wave,subprocess,time
from pathlib import Path
from number_readback import prepare
from audio_preprocessing import asr_args,policy
import numpy as np
from sherpa_onnx import OfflineRecognizer
root=Path(os.environ['RUNNER_TEMP'])
def data(n):return json.loads((root/'prior'/'_tmp'/(n+'.json')).read_text())
def dig(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
sha=os.environ['SOURCE_HASH']
assert data('source_quality')['source_sha256']==sha
raw=data('asr_raw_chunks')[0]
src=next((p for p in Path('linyuan/_src').glob('video.*') if p.is_file() and dig(p)==sha),None)
if not src:
 from ci_fetch_generic import fetch
 src=Path(fetch(os.environ['RUN_SOURCE'],root/'_src',root/'fetch.json',budget_sec=360))
assert dig(src)==sha
print('MATCH_SOURCE',sha)

import produce_cn as pc
import continuous_rescue as cr
import contextlib,shutil
cues=data('cues_raw')
orig=data('source_question_answers')[0]
sel=cues[orig['start']:orig['end']+1]
proof=data('editorial_review')
assert pc.editorial.text_digest(''.join(c['text'] for c in sel))==proof['transcript_sha256']==os.environ['TEXT_HASH']

from source_readback import observe,corroborated,repairs
from historical_sections import discovery_state,fresh,fingerprint
from editorial_policy import verified_stock_ranges
from pathlib import Path
import time
base=Path('linyuan/.automation')
state=json.loads((base/'fc_state.json').read_text())
inv=json.loads((base/'source_inventory.json').read_text())
now=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
ledger=discovery_state(state,inv,now)
issues=proof['audio_issues']
d=observe(src,sel,issues,root/'prior'/'_tmp',sha,lambda _:None)
assert d['sha']==sha and d['pcm']==raw['source_pcm_sha256'] and d['transcript_sha256']==os.environ['TEXT_HASH']
assert all(r['sv'] and r['para'] and r['hash'] for r in d['obs'])
revised,changes=repairs(sel,issues,d['obs'])
quotes=proof['issues']
proposals=cr.propose(cues,orig,quotes) or cr.propose(cues,dict(start=0,end=len(cues)-1),quotes)
eligible=[p for p in proposals if fresh(cues,p,sha,os.environ['RUN_SOURCE'],ledger,(),fingerprint)]
report=dict(primary=corroborated(sel,issues,d['obs']),questions=len(issues),readings=2*len(d['obs']),
    changes=len(changes),proposals=len(proposals),fresh=[[p['start'],p['end']] for p in eligible],pcm=d['pcm'])
print('VERDICT',report,flush=True)
Path('windows.json').write_text(json.dumps(report))
