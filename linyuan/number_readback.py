"""Compare timed number phrases using two independent offline decoders."""
from pathlib import Path
import hashlib
import re
import subprocess
import tempfile

MODELS = {
    'sv': ('sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17',
           '7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e'),
    'para': ('sherpa-onnx-paraformer-zh-2023-09-14',
             '9c49fd9c6fb63de8e18c1054cf3d100f804741b7e608e187923cd8ff09fa9f03')}
PHRASE = re.compile(r'[零一二三四五六七八九十百千万两几多]+(?:亿(?:左右)?|年|股都没有)')


def prepare(root):
    """Weight preparation only. Verify archives before copying the two model files."""
    import tarfile
    import shutil
    for key,(model,sha) in MODELS.items():
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder)/'archive'
            subprocess.run(['curl','-fsSL','--retry','2','--max-time','240',
                'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/'+model+'.tar.bz2',
                '-o',str(archive)],check=True,timeout=740)
            if hashlib.sha256(archive.read_bytes()).hexdigest()!=sha:
                raise ValueError('Unexpected ASR archive')
            dest = root/key
            dest.mkdir(exist_ok=True,parents=True)
            with tarfile.open(archive,'r|bz2') as tar:
                for member in tar:
                    name = Path(member.name).name
                    if member.isfile() and name in ('tokens.txt','model.int8.onnx'):
                        with tar.extractfile(member) as src, (dest/name).open('wb') as out:
                            shutil.copyfileobj(src,out)
            if not all((dest/f).is_file() for f in ('tokens.txt','model.int8.onnx')):
                raise ValueError('Missing supplementary ASR weights')


def compare(src, cues, root):
    """Use separate, time-bound observations even when an amount occurs twice."""
    from recheck_quotes import observe
    results = []
    with tempfile.TemporaryDirectory() as folder:
        wav = Path(folder)/'input.wav'
        subprocess.run(['ffmpeg','-v','error','-i',str(src),'-vn','-ar','16000',
                        '-ac','1','-c:a','pcm_s16le',str(wav)],check=True,timeout=160)
        for index,cue in enumerate(cues):
            context=''.join(c['text'] for c in cues[max(0,index-1):index+2])
            context=re.sub(r'[^一-鿿0-9a-zA-Z]', '',context)
            if index+1<len(cues):
                from replay_evidence import speech_restart
                nxt=cues[index+1]
                restart=speech_restart(cue,nxt)
                if restart and nxt['start']>=8 and nxt['start']-cue['start']<5:
                    word,gaps=restart
                    row=observe(wav,root/'sv',root/'para',int(nxt['start'])-6,
                                int(nxt['end'])+6,word,context=context)
                    results.append(dict(row,cue_start=cue['start'],restart_ms=gaps))
            # Also check short industry labels, without expanding them to named companies.
            terms=re.finditer(PHRASE.pattern+r'|[一-鿿]{1,3}(?:药企|车企|房企)(?=[，。；、]|$)',cue['text'])
            for m in terms:
                if len(m[0])<3:
                    continue
                a,b = int(cue['start'])-6,int(cue['end'])+6
                if a<2:
                    continue
                row = observe(wav,root/'sv',root/'para',a,b,m[0],context=context)
                row['cue_start'] = cue['start']
                chars=cue.get('caption_chars') or []
                if len(chars)==len(cue['text']) and ''.join(c[0] for c in chars)==cue['text']:
                    row['pauses_ms']=[(k-m.start(),round(1000*(chars[k][1]-chars[k-1][2])))
                                      for k in range(m.start()+1,m.end())
                                      if chars[k][1]-chars[k-1][2]>=.30]
                results.append(row)
    return results
