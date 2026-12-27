from fc import index as fc
import json,zipfile,tempfile
from pathlib import Path
from story_turn import recover
import source_readback as sr
with tempfile.TemporaryDirectory() as d:
 p=Path(d)/'archive.zip'
 fc.download_reviewed_zip(17962084026,p,attempts=2,timeout_sec=20,max_bytes=12000000)
 with zipfile.ZipFile(p) as z:
  get=lambda n:json.loads(z.read('_tmp/'+n+'.json'))
  rows=get('cues_raw')
  p=get('story_selection')['selected'][1]
  x=get('asr_recheck_2')
  cues=rows[p['start']:p['end']+1]
  part,proof=recover(cues,dict(p,start=0,end=len(cues)-1),x['issues'])
  assert part==rows[238:298]
  print('FOLLOWUP',part[0]['start'],part[-1]['end'])
  x=get('asr_recheck_17')
  c=rows[15:25]
  assert sr.text_digest(''.join(r['text'] for r in c))==x['transcript_sha256']
  repeated=sr.confirmed_restarts(c,x['first'],x['independent'],x['observations']['obs'])
  assert repeated and repeated[0]['reads']==4
  print('FOUR_READS',repeated[0]['basis'])