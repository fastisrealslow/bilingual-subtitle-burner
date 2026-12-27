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

from live_tracking import render_tracked
from presentation import PORTRAIT_LARGE_LIVE_REGION as region,portrait_review_layout
from live_motion import verify_window,window_for_meta
from portrait_replay import validate_enlargement
from continuous_rescue import propose
from source_selection import sentence_units
from historical_sections import fresh,discovery_state,fingerprint
a,b=int(t['source_first_frame']),int(t['frames'])
s0=sel[0]['start']
real=read_orig=data('source_quality')
start=t['source_start']
samples=t['framing']['crop_samples']
cap=cv2.VideoCapture(str(src))
fps=cap.get(cv2.CAP_PROP_FPS)
blocked=[];scores=[]
for row in samples:
 x,y,w,h=row['crop']; idx=row['frame']
 cap.set(cv2.CAP_PROP_POS_FRAMES,a+idx);ok,im=cap.read()
 assert ok
 gray=cv2.cvtColor(cv2.resize(im[y:y+h,x:x+w],(680,752),interpolation=cv2.INTER_LANCZOS4),cv2.COLOR_BGR2GRAY)
 scores.append(pc.partial_qr_finder_score(gray))
 if scores[-1]>=.70:blocked.append((a+idx)/fps)
cap.release()
print('HITS',len(blocked),blocked[0],blocked[-1],flush=True)
item=data('asr_recheck_candidates_1')['candidates'][0]
from continuous_rescue import _onset,corner_sentence
t0=(a+samples[_onset(scores)]['frame'])/fps
issues=[corner_sentence(cues,item['start'],item['end'],t0)]
assert issues[0]
candidates=propose(cues,item,issues)[:1]
assert len(candidates)==1
print('PROPOSALS',[(r['start'],r['end']) for r in candidates],flush=True)
if not issues:raise ValueError('missing')
base=Path('linyuan/.automation')
state=json.loads((base/'fc_state.json').read_text())
inv=json.loads((base/'source_inventory.json').read_text())
ledger=discovery_state(state,inv,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
for i,pick in enumerate(candidates):
 s=cues[pick['start']]['start'];end=cues[pick['end']]['end'];dur=end-s
 if not fresh(cues,pick,sha,os.environ['RUN_SOURCE'],ledger,(),fingerprint):print('REJECTED stock');continue
 dest=root/f'plate-{i}.mp4'
 try:
  text=[]
  marks=pc.selected_segment_exclusions(src,s,dur,root/f'marks-{i}',real.get('detected_corner_logos') or (),text)
  track=render_tracked(src,s,dur,dest,pc._download_speaker_reference('林园',root),pc._local_face_models(),pc.LOCAL_FACE_COSINE_THRESHOLD,exclusions=marks,overlay_probe=lambda frame,index:pc.selected_frame_logos(frame,root/f'marks-{i}',index,shot_local=True),guest_only=True,output_size=(680,752))
  print('TRACK',i,track['first_crop'],track['last_crop'],track['matched_frames'],flush=True)
  rect=dict(region,x=0,y=0)
  pc.verify_live_region_after_render(dest,live_region=rect)
  print('MOVEMENT',verify_window(dest,dict(x=0,y=0,width=632,height=470))['moving_by_third'],verify_window(dest,dict(x=0,y=0,width=680,height=632))['moving_by_third'],flush=True)
  validate_enlargement(dest,rect,(0,0,680,752),region,caption_top=region['y']+632,tracking=track)
  pc.verify_review_tiled_source_marks(dest,0,dur,root/f'tiles_{i}.json')
  print('GEOMETRY OK',s,end,flush=True)
 except Exception as exc:raise
assert track['passed'] and track['matched_frames']==track['frames']
print('VERDICT',track['frames'],s,end)
