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
x,y,w,h=t['first_crop'];sw,sh=region['width'],region['height']
cv2.setNumThreads(2)
cap=cv2.VideoCapture(str(src));fps=cap.get(cv2.CAP_PROP_FPS)
cap.set(cv2.CAP_PROP_POS_FRAMES,t['source_first_frame'])
f=root/'track.mp4'
proc=subprocess.Popen(['ffmpeg','-y','-loglevel','error','-f','rawvideo','-pix_fmt','bgr24','-s',f'{sw}x{sh}','-r',str(fps),'-i','-','-an','-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p',str(f)],stdin=subprocess.PIPE)
for idx in range(t['frames']):
 ok,fr=cap.read()
 assert ok
 result=cv2.resize(fr[y:y+h,x:x+w],(sw,sh),interpolation=cv2.INTER_LANCZOS4)
 proc.stdin.write(result.tobytes())
cap.release()
proc.stdin.close()
assert proc.wait()==0
motion=window_for_meta(dict(layout_proof=portrait_review_layout('contrast',region)))
motion.update(x=0,y=0)
print('MATCH',dig(f)==original['source_sha256'],dig(f),flush=True)
for rect in (original['window'],motion):
 m=verify_window(f,rect)
 print('WINDOW',rect,m['moving_by_third'],m['passed'],flush=True)

from portrait_replay import validate_enlargement
detect=pc.native_landscape_detector()
from story_motion import recheck
print('ROICHECK',recheck(f,motion,detect,m)['moving_by_third'])
r=dict(x=0,y=0,width=sw,height=sh)
for scale in [.88,.86,.84,.82,.80]:
 nw,nh=[round(v*scale/2)*2 for v in (w,h)]
 nx=x+int((w-nw)/4)*2;ny=y+int((h-nh)*.2)*2
 print("CROP",nx,ny,nw,nh)
 v=root/('tight-'+str(nw)+'.mp4')
 cap=cv2.VideoCapture(str(src));cap.set(cv2.CAP_PROP_POS_FRAMES,t['source_first_frame'])
 proc=subprocess.Popen(['ffmpeg','-y','-loglevel','error','-f','rawvideo','-pix_fmt','bgr24','-s',f'{sw}x{sh}','-r',str(fps),'-i','-','-an','-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p',str(v)],stdin=subprocess.PIPE)
 for idx in range(t['frames']):
  ok,fr=cap.read()
  assert ok
  result=cv2.resize(fr[ny:ny+nh,nx:nx+nw],(sw,sh),interpolation=cv2.INTER_LANCZOS4)
  proc.stdin.write(result.tobytes())
 cap.release();proc.stdin.close();assert proc.wait()==0
 mm=verify_window(v,motion)
 print('MOVEMENT',scale,mm['moving_by_third'],mm['passed'],flush=True)
 try:
  validate_enlargement(v,r,(0,0,sw,sh),region,caption_top=region['y']+motion['height'],tracking=t)
  print('GEOMETRY',scale,'valid')
 except Exception as ex:print("GEOMETRY",scale,str(ex)[:120])
