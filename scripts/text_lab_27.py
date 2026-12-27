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

a,b=sel[0]['start'],sel[-1]['end']
report=data('source_quality')
h,w=[report['resolution'][k] for k in ('height','width')]
from presentation import verify_render,layout_for
for head,tail in [(0,0),(.12,0),(.12,.12),(.12,.17),(.18,.1),(.25,0),(.10,.2),(.0,.17)]:
 top,below=int(h*head)//2*2,int(h*tail)//2*2
 ch=h-top-below
 try:
  out=root/'native.mp4'
  vf=report['clean_video_filter']+f',crop={w}:{ch}:0:{top}'
  subprocess.run(['ffmpeg','-y','-v','error','-ss',str(a),'-i',str(src),'-t',str(b-a),'-an','-vf',vf+',fps=1','-c:v','libx264','-preset','ultrafast','-crf','18',str(out)],check=True)
  cov=pc.ocr_row_coverage(out,frames=12,strict=True)
  print('GEOMETRY',top,ch,'OCR',[(i,round(x,2))for i,x in enumerate(cov)if x>=.5],'SUBS',pc.has_existing_subtitles(out,strict=True,frames=12),flush=True)
  if pc.has_existing_subtitles(out,strict=True,frames=12):continue
  verify_render(out,layout_for(w,ch,False))
  pc.check_native_headroom(out,w,ch)
  if pc.detect_corner_logos(out,frames=12,strict=True):raise ValueError('corner')
  pc.verify_review_tiled_source_marks(out,0,b-a,root/'proof.json')
  print('PASSED_GEOMETRY',top,ch,flush=True)
 except Exception as exc:print('REJECTION',top,ch,type(exc).__name__,str(exc)[:125],flush=True)
