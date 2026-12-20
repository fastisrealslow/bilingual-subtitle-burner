"""Portable, source-bound test evidence, no publishing or callbacks."""
import hashlib,json,sys,os,shutil
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from mother_asr_cache import FILES,transfer

def digest(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def seal(src,work,out):
 sha=digest(src)
 if out.exists():raise FileExistsError(out)
 if not transfer(work,out,sha):raise ValueError('invalid source or cues')
 files={p.name:digest(p) for p in out.iterdir() if p.name in FILES and p.is_file()}
 if (out/'qwen_cpu').exists():
  if 'asr_raw_chunks.json' not in files:raise ValueError('missing alignment')
  shutil.rmtree(out/'qwen_cpu')
 (out/'receipt.json').write_text(json.dumps(dict(version=1,source=sha,files=files),sort_keys=True))
def receive(src,out,work,expected):
 if digest(out/'receipt.json')!=expected:raise ValueError('receipt')
 d=json.loads((out/'receipt.json').read_text())
 if d['version']!=1 or digest(src)!=d['source']:raise ValueError('source')
 if set(p.name for p in out.iterdir())!=set(d['files'])|{'receipt.json'}:raise ValueError('unexpected files')
 for name,h in d['files'].items():
  if name not in FILES or (out/name).is_symlink() or digest(out/name)!=h:raise ValueError('file')
 if not transfer(out,work,d['source']):raise ValueError('transfer')
if __name__=='__main__':
 src=Path('_src/video.mp4')
 w=Path('deliver')/os.environ['RUN_SLUG']/'_tmp'
 out=Path('evidence')
 if sys.argv[1]=='worker':
  from produce_cn import transcribe
  transcribe(src,Path('worker-temp'))
  seal(src,Path('worker-temp'),out)
  Path('receipt.sha').write_text(digest(out/'receipt.json'))
 elif sys.argv[1]=='verify':receive(src,out,w,Path('receipt.sha').read_text())
 elif sys.argv[1]=='baseline':seal(src,w,out)
 else:raise ValueError()
