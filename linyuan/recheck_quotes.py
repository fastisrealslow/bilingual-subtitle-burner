"""Offline supplementary ASR. Supply the archived 16 kHz mono WAV for the source.
Usage: python recheck_quotes.py audio.wav sv_dir para_dir 673 688 一五一五年
Requires sherpa-onnx 1.12.40 and unpacked SenseVoice and Paraformer int8 models.
No runner dependency, media uploads, transcript edits or verdicts.
"""
import hashlib
import json
from pathlib import Path
import sys
import wave


def observe(audio, sv, para, start, end, quote):
    import numpy as np
    from sherpa_onnx import OfflineRecognizer
    with wave.open(str(audio)) as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (16000,1,2):
            raise ValueError('expected mono PCM16 at 16 kHz')
        if not quote or not 2 <= start < end <= f.getnframes()/16000-2:
            raise ValueError('invalid quote or interval')
        f.setpos((start-2)*16000)
        pcm = f.readframes((end-start+4)*16000)
    samples = np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768
    result = dict(quote=quote,window=[start,end],
                  pcm16le_16k_padded_sha256=hashlib.sha256(pcm).hexdigest())
    for name,model in (
        ('sensevoice',OfflineRecognizer.from_sense_voice(
            model=str(sv/'model.int8.onnx'),tokens=str(sv/'tokens.txt'),
            num_threads=4,provider='cpu',use_itn=False,language='zh')),
        ('paraformer',OfflineRecognizer.from_paraformer(
            paraformer=str(para/'model.int8.onnx'),tokens=str(para/'tokens.txt'),num_threads=4))):
        result[name] = 0
        for window in (samples[32000:-32000],samples):
            stream = model.create_stream()
            stream.accept_waveform(16000,window)
            model.decode_stream(stream)
            result[name] += int(quote in stream.result.text)
    return result


if __name__ == '__main__':
    audio,sv,para,start,end,quote = sys.argv[1:]
    print(json.dumps(observe(audio,Path(sv),Path(para),int(start),int(end),quote),
                     ensure_ascii=False,indent=2))
