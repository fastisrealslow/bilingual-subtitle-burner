import time
import sys
sys.path.insert(0,'.')
import json, re, sys, tempfile
from pathlib import Path
sys.path.insert(0, 'linyuan')
import produce_cn as p
from title_rewrite import error
from reuse_title_verification import validate_candidate_pool, validate_guest_fixture
# TITLE_REUSE_BEGIN
import os
if os.environ.get('TITLE_VERIFICATION_RESUMED')=='true':
    original_llm=p.llm
    def resume_llm(*args,**kwargs):
        kwargs['read_cache']=True
        return original_llm(*args,**kwargs)
    p.llm=resume_llm
# TITLE_REUSE_END
import urllib.request,urllib.error,text_runtime
def send(messages, api_key, temperature=0.3, max_tokens=2000, budget_sec=None,
         response_schema=None, read_cache=True):
    seed=int(text_runtime.request_hash(dict(backend='local',model=p.LOCAL_LLM_MODEL,runtime_version=4,m=messages,t=temperature,mt=max_tokens,schema=response_schema))[:8],16)&0x7fffffff
    data=dict(model=p.LOCAL_LLM_MODEL,messages=messages,stream=False,temperature=temperature,seed=seed,
              chat_template_kwargs=dict(enable_thinking=False),max_tokens=max_tokens)
    if 'Qwen4' in p.LOCAL_LLM_MODEL:data['chat_template_kwargs']['reasoning_effort']='off'
    data['response_format']=dict(type='json_schema',json_schema=dict(name='answer',strict=True,schema=response_schema)) if response_schema else dict(type='json_object')
    req=urllib.request.Request('http://127.0.0.1:8080/v1/chat/completions',json.dumps(data).encode(),{'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=min(budget_sec or 600,1800)) as r:result=json.load(r)
    except urllib.error.HTTPError as e:
        raise p.LocalTextUnavailable(str(e)+' '+e.read(160).decode('utf8','replace')) from e
    c=result['choices'][0];s=(c['message']['content'] or '').strip()
    print('METRIC27',json.dumps(result['usage']),c['finish_reason'])
    if c['finish_reason']=='length' or not s:raise p.LocalTextUnavailable('Draft empty or cut off')
    return s
p.llm=send
from text_runtime import THINK
runtime=dict(model=p.LOCAL_LLM_MODEL,model_digest=p.LOCAL_LLM_DIGEST,think=THINK)
results=[]; failures=[]
cases=('linyuan_0913_title.json','linyuan_0913_landscape_title.json')
selected=os.environ.get('TITLE_CHECK_FIXTURE','')
assert not selected or selected in cases, 'Unknown real subtitle case'
for name in ((selected,) if selected else cases):
    started=time.monotonic()
    fixture=json.loads((Path('tests/fixtures')/name).read_text())
    cues=fixture['cues'];result={}
    try:
        with tempfile.TemporaryDirectory() as directory:
            result=p.copywrite(cues,list(range(len(cues))),'林园','访谈','',Path(directory),reviewed_title=fixture['old_title'])
        assert result['title_rewrite']['review']['method']=='cpu_text_review', '本次实测必须经过实际 CPU 生成和复核'
        validate_candidate_pool(result)
        issue=error(result['title'],result['title_rewrite'],''.join(c['text'] for c in cues))
        assert not issue, issue
        validate_guest_fixture(dict(fixture=name,**result))
        # A model's own true flags are insufficient: run 150 approved
        # this host hypothesis as the guest's conclusion.
        if name=='linyuan_0913_landscape_title.json':
            for candidate in (result['title'],result['cover_title']):
                assert not re.search(r'新品.{0,12}(未达预期|不及预期|遇冷|反馈差)',candidate), '把主持人的新品假设当成嘉宾结论'
        results.append(dict(fixture=name,passed=True,runtime=runtime,**result))
    except Exception as exc:
        failures.append(name)
        results.append(dict(fixture=name,passed=False,error=str(exc),runtime=runtime,**result))
    finally:
        Path('title-claim-verification.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
        print("TEST27 "+json.dumps(dict(test="full",id=name,seconds=round(time.monotonic()-started,2),title=result.get('title'),cover=result.get('cover_title'),passed=results[-1]['passed'],model=p.LOCAL_LLM_MODEL,error=results[-1].get("error","")[:110]),ensure_ascii=False))
assert not failures, '真实字幕标题验收未通过：'+','.join(failures)