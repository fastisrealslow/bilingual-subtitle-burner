import json,os,urllib.request
def get(path):
 url='https://api.github.com/repos/'+os.environ['GITHUB_REPOSITORY']+path
 with urllib.request.urlopen(urllib.request.Request(url,headers={'Authorization':'Bearer '+os.environ['GITHUB_TOKEN']}),timeout=22) as u:return json.load(u)
for wf in ['linyuan-produce-cn','linyuan-source-inventory','linyuan-dispatch-runner']:
 for r in get('/actions/workflows/'+wf+'.yml/runs?per_page=10')['workflow_runs']:
  print('LIVE31',wf,r['id'],r['created_at'],r['display_title'][:55],r['conclusion'] or r['status'])
