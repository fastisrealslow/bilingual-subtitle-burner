import os,json,tempfile
from pathlib import Path
import produce_cn as pc,source_readback as sr
root=Path(os.environ['RUNNER_TEMP'])/'prior'/'_tmp'
def read(key):return json.loads((root/(key+'.json')).read_text())
sha=read('source_quality')['source_sha256']
assert sha=='a4632f5bbe190e2811936a3caefa786ad427418110c3be4f6fd72a3a48f6db0e'
assert read('asr_raw_chunks')[0]['source_pcm_sha256']=='5f23d24761469fb5f98a8396b920bc49c8e461b0376514d5a138d1cec9d28b14'
for suffix in ('','_2','_3'):
 d=read('asr_recheck'+suffix)
 obs=d['observations']
 assert obs['sha']==sha and obs['pcm']==read('asr_raw_chunks')[0]['source_pcm_sha256']
 p=read('asr_recheck_candidates_'+str(int(suffix[1])-1))['candidates'][0] if suffix else read('source_question_answers')[0]
 rows=read('cues_raw')[p['start']:p['end']+1]
 assert pc.editorial.text_digest(''.join(t['text'] for t in rows))==d['transcript_sha256']==obs['transcript_sha256']
 raw=(root/f'editorial_response{suffix}-0.txt').read_text()
 pc.llm=lambda *a,**kw:raw
 pc._independent_transcript=lambda *a:d['independent']
 sr.observe=lambda *a:obs
 with tempfile.TemporaryDirectory() as td:
  try:
   r=pc._argument_with_readback(None,rows,[dict(start=0,end=len(rows)-1)],'林园','',Path(td),suffix,read('source_quality'),list(range(len(rows))))
   assert suffix and not pc.editorial.review_error(r) and r['source_readback']['decision']=='confirmed_restart'
   assert r['transcript_sha256']==d['transcript_sha256'] and r['confirmed_speech_restarts'][0]['reads']==4
   print('VERDICT unchanged confirmed restart',suffix,r['source_readback']['decision'])
  except pc.VisualQualityError as e:
   assert not suffix and e.story_asr_issues
   print('VERDICT conflicting percentages still rejected')
