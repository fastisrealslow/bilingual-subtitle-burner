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
codes=cv2.QRCodeDetector()
corners=[]
for i in range(6):
 idx=int(t['frames']*(i+.5)/6)
 row=min(samples,key=lambda x:abs(x['frame']-idx))
 x,y,w,h=row['crop'];cap.set(cv2.CAP_PROP_POS_FRAMES,idx+t['source_first_frame']);ok,im=cap.read()
 assert ok
 f=cv2.resize(im[y:y+h,x:x+w],(680,752),interpolation=cv2.INTER_LANCZOS4)
 gray=cv2.cvtColor(f,cv2.COLOR_BGR2GRAY)
 decoded,points,_=codes.detectAndDecode(f)
 hits=bool(decoded) or bool(points is not None and qr_is_plausible(points,680,752) and qr_candidate_has_finders(f,points))
 scores=[round(pc.partial_qr_finder_score(g),3) for g in (gray[:94,:94],gray[:94,-94:],gray[-94:,:94],gray[-94:,-94:])]
 print("CORNERS",row['frame'],row['crop'],scores,hits,flush=True)
 corners.append(np.hstack((f[:94,:94],f[:94,-94:],f[-94:,:94],f[-94:,-94:])))
cap.release()
cv2.imwrite('contact.jpg',np.vstack(corners))
