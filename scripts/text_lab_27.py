import json,os,urllib.request
def get(path):
 url='https://api.github.com/repos/'+os.environ['GITHUB_REPOSITORY']+path
 with urllib.request.urlopen(urllib.request.Request(url,headers={'Authorization':'Bearer '+os.environ['GITHUB_TOKEN']}),timeout=20) as u:return json.load(u)
for r in get('/actions/workflows/linyuan-source-inventory.yml/runs?per_page=8')['workflow_runs']:
 print('INV',r['id'],r['created_at'],r['status'],r['conclusion'])
 if r['conclusion']=='failure':
  for job in get('/actions/runs/'+str(r['id'])+'/jobs')['jobs']:
   print('FAILED',job['id'],[a['name'] for a in job['steps'] if a['conclusion']=='failure'])
for run in [52030778091,52034499024,52030894092,52038021479]:
 items=get('/actions/runs/'+str(run)+'/artifacts')['artifacts']
 print('RECEIPT',run,[(i['id'],i['name'])for i in items if i['name'].startswith(('production-reject-','deliver-'))])
