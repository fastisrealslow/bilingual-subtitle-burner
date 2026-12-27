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
wav=root/'clock.wav'
subprocess.run(['ffmpeg','-y','-v','error','-i',str(src),'-vn','-ar','16000',*asr_args(policy(sha)),'-c:a','pcm_s16le',str(wav)],check=True)
with wave.open(str(wav)) as w:pcm=w.readframes(w.getnframes())
assert hashlib.sha256(pcm).hexdigest()==raw['source_pcm_sha256']
print('MATCH_PCM',raw['source_pcm_sha256'])
cues=data('cues_raw');p=data('source_question_answers')[0];cues=cues[p['start']:p['end']+1]
assert data('editorial_review')['transcript_sha256']==os.environ['TEXT_HASH']
prepare(root)
obs=[]
for i in range(0,len(cues),3):
 rows=cues[i:i+3]
 for pad in (1,3):
  lo=max(0,round((rows[0]['start']-pad)*16000));hi=min(len(pcm)//2,round((rows[-1]['end']+pad)*16000))
  obs.append(dict(i=i,lo=lo,hi=hi,pad=pad,hash=hashlib.sha256(pcm[2*lo:2*hi]).hexdigest()))
for name in ('sv','para'):
 dr=root/name
 opts=dict(tokens=str(dr/'tokens.txt'),num_threads=4,provider='cpu')
 model=OfflineRecognizer.from_sense_voice(model=str(dr/'model.int8.onnx'),use_itn=False,language='zh',**opts) if name=='sv' else OfflineRecognizer.from_paraformer(paraformer=str(dr/'model.int8.onnx'),**opts)
 for row in obs:
  s=model.create_stream();s.accept_waveform(16000,np.frombuffer(pcm[row['lo']*2:row['hi']*2],dtype='<i2').astype(np.float32)/32768)
  model.decode_stream(s)
  row[name]=s.result.text
 del model
 print(name,len(obs))
Path('windows.json').write_text(json.dumps(dict(sha=sha,pcm=raw['source_pcm_sha256'],obs=obs),ensure_ascii=False))
