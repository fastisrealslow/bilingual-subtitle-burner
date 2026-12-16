import hashlib,json,subprocess
from pathlib import Path
def samples(video):
    return subprocess.check_output(['ffmpeg','-loglevel','error','-i',video,'-vf','fps=1,scale=24:40','-pix_fmt','gray','-f','rawvideo','-'])
if __name__=='__main__':
    expected=json.load(open('verified/measure.json'))
    assert hashlib.sha256(Path('verified/fixed.jpg').read_bytes()).hexdigest()==expected['cover']
    assert hashlib.sha256(Path('verified/top.png').read_bytes()).hexdigest()==expected['top']
    actual=samples('/tmp/fixed.mp4')
    ref=bytes.fromhex(expected['frames'])
    assert len(actual)==len(ref)==53*960
    errors=[sum(abs(x-y)for x,y in zip(actual[i:i+960],ref[i:i+960]))/960 for i in range(0,len(ref),960)]
    print('Verified frame count',len(errors),'worst difference',max(errors))
    assert max(errors)<5
    meta=json.load(open('/tmp/source/meta.json'))
    if isinstance(meta,list):meta=meta[0]
    assert meta['final']=='final_4.mp4' and meta['fingerprints']['sha256']==expected['original']
    report=subprocess.run(['ffmpeg','-nostdin','-xerror','-i','/tmp/fixed.mp4','-map','0:a','-map','0:v','-f','null','-'],check=True,capture_output=True,text=True).stderr
    assert 'Audio: aac' in report and 'Video: h264' in report and '720x1280' in report
    assert 'Duration: 00:00:53.2' in report
