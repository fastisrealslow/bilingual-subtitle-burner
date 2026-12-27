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
t=evidence('tracked_3-large-1.json')
original=evidence('tracked-motion_31.json')
assert t['passed'] and t['matched_frames']==t['frames'] and t['first_crop']==t['last_crop']
assert t['framing']['held_frames']==t['frames']-1 and not t['framing']['cut_frames']

from presentation import editorial_detail_ok
from cover_face_quality import measure
cv2.setNumThreads(2)
det=pc.native_landscape_detector()
rec=cv2.FaceRecognizerSF.create(str(pc._local_face_models()[1]),'')
r=cv2.imread(str(pc._download_speaker_reference('林园',root)))
f=max(det(r),key=lambda f:float(f[2]*f[3]))
ref=rec.feature(rec.alignCrop(r,f)).copy()
x,y,w,h=t['first_crop']
cap=cv2.VideoCapture(str(src))
cap.set(cv2.CAP_PROP_POS_FRAMES,t['source_first_frame'])
tot=0
rows=[]
for i in range(t['frames']):
 ok,a=cap.read()
 assert ok
 im=a[y:y+h,x:x+w]
 ff=det(im)
 if ff is None:continue
 for face in ff:
  feat=rec.feature(rec.alignCrop(im,face))
  score=float(rec.match(ref,feat,cv2.FaceRecognizerSF_FR_COSINE))
  if score<pc.LOCAL_FACE_COSINE_THRESHOLD:continue
  tot+=1
  u,v,b,c=map(int,face[:4])
  if min(b,c)<96 or min(u,v)<0 or u+b>w or v+c>h:continue
  crop=im[v:v+c,u:u+b]
  m=measure(crop)
  if min(b,c)>=144:
   sm=cv2.resize(crop,(96,round(c*96/b)),interpolation=cv2.INTER_AREA)
   m['detail_at_96']=float(cv2.Laplacian(cv2.cvtColor(sm,cv2.COLOR_BGR2GRAY),cv2.CV_64F).var())
  title=editorial_detail_ok(dict(sharpness=round(m['native_value'],2),inset_detail=m,cosine_score=round(score,4),face_box=[u,v,b,c]))
  rows.append((i,round(m['value'],2),round(m['native_value'],2),title,round(score,4),b,c))
print('COVER frames',t['frames'],'matched',tot,'native',len(rows),'scene',sum(r[1]>=60 for r in rows),'title',sum(r[3] for r in rows))
if rows:
 print('COVER scene maximum',max(rows,key=lambda r:r[1]),'native maximum',max(rows,key=lambda r:r[2]))
 print('COVER strongest eligible',sorted([r for r in rows if r[1]>=60 or r[3]],key=lambda r:r[4],reverse=True)[:6])
