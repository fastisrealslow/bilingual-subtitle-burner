"""One-time branch housekeeping: only old, merged, unchanged, unreferenced refs."""
import base64, json, os, pathlib, re, subprocess, sys, tempfile, urllib.request
REPO = "fastisrealslow/bilingual-subtitle-burner"
BRANCH = "review/branch-hygiene-20270101"
ROOT = pathlib.Path(__file__).resolve().parent
MAIN = pathlib.Path(os.environ["RUNNER_TEMP"]) / "linyuan-main-check"
TOKEN = os.environ["GH_TOKEN"]
ORIGIN = "https://github.com/" + REPO + ".git"
CUTOFF = "2026-12-25T00:00:00Z"

def api(path):
    req = urllib.request.Request("https://api.github.com/repos/" + REPO + path,
        headers={"Authorization":"Bearer "+TOKEN, "Accept":"application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)

def pages(path, key=None):
    out=[]
    for i in range(1, 15):
        data=api(path + ("&" if "?" in path else "?") + f"per_page=100&page={i}")
        batch=data[key] if key else data
        out.extend(batch)
        if len(batch)<100: return out
    raise RuntimeError("API pagination limit exceeded")

def git(*args, auth=False, allow_failure=False):
    env=dict(os.environ)
    env.pop("GH_TOKEN",None)
    env["GIT_TERMINAL_PROMPT"]="0"
    if auth:
        header=base64.b64encode(("x-access-token:"+TOKEN).encode()).decode()
        env.update({"GIT_CONFIG_COUNT":"1","GIT_CONFIG_KEY_0":"http.https://github.com/.extraheader",
                    "GIT_CONFIG_VALUE_0":"Authorization: Basic "+header})
    result=subprocess.run(["git","-C",str(MAIN),*args],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120)
    if not allow_failure and result.returncode:
        raise RuntimeError("Git command failed; no credentials or response logged")
    return result

def remote_refs(*patterns):
    output=git("ls-remote",ORIGIN,*patterns).stdout.decode()
    return {ref:sha for sha,ref in (line.split() for line in output.splitlines())}

def active_branches():
    result=set()
    for state in ("queued","in_progress","pending","waiting","requested"):
        for run in pages("/actions/runs?status="+state,"workflow_runs"):
            if run.get("head_branch"): result.add(run["head_branch"])
    return result

def referenced(names):
    if not names:return set()
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8") as f:
        f.write("\n".join(names)+"\n");f.flush()
        p=git("grep","-I","-l","-z","-F","-f",f.name,"--",allow_failure=True)
        if p.returncode not in (0,1): raise RuntimeError("Reference scan failed")
        paths=p.stdout.decode().split("\0")
    hits=set()
    for path in filter(None,paths):
        raw=(MAIN/path).read_bytes()
        for name in names:
            if name.encode() in raw: hits.add(name)
    return hits

def main():
    assert os.environ["GITHUB_REPOSITORY"]==REPO
    assert os.environ["GITHUB_REF"]=="refs/heads/"+BRANCH
    max_delete=int(os.environ["MAX_DELETE"])
    assert 1<=max_delete<=220
    manifest=json.loads((ROOT/"branch-hygiene-manifest.json").read_text())
    assert manifest["cutoff"]==CUTOFF
    candidates=manifest["candidates"]
    assert len({c["name"] for c in candidates})==len(candidates)
    for c in candidates:
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/_.-]+",c["name"]) and "/" in c["name"]
        assert c["name"] not in ("main","master",BRANCH)
        assert re.fullmatch("[0-9a-f]{40}",c["sha"])
        assert c["merged_at"]<CUTOFF
    main_head=git("rev-parse","HEAD").stdout.decode().strip()
    refs=remote_refs("refs/heads/*","refs/pull/*/head")
    if refs.get("refs/heads/main")!=main_head: raise RuntimeError("Main changed before validation")
    opens=pages("/pulls?state=open")
    open_branches={p[side]["ref"] for p in opens for side in ("head","base")}
    closed={p["number"]:p for p in pages("/pulls?state=closed")}
    protections={b["name"] for b in pages("/branches") if b.get("protected")}
    active=active_branches()
    hits=referenced([x["name"] for x in candidates])
    eligible=[]; absent=0; held=0
    for c in candidates:
        n,s,num=c["name"],c["sha"],c["pr"]
        ref=f"refs/heads/{n}"
        if ref not in refs: absent+=1;continue
        p=closed.get(num,{})
        if (refs[ref]!=s or n in hits|open_branches|protections|active
            or refs.get(f"refs/pull/{num}/head")!=s or not p.get("merged_at")
            or p["merged_at"]!=c["merged_at"] or p["merged_at"]>=CUTOFF
            or p.get("base",{}).get("ref")!="main" or p.get("head",{}).get("sha")!=s
            or p.get("head",{}).get("ref")!=n):
            held+=1;continue
        eligible.append(c)
    print(f"HYGIENE_PLAN manifest={len(candidates)} absent={absent} held={held} eligible={len(eligible)} limit={max_delete}",flush=True)
    selected=eligible[:max_delete]
    if not selected: return
    deleted=0
    for start in range(0,len(selected),12):
        group=selected[start:start+12]
        if remote_refs("refs/heads/main").get("refs/heads/main")!=main_head:
            print("HYGIENE_STOP main changed; no further deletions",flush=True)
            raise RuntimeError("Main changed")
        # Recheck open PR and queued/active runs before each group.
        now_open={p[s]["ref"] for p in pages("/pulls?state=open") for s in ("head","base")}
        now_active=active_branches()
        if any(c["name"] in now_open|now_active for c in group):
            raise RuntimeError("New branch use detected")
        leases=[f"--force-with-lease=refs/heads/{c['name']}:{c['sha']}" for c in group]
        refspecs=[f":refs/heads/{c['name']}" for c in group]
        # Atomic push with per-ref expected SHA rejects concurrent branch updates.
        p=git("push","--atomic",*leases,ORIGIN,*refspecs,auth=True,allow_failure=True)
        current=remote_refs(*[f"refs/heads/{c['name']}" for c in group])
        recovered=remote_refs(*[f"refs/pull/{c['pr']}/head" for c in group])
        if p.returncode or current or any(recovered.get(f"refs/pull/{c['pr']}/head")!=c["sha"] for c in group):
            print(f"HYGIENE_STOP git_status={p.returncode} remaining_refs={len(current)}",flush=True)
            raise RuntimeError("Deletion or recovery ref verification failed")
        deleted+=len(group)
        print(f"HYGIENE_BATCH_OK deleted={len(group)} total={deleted} recovery_refs_verified={len(group)}",flush=True)
    print(f"HYGIENE_DONE deleted={deleted} held={held} absent={absent}",flush=True)

if __name__=="__main__":
    main()
