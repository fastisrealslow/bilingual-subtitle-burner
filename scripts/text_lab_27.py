from pathlib import Path
import tempfile,zipfile,os,hashlib,json
import produce_cn as pc, portrait_library as lib
import index as fc
with tempfile.TemporaryDirectory() as d:
 base=Path(d)
 ref=pc._download_speaker_reference('林园',base)
 for topic,key in [('投资','market'),('企业','interview'),('观点','podium')]:
  p=lib.render(base/'cover.jpg',ref,'a'*64,topic,'无清晰原画',pc.select_verified_cover_face)
  assert p['archive_key']==key
  assert not fc.cover_quality_error(p)
  assert not fc.artifact_cover_error(dict(cover_proof=p,cover='cover.jpg'),base)
  print('PORTRAIT',key,p['source_identity']['cosine_score'],p['source_identity']['sharpness'])
 assert 'portrait_library.py' in zipfile.ZipFile(Path(os.environ['RUNNER_TEMP'])/'fc.zip').namelist()
