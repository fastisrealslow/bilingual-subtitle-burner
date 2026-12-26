"""Regression of the production text backend. No upload or publisher imports."""
from pathlib import Path
import hashlib, json, os, re, sys, tempfile, time, urllib.request, urllib.error, zipfile
sys.path.insert(0,'linyuan')
import clip_index, keynote_proposals as K, headline_policy as H
from datetime import datetime
model=os.environ['LOCAL_LLM_MODEL']
mini=os.getenv('ENGINE')=='llama'
variant=os.environ.get('VARIANT','')
modes=[False,True] if variant=='both' else [variant=='think']
ctx=16384
def read(p):return json.loads(Path(p).read_text())
def out(**d):
 d.update(model=model)
 print('TEST27 '+json.dumps(d,ensure_ascii=False,separators=(',',':')),flush=True)
 with open('bench.jsonl','a') as g:g.write(json.dumps(d,ensure_ascii=False)+'\n')
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
def api(path,data=None,timeout=660):
 url='http://127.0.0.1:'+('8080' if mini else '11434')+path
 body=None if data is None else json.dumps(data).encode()
 try:
  with urllib.request.urlopen(urllib.request.Request(url,body,{'Content-Type':'application/json'}),timeout=timeout) as r:return json.load(r)
 except urllib.error.HTTPError as e:raise ValueError(str(e)+e.read(255).decode()) from e
def metrics():
 d={}
 for line in Path('/proc/meminfo').read_text().splitlines():
  if line.startswith(('MemTotal:','MemAvailable:','SwapFree:')):d[line.split(':')[0]]=int(line.split()[1])//1024
 return d
def run(prompt,schema,think,n=384,temp=.35,seed=20261227):
 t=time.monotonic()
 m=[dict(role='user',content=prompt)]
 if mini:
  data=dict(model=model,messages=m,temperature=temp,seed=seed,max_tokens=n,chat_template_kwargs=dict(enable_thinking=think))
  if schema:data.update(response_format=dict(type='json_schema',json_schema=dict(name='answer',strict=True,schema=schema)))
  r=api('/v1/chat/completions',data)
  c=r['choices'][0];s=c['message']['content'] or '';why=c['finish_reason'];thought=c['message'].get('reasoning_content') or ''
  ti=r['usage']['prompt_tokens'];to=r['usage']['completion_tokens']
 else:
  data=dict(model=model,messages=m,stream=False,think=think,keep_alive='1h',options=dict(num_ctx=ctx,num_predict=n,seed=seed,temperature=temp))
  if schema:data['format']=schema
  r=api('/api/chat',data)
  s=r['message']['content'];thought=r['message'].get('thinking') or '';why=r.get('done_reason');ti=r.get('prompt_eval_count',0);to=r.get('eval_count',0)
 d=dict(seconds=round(time.monotonic()-t,2),inp=ti,tokens=to,thought_chars=len(thought),done=why,available=metrics()['MemAvailable'])
 if not mini:
  for k in ['prompt_eval_duration','eval_duration','load_duration']:d[k]=round(r.get(k,0)/1e9,2)
 return s,d
def selector():
 import produce_cn as pc
 cues=read('tests/fixtures/linyuan_keynote_topic_questions.json')['cues']
 rows=list({r['start']:r for w in K.windows(cues) for r in w if r['start']>=275}.values())
 prompt,sch=K.request(rows)
 prompt=('优先寻找120至330秒的连续完整论证，先看能否保留同一观点的前提、案例、反例和结论。'
         '完整长段优先于其中的短摘句。没有合适长段时仍保留独立短观点，禁止跨题或补白凑时长。\n'+prompt)
 t=time.monotonic()
 try:
  s=pc.llm([dict(role='user',content=prompt)],'',temperature=0,max_tokens=256,budget_sec=600,response_schema=sch,read_cache=False)
  ok,no=K.validate(cues,rows,json.loads(s))
  out(test='long',id='BV1RJ411Q7Ki',sha=digest(prompt),seconds=round(time.monotonic()-t,2),valid=[[x['start'],x['end']] for x in ok],rejected=no,model_digest=pc.LOCAL_LLM_DIGEST)
 except Exception as exc:out(test='long',id='BV1RJ411Q7Ki',sha=digest(prompt),error=str(exc)[:160],seconds=round(time.monotonic()-t,2))
if __name__=='__main__':selector()
