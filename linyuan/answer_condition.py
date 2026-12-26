"""Recover an audible time condition immediately after an apparent answer.

Only the tail can change. The time horizon and the polarity must already be
present in the aligned transcript. Validate against two decoders on the media.
"""
import hashlib
from math import ceil
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from source_selection import boundary_error

HORIZON=re.compile(r'((?:如果|要是|假如)(?:以|用|从|按)[零一二三四五六七八九十两百0-9]{1,4}(?:年|个月|天)(?:的)?(?:时间|角度|周期|期限)(?:来看|看))，(.*)')


def candidate(cues, a, b):
    if not 0<=a<b<len(cues)-2:return
    row=cues[b+1]; following=cues[b+2]
    m=HORIZON.fullmatch(row['text'])
    if (not m or row['start']-cues[b]['end']<0 or row['start']-cues[b]['end']>3
            or not 0<row['end']-row['start']<9
            or not 2<=following['start']-row['end']<=18
            or not re.match(r'(?:好吧。)?(?:好的，|好，){0,2}(?:谢谢|感谢)',following['text'])):return
    # A trailing syllable can only repeat a word that was actually spoken
    # in the previous sentence. Don't complete amounts, names or instructions.
    head,raw=m.groups()
    match=re.fullmatch(r'[上啊呀呃我]?(不[会能][一-鿿]{1,4})',raw)
    if not match:return
    fragment=match[1]
    prev=re.search(re.escape(fragment)+r'([一-鿿])。$',cues[b]['text'])
    if not prev or re.search(r'[一二三四五六七八九十百千万亿个倍元股买卖加减仓投药非没无不]',prev[1]):return
    tail=fragment+prev[1]
    chars=row.get('caption_chars') or []
    if (''.join(t[0] for t in chars)!=row['text'] or len(chars)!=len(row['text'])
            or not all(row['start']<=t[1]<=t[2]<=row['end'] for t in chars)):return
    return head,tail


def apply(cues,a,b,evidence):
    pair=candidate(cues,a,b)
    if not pair or len(evidence)!=4:return
    head,tail=pair
    # A discourse particle or first-person pronoun may vary. Reject any
    # disagreement on the horizon, direction or repeated predicate.
    answers=[]
    for line in evidence:
        if line.count(head)!=1:return
        post=line.split(head)[1]
        m=re.match(r'(?:的话|啊|呢|的)?(?:我)?('+re.escape(tail)+r'|'+re.escape(tail[:-1])+r')(?=好|$)',post)
        if not m:return
        answers.append(m[1])
    if answers.count(tail)<3:return
    row=cues[b+1];chars=row['caption_chars']
    cut=len(head)+1
    # Preserve the original question, previous answer and timestamp anchors.
    left=chars[cut][1];right=row['end']
    if right-left<.4:return
    display=head+'，'+tail+'。'
    step=(right-left)/len(tail)
    aligned=chars[:cut]+[[ch,left+i*step,min(right,left+(i+1)*step)] for i,ch in enumerate(tail)]
    revised=list(cues)
    revised[b+1]=dict(row,text=display,caption_chars=aligned+[['。',right,right]])
    pick=dict(start=a,end=b+1,selection_method='source_question_answer_v2')
    if boundary_error(revised,pick):return
    return revised,dict(original=row['text'],display=display,cue_start=row['start'],
                        cue_end=right,readings=evidence,display_time_interpolated=True)


def recover(src,cues,a,b,work):
    if not candidate(cues,a,b):return
    import numpy as np
    from sherpa_onnx import OfflineRecognizer
    from audio_preprocessing import asr_args, DEFAULT
    start=int(cues[b]['start']);end=int(cues[b+2]['start'])
    if start<3 or not 6<=end-start<=32:return
    evidence=[]
    with TemporaryDirectory(dir=work) as folder:
        root=Path(folder)
        subprocess.run([sys.executable,'-c','from pathlib import Path;from number_readback import prepare;'
                        'import sys;prepare(Path(sys.argv[1]))',str(root)],
                       cwd=Path(__file__).resolve().parent,check=True,timeout=180)
        pcm=subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(src),'-vn',
            *asr_args(DEFAULT),'-ss',str(start-2),'-t',str(end-start+4),'-ar','16000',
            '-f','s16le','-'],timeout=110)
        if len(pcm)!=(end-start+4)*32000:return
        samples=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768
        for model in (OfflineRecognizer.from_sense_voice(model=str(root/'sv/model.int8.onnx'),
                       tokens=str(root/'sv/tokens.txt'),num_threads=2,provider='cpu',use_itn=False,language='zh'),
                      OfflineRecognizer.from_paraformer(paraformer=str(root/'para/model.int8.onnx'),
                       tokens=str(root/'para/tokens.txt'),num_threads=2)):
            for block in (samples[32000:-32000],samples):
                stream=model.create_stream()
                stream.accept_waveform(16000,block)
                model.decode_stream(stream)
                evidence.append(stream.result.text)
        result=apply(cues,a,b,evidence)
        if result:
            rows,proof=result
            return rows,dict(proof,window=[start,end],pcm_sha256=hashlib.sha256(pcm).hexdigest(),
                             decoders=['sensevoice','paraformer'])

