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
def cases():
 data={}
 for name in ('actor','hypothesis','consumer_upgrade_title'):
  a=read('tests/fixtures/linyuan_published_'+name+'.json');key=a.get('bvid',a.get('published_bvid'))
  data[key]=a.get('transcript') or ''.join(c['text']for c in a['cues'])
 for zid,key,sha in [(17895119152,'BV1kSSLzZEoL','f2ca3ea36d96bba0fb92cee03440d000c331d61e68c74d7820bb55b95d930e06'),(17907313431,'BV1HES7zZETX','07a997d2d049ed69deb7d6b3ab7900934617f5c86515f9ec4b947f5e4aa97499'),(17882561499,'BV1VKS5zuEVE','ca18b6b6b9f5f56fe9afcf5536ba85f84815185b28581ed938775b352e06208b')]:
  with zipfile.ZipFile(os.environ.get('ZIP_ROOT','.')+'/'+str(zid)+'.zip') as z, tempfile.TemporaryDirectory() as td:
   raw=json.loads(z.read("meta.json"));m=raw[0] if isinstance(raw,list) else raw
   assert m['fingerprints']['sha256']==sha and hashlib.sha256(z.read(m['final'])).hexdigest()==sha
   for f in m['subtitle_files']:
    assert f==Path(f).name and f.endswith('.ass')
    Path(td,f).write_bytes(z.read(f))
   data[key]='\n'.join(x[2] for x in clip_index._timeline(m,td,m['duration_sec']))
 return data
def setup():
 specs={}
 if not mini:
  tags=api('/api/tags')['models'][0];specs=dict(digest=tags['digest'],size=tags['size'],quant=tags['details']['quantization_level'],params=tags['details']['parameter_size'])
 out(test='machine',cpu=next(l.split(':')[1].strip() for l in Path('/proc/cpuinfo').read_text().splitlines() if 'model name' in l),cores=os.cpu_count(),**metrics(),**specs)
 _,m=run('Reply ready',None,False,8,0);out(test='warm',**m)
 if not mini:
  ps=api('/api/ps')['models'][0];out(test='resident',resident=ps['size'],vram=ps['size_vram'],context=ps.get('context_length'))
def brief(think,extra=False):
 props={s:dict(type='string')for s in ('topic','quote','title','cover')}
 sch=dict(type='object',properties=props,required=list(props),additionalProperties=False)
 prompt='你负责林园财经访谈短视频。仅根据下列真实字幕，选择一个具体、值得看且原文支持的主选题 topic，附林园说的连续原话 quote（8到30字），再拟 B 站标题 title（林园：开头，含前缀不超32字）和配套封面短句 cover（4到12字，不加前缀）。直接自然，有信息量，不杜撰收益、不荐股，保留否定、条件、时间和主体。区分主持人提问和嘉宾观点。仅输出规定 JSON。'
 if extra:prompt+='先核对说话人。用最具体的原话支撑一个反差或因果，不能把假设写成事实、预测写成现状、举例写成买入建议。标题和封面各自独立也必须成立，封面补充关键细节，别只缩写标题。禁止空泛提问。'
 for i,(key,text) in enumerate(cases().items()):
  meta=dict(test='brief2' if extra else 'brief',id=key,think=think,sha=digest(text))
  try:
   s,d=run(prompt+'\n字幕开始\n'+text,sch,think,1080 if think else 384,.35,20261227+i)
   meta.update(d);p=json.loads(s)
   norm=lambda x:re.sub(r'\W','',x)
   q=norm(p['quote']);title=p['title'];cover=p['cover']
   out(**meta,answer={k:p[k] for k in props},quote=len(q)>=8 and q in norm(text),length=title.startswith('林园：') and len(title)<=32 and 4<=len(cover)<=12,fit=bool(H.cover_fits(cover)))
  except Exception as e:out(**meta,error=str(e)[:152])
def select(think):
 cues=read('tests/fixtures/linyuan_keynote_topic_questions.json')['cues']
 rows=list({r['start']:r for w in K.windows(cues) for r in w if r['start']>=275}.values())
 prompt,sch=K.request(rows)
 meta=dict(test='select',id='BV1RJ411Q7Ki',think=think,sha=digest(prompt))
 try:
  s,d=run(prompt,sch,think,1100 if think else 256,0)
  meta.update(d);p=json.loads(s);meta.update(answer=p);ok,no=K.validate(cues,rows,p)
  out(**meta,valid=[[x['start'],x['end']] for x in ok],rejected=no)
 except Exception as e:out(**meta,error=str(e)[:130])
def live(which):
 import produce_cn as pc
 corpus=read('linyuan/simulations/benchmark-20260921/production-title-corpus.json')
 sample=read('tests/fixtures/linyuan_published_consumer_upgrade_title.json') if which=='published' else corpus[int(which)]
 cues=sample['cues'];head=dict(test='production',id=sample.get('published_bvid',sample.get('id')),think=False)
 t=time.monotonic();old=pc.llm;calls=[]
 def hook(*a,**kw):
  kw['read_cache']=False
  p=time.monotonic();c=dict(stage=list((kw.get('response_schema') or {}).get('properties',{})))
  try:return old(*a,**kw)
  finally:
   c['seconds']=round(time.monotonic()-p,2);calls.append(c)
 pc.llm=hook
 try:
  with tempfile.TemporaryDirectory() as tmp:
   result=pc.copywrite(cues,list(range(len(cues))),'林园',sample.get('occasion',''),'',Path(tmp),'',require_quote=True,source_sha256=sample.get('source_sha256'))
   out(**head,seconds=round(time.monotonic()-t,1),calls=calls,title=result.get('title'),cover=result.get('cover_title'),source=str(result.get('title_proof',{}).get('method','')))
 except Exception as e:out(**head,seconds=round(time.monotonic()-t,1),calls=calls,error=(type(e).__name__+' '+str(e))[:210])
 finally:pc.llm=old
if __name__=='__main__':
 if sys.argv[1]=='quick':
  setup()
  for thinking in modes:
   brief(thinking);select(thinking)
  if os.getenv('SECOND')=='1':brief(False,True)
 else:live(sys.argv[1])
