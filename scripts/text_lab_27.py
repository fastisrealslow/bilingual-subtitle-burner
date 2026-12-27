from fc import index as fc
from pathlib import Path
import tempfile,zipfile,concurrent.futures,json
from produce_cn import story_selection_inputs
from publication_history import read
st=read('linyuan/.automation/fc_state.json')
entries={x['slug']:x for x in fc._latest_dispatches(st)}
def check(row):
 i,slug,run=row
 sm=entries[slug]['production_failure_summary']
 context=sm['source_context']
 if not any('现场封面' in x['reason'] for x in sm['failures']):return [i,'other']
 arts=fc.gh('GET',f'/actions/runs/{run}/artifacts?per_page=100',timeout=25)['artifacts']
 rec=next((a for a in arts if a['name']=='editorial-'+slug and not a['expired']),None)
 if not rec:return [i,'expired']
 with tempfile.TemporaryDirectory() as folder:
  p=Path(folder)/'report.zip'
  fc.download_reviewed_zip(rec['id'],p,attempts=1,timeout_sec=30,max_bytes=16000000)
  with zipfile.ZipFile(p) as z:
   def item(name):
    k=next((k for k in z.namelist() if k.split('/')[-1]==name),None)
    if k and z.getinfo(k).file_size<8000000:return json.loads(z.read(k))
   report=item('source_quality.json') or {}
   if report.get('source_sha256')!=context['source_sha256']:return [i,'mismatch']
   selection=item('story_selection.json') or {}
   picks=selection.get('selected') or []
   cues=item('cues_raw.json')
   if not picks or not cues:return [i,'evidence',len(picks),bool(cues)]
   ok,excluded=story_selection_inputs(cues,picks,report,context['source_url'],st)
   return [i,'ok',len(picks),len(ok),[str(a.get('story_selection',{}).get('event_quote',''))[:17] for a in ok[:3]]]
def safe(row):
 try:res=check(row)
 except Exception as e:res=[row[0],type(e).__name__]
 print('F31',json.dumps(res,ensure_ascii=False),flush=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 list(pool.map(safe,[[0,"ly-1226-83f4ca",51934320480],[1,"ly-1218-0896f0",50382788841],[2,"ly-1218-09425e",50225436309],[3,"ly-1214-09537c",49404047218],[4,"ly-1214-3e4c68",49391870719],[5,"ly-1214-9ef0a0",49359226621],[6,"ly-1214-17b2d0",49349576716],[7,"ly-1214-1ab78c",49322520065],[8,"ly-1214-388d20",49295551669],[9,"ly-1214-cbeb39",49261151731],[10,"ly-1214-e40736",49201099827],[11,"ly-1214-01e371",49193821783],[12,"ly-1203-daaf4b",47191218624],[13,"ly-1202-68a153",46979688417],[14,"ly-1201-693a98",46768230536],[15,"ly-1128-36e1eb",46166822511],[16,"ly-1127-a137d3",46085089154],[17,"ly-1126-34e894",45821317909],[18,"ly-1125-b08426",45637170714],[19,"ly-1125-38104a",45637136849],[20,"ly-1125-814aa6",45616223877],[21,"ly-1125-964279",45537280407],[22,"ly-1124-d6b68a",45485863053],[23,"ly-1123-be0856",45191672865],[24,"ly-1123-608b59",45178826163],[25,"ly-1123-948b69",45139153148],[26,"ly-1122-b87bc0",44997611548],[27,"ly-1122-c84e1a",44997599711],[28,"ly-1121-e719d1",44847916714],[29,"ly-1120-79ed84",44812075823],[30,"ly-1120-0d2b69",44812053168],[31,"ly-1119-9e8bc7",44599678294],[32,"ly-1119-8cc5a1",44564702063],[33,"ly-1119-e14e30",44552611751],[34,"ly-1119-14ee0c",44448271687],[35,"ly-1118-9e88ce",44233632730],[36,"ly-1117-e98921",44107557917],[37,"ly-1116-2e0e81",43780303998],[38,"ly-1108-e82324",42502669517],[39,"ly-1108-2c5e36",42501360941],[40,"ly-1108-3af932",42439240566],[41,"ly-1107-493f0a",42371849242],[42,"ly-1106-e3b4db",42208690195],[43,"ly-1101-17655a",41321353045],[44,"ly-1101-537cb4",41285632375],[45,"ly-1101-7640cf",41273105184],[46,"ly-1031-87da70",41254563254],[47,"ly-1031-3451a1",41253969941],[48,"ly-1031-062c85",41229417431],[49,"ly-1031-edfe2a",41226898087],[50,"ly-1031-289236",41211512995],[51,"ly-1031-fdd71e",41207651277],[52,"ly-1031-e42479",41199855801],[53,"ly-1031-2796df",41180410361],[54,"ly-1031-0b5e1c",41174607514],[55,"ly-1031-f4cd14",41162502890],[56,"ly-1031-e928e7",41155310915],[57,"ly-1030-05810e",41056736573],[58,"ly-1030-0e37dd",41055342065],[59,"ly-1030-b56266",41019720513],[60,"ly-1030-42c704",41009021972],[61,"ly-1030-ac9151",40993251590],[62,"ly-1017-e989b4",40030970612],[63,"ly-1023-56d188",39946545342]]))
