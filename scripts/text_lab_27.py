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
assert pc.LOCAL_LLM_DIGEST==proof['review_model_digest'] and pc.automatic_only()
work=root/'test'
work.mkdir(exist_ok=True)
shutil.copy2(root/'prior/_tmp/asr_raw_chunks.json',work)
def log(**d):
 print('VERDICT',d,flush=True)
 with open('bench.jsonl','a') as f:
  print(json.dumps(d),file=f)
for n,pick in enumerate([orig]):
 local=dict(pick,start=0,end=len(sel)-1)
 try:
  args=(src,sel,[local],'林园','',work,'',data('source_quality'),list(range(len(sel))))
  result=pc._argument_with_readback(*args)
  assert result.get('source_readback') and result['transcript_audit']['passed']
  assert not pc.editorial.review_error(result)
  log(original=True,accepted=True,readback=True)
 except pc.VisualQualityError as exc:
  issues=exc.story_asr_issues
  record=json.loads((work/'asr_recheck.json').read_text())
  assert record['observations']['pcm']==raw['source_pcm_sha256']
  quotes=[x['quote'] for x in issues]
  proposals=cr.propose(cues,pick,quotes) or cr.propose(cues,dict(start=0,end=len(cues)-1),quotes)
  log(original=True,accepted=False,independent=record['independent']['passed'],issues=len(issues),readback=True,proposed=len(proposals))
  for z,item in enumerate(proposals):
   rows=cues[item['start']:item['end']+1]
   local=dict(item,start=0,end=len(rows)-1)
   suffix=f'_{z+2}'
   try:
    checked=pc.review_complete_argument(rows,[local],'林园','',work,suffix)
    second=pc._independent_transcript(rows,list(range(len(rows))),'林园','',work,suffix,data('source_quality'))
    log(alternate=z,structure=True,independent=second['passed'],start=rows[0]['start'],end=rows[-1]['end'])
    if second['passed']:break
   except pc.VisualQualityError as error:
    log(alternate=z,structure=False,reason=str(error)[:120],start=rows[0]['start'],end=rows[-1]['end'])
