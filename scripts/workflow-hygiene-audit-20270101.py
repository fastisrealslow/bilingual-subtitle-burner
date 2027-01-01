"""Read-only last-run evidence; no workflow or branch writes."""
import json,os,pathlib,urllib.request,urllib.parse
REPO="fastisrealslow/bilingual-subtitle-burner"
assert os.environ["GITHUB_REPOSITORY"]==REPO
ROOT=pathlib.Path(__file__).resolve().parent
items=json.loads((ROOT/"workflow-hygiene-manifest.json").read_text())
def api(path):
    req=urllib.request.Request("https://api.github.com/repos/"+REPO+path,headers={
        "Authorization":"Bearer "+os.environ["GH_TOKEN"],"Accept":"application/vnd.github+json"})
    with urllib.request.urlopen(req,timeout=20) as res:return json.load(res)
for x in items:
    name=pathlib.Path(x["file"]).name
    try:
        q=api("/actions/workflows/"+urllib.parse.quote(name,safe="")+"/runs?per_page=1")
        last=(q.get("workflow_runs") or [{}])[0]
        result={"file":name,"sha":x["sha"],"total_runs":q.get("total_count"),
                "status":last.get("status"),"conclusion":last.get("conclusion"),
                "last_run_id":last.get("id"),"updated_at":last.get("updated_at")}
        print("WORKFLOW_AUDIT "+json.dumps(result),flush=True)
    except Exception as e:
        print("WORKFLOW_AUDIT "+json.dumps({"file":name,"error":type(e).__name__}),flush=True)
