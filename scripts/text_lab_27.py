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


import cv2
from presentation import PORTRAIT_LARGE_LIVE_REGION as region,portrait_review_layout
from live_motion import verify_window,window_for_meta
def evidence(name):return json.loads((root/'render'/name).read_text())

from presentation import qr_is_plausible,qr_candidate_has_finders
t=evidence('tracked_2-large-1.json')
assert t['passed'] and t['matched_frames']==t['frames']
cap=cv2.VideoCapture(str(src));samples=t['framing']['crop_samples']

det=pc.native_landscape_detector()
contact=[]
for row in samples:
 cap.set(cv2.CAP_PROP_POS_FRAMES,t['source_first_frame']+row['frame'])
 ok,im=cap.read()
 assert ok
 faces=det(im)
 x,y,a,b=row['crop']
 if faces is not None:
  primary=[f[:4] for f in faces if x<=f[0]<x+a and y<=f[1]<y+b and min(f[2:4])>=96]
  if primary:print("LIMIT",row["frame"],*(round(v)for v in primary[0]))
 if row['frame'] in [150,810,1470]:
  contact.append(cv2.resize(im,(444,564),interpolation=cv2.INTER_AREA))
cap.release()
cv2.imwrite("contact.jpg",np.hstack(contact))
