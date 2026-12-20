from pathlib import Path
import base64,zlib,subprocess,sys,hashlib,json
def frames(file):
 return subprocess.check_output(['ffmpeg','-nostdin','-v','error','-xerror','-i',file,'-vf','fps=1,scale=36:64','-pix_fmt','gray','-f','rawvideo','-'])
def sha(file):return hashlib.sha256(Path(file).read_bytes()).hexdigest()
if __name__=='__main__':
 ref=Path(__file__).with_name('check.json')
 if sys.argv[1]=='baseline':
  assert sha('new.mp4')=='1f40073b338f09d7bcb5f10a36daf2b47cf8aaf8556208d3c4c8132053265a89'
  ref.write_text(json.dumps(dict(samples=base64.b64encode(zlib.compress(frames('new.mp4'),9)).decode())))
 else:
  old=zlib.decompress(base64.b64decode(json.loads(ref.read_text())['samples']))
  new=frames(sys.argv[1])
  assert len(old)==len(new)==140*36*64
  import numpy as np
  diff=abs(np.frombuffer(old,np.uint8).astype(float)-np.frombuffer(new,np.uint8)).reshape(140,64,36)
  print('sample comparison',len(diff),diff.mean(),diff.mean((1,2)).max(),diff[:,44:51,:].mean((1,2)).max())
  assert diff.mean()<2 and diff.mean((1,2)).max()<6 and diff[:,44:51,:].mean((1,2)).max()<12
  out=subprocess.run(['ffmpeg','-nostdin','-xerror','-i',sys.argv[1],'-map','0:a','-map','0:v','-f','null','-'],check=True,capture_output=True,text=True).stderr
  assert 'Audio: aac' in out and 'Video: h264' in out and '720x1280' in out and 'Duration: 00:02:20.3' in out
