"""Read only the two bound editorial inputs. Keep text out of logs and exports."""
from pathlib import Path
import sys,os,json,re,tempfile,contextlib,time
sys.path.insert(0,'linyuan')
import produce_cn as pc
import transcript_audit,transcript_impact,editorial_policy as ep
inputs=[["mind",52000327174,"ly-1219-6fcc6e","1db23c087c25430f8f2126221f3cd901a244d1f1cb12d360dca9255f420cc5ab","f07d16476226c0e0391729d81f2d6ff0187ecf7a01abf4c1697b1b65834ab4b1"],["fourth",52000306739,"ly-1219-96c94e","a4632f5bbe190e2811936a3caefa786ad427418110c3be4f6fd72a3a48f6db0e","e9e0db42db457067de7e09f116065998ab14cba4d113b661188c336d6d014e77"]]
for key,run,name,sha,digest in inputs:
 root=Path(os.environ['RUNNER_TEMP'])/('input-'+key)/'_tmp'
 def read(key):return json.loads((root/(key+'.json')).read_text())
 assert read('source_quality')['source_sha256']==sha
 old=read('editorial_review')
 rows=read('source_question_answers')
 cues=read('cues_raw')
 assert len(rows)==1
 text=''.join(c['text'] for c in cues[rows[0]['start']:rows[0]['end']+1])
 assert ep.text_digest(text)==digest==old['transcript_sha256']
 out=dict(test='argument',id=key,run=run,model=pc.LOCAL_LLM_MODEL,model_digest=pc.LOCAL_LLM_DIGEST,sha=digest)
 if os.environ['REQUESTED_TEXT_MODEL']=='default':assert pc.LOCAL_LLM_DIGEST==old['review_model_digest']
 else:assert pc.LOCAL_LLM_DIGEST=='56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90'
 t=time.monotonic()
 with tempfile.TemporaryDirectory() as work, open(os.devnull,'w') as silence,contextlib.redirect_stdout(silence),contextlib.redirect_stderr(silence):
  work=Path(work)
  try:
   review=pc.review_complete_argument(cues,rows,'林园','',work,'')
   out['passed']=True
  except Exception as exc:
   out.update(passed=False,error=type(exc).__name__)
   review=json.loads((work/'editorial_review.json').read_text()) if (work/'editorial_review.json').exists() else {}
  out.update(seconds=round(time.monotonic()-t,2),issues=len(review.get('issues') or []),needAudio=review.get('requires_audio_review'),complete=review.get('complete_argument'))
  def invoke(prompt,schema):
   return pc.llm([dict(role='user',content=prompt)],'',temperature=0,max_tokens=1200,budget_sec=pc.text_budget(180),response_schema=schema,read_cache=False)
  t=time.monotonic()
  try:
   verdict=transcript_audit.review(text,'林园',pc.LOCAL_LLM_MODEL,invoke,work/'audit.json',model_digest=pc.LOCAL_LLM_DIGEST)
   final=transcript_impact.assess(text,verdict,invoke) if not verdict['passed'] else verdict
   out.update(subtitle=final['passed'],initial=verdict['passed'],kinds=[x.get('kind') for x in verdict['issues']])
  except Exception as e:out['auditError']=type(e).__name__
  out['auditSeconds']=round(time.monotonic()-t,2)
 print('TEST27 '+json.dumps(out),flush=True)
 with open("bench.jsonl","a") as f:f.write(json.dumps(out)+'\n')
