"""Bounded real CPU English ASR and Chinese translation probe, synthetic speech only."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

CASES=(
    "The test begins at two seconds.",
    "This sentence is not an actual quotation.",
    "The example costs fifteen dollars, not fifty.",
)
MODEL="Qwen/Qwen3-ASR-0.6B"
# Same reviewed CPU model revision used by linyuan/asr_production_config.json.
REVISION="5eb144179a02acc5e5ba31e748d22b0cf3e303b0"


def tokens(text):
    numbers={"2":"two","15":"fifteen","50":"fifty"}
    return [numbers.get(w,w) for w in re.findall(r"[a-z]+|[0-9]+",text.lower())]


def wer(a,b):
    a,b=tokens(a),tokens(b)
    if not a:return 0.0 if not b else 1.0
    d=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        n=[i]
        for j,y in enumerate(b,1):
            n.append(min(n[-1]+1,d[j]+1,d[j-1]+(x!=y)))
        d=n
    return d[-1]/len(a)


def write_report(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")


def asr(root):
    # Synthesize ordinary test speech. No imitation, voice clone, or recording
    # of either public figure. The words are created for this test, not quotes.
    import torch
    from huggingface_hub import snapshot_download
    from asr_cpu_benchmark import offline_only
    root.mkdir(parents=True,exist_ok=False)
    for i,case in enumerate(CASES,1):
        raw=root/f"case-{i}-raw.wav"; wav=root/f"case-{i}.wav"
        subprocess.run(["espeak-ng","-v","en-us","-s","135","-w",str(raw),case],check=True,timeout=20)
        subprocess.run(["ffmpeg","-v","error","-i",str(raw),"-ac","1","-ar","16000",
                        "-c:a","pcm_s16le",str(wav)],check=True,timeout=20)
    weights=Path(snapshot_download(MODEL,revision=REVISION))
    if weights.name!=REVISION:
        raise RuntimeError("ASR snapshot identity mismatch")
    offline_only()
    torch.set_num_threads(2);torch.set_num_interop_threads(1)
    from qwen_asr import Qwen3ASRModel
    start=time.monotonic()
    model=Qwen3ASRModel.from_pretrained(str(weights),dtype=torch.float32,device_map="cpu",
                                       max_inference_batch_size=1,max_new_tokens=128)
    rows=[]
    for i,case in enumerate(CASES,1):
        wav=root/f"case-{i}.wav"
        text=model.transcribe(audio=str(wav),language="English",context="")[0].text
        row={"id":i,"expected":case,"recognized":text,"wer":round(wer(case,text),4),
             "sha256":hashlib.sha256(wav.read_bytes()).hexdigest()}
        rows.append(row)
        print("SYNTHETIC_ASR",json.dumps(row,ensure_ascii=False),flush=True)
    result={"model":MODEL,"model_revision":REVISION,"language":"English","networking_during_inference":False,
            "synthetic_ordinary_tts":True,"elapsed":round(time.monotonic()-start,2),"cases":rows,
            "passes":all(row["wer"]<=.35 for row in rows)}
    write_report(root/"asr-proof.json",result)
    if not result["passes"]:
        raise RuntimeError("Synthetic ASR accuracy below provisional threshold")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as f:
            f.write("recognized="+json.dumps([r["recognized"] for r in rows],ensure_ascii=False)+"\n")


def translate(root):
    from qwen4_bootstrap import install,manage,DIGEST,QUANT
    from text_runtime import QWEN4_MODEL, qwen4_chat
    root.mkdir(parents=True,exist_ok=False)
    recognized=json.loads(os.environ["SYNTHETIC_ASR_JSON"])
    if not isinstance(recognized,list) or len(recognized)!=len(CASES) or any(
        not isinstance(t,str) or not 1<=len(t)<=250 or wer(c,t)>.35 for c,t in zip(CASES,recognized)):
        raise RuntimeError("Unbound synthetic text")
    model_root=install()
    schema={"type":"object","properties":{"translated":{"type":"string"}},
            "required":["translated"],"additionalProperties":False}
    rows=[]
    try:
        for i,text in enumerate(recognized,1):
            response=qwen4_chat([
                {"role":"system","content":"把英文合成测试句忠实翻译为简体中文。保留数字、否定及语义。不要解释，不要增添人名，输出JSON translated字段。"},
                {"role":"user","content":text}],temperature=.1,max_tokens=128,seed=42,schema=schema,timeout=120)
            if response["done_reason"]!="stop":raise RuntimeError("incomplete translation")
            obj=json.loads(response["message"]["content"])
            translation=obj["translated"]
            if set(obj)!={"translated"} or not isinstance(translation,str) or not re.search(r"[\u4e00-\u9fff]",translation):
                raise RuntimeError("invalid Chinese translation")
            row={"id":i,"recognized":text,"translated":translation}
            rows.append(row)
            print("SYNTHETIC_TRANSLATION",json.dumps(row,ensure_ascii=False),flush=True)
        # Deliberately narrow checks; humans must still review semantic fidelity.
        t=rows[2]["translated"]
        n1=bool(re.search(r"(?:15|十五)",t));n2=bool(re.search(r"(?:50|五十)",t))
        neg=bool(re.search(r"非|不是|而不|并非|而非|不是",t))
        neg2=bool(re.search(r"非|不|没有",rows[1]["translated"]))
        checks={"both_numbers_and_negation":n1 and n2 and neg,"not_a_quote":neg2}
        result={"model":QWEN4_MODEL,"quant":QUANT,"digest":DIGEST,"synthetic":True,
                "transport":"loopback-only","cases":rows,"coarse_semantic_checks":checks}
        write_report(root/"translation-proof.json",result)
        if not all(checks.values()):raise RuntimeError("synthetic translation guard failed")
    finally:
        manage(model_root,stop=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("asr","translate"));p.add_argument("--root",required=True,type=Path)
    args=p.parse_args()
    (asr if args.mode=="asr" else translate)(args.root)


if __name__=="__main__":
    main()
