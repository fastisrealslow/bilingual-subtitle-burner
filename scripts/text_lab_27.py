"""One-shot field story production retry. Run from repo root with PYTHONPATH=linyuan:linyuan/fc.
Only --apply writes. An unresolved dispatch intent blocks replay until reconciled.
"""
import argparse
import calendar
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError

from fc import index as fc
import source_admission_guard as guard

RULE = "field-archive-recovery-20261227"
INTENT = "field_archive_recovery_intent"
WORKFLOW = "/actions/workflows/" + fc.WF_PRODUCE
EXPECTED = {"ly-1214-e40736":[49201099827,"https://m.weibo.cn/detail/5232505550806632","beab0e8b212b485fd034235672d877f3c6a23cd1b27aa7dae1b7c81e858ea372"],"ly-1121-e719d1":[44847916714,"https://m.weibo.cn/detail/5306100496991735","205ade54672489c0b05efc93ce57671e95b6e09601b7f4d9932f14a82de69671"],"ly-1218-0896f0":[50382788841,"https://m.weibo.cn/detail/5260747111141288","414209882994332f9c367d4da2896392dd7f0fe3d2632da6c563580a0875d54b"],"ly-1214-1ab78c":[49322520065,"https://m.weibo.cn/detail/5201829061465473","bbe8e93ad122b1870744971b54de67f8937cea7e20e5d3f154c6e0be4bce7098"],"ly-1214-3e4c68":[49391870719,"https://m.weibo.cn/detail/5268439028729797","8644edb86cc64a60b3647b9ee5ac42347d0f501da856c392b8fec48a4a1b49fe"],"ly-1214-9ef0a0":[49359226621,"https://m.weibo.cn/detail/5146753678709965","032bcfdd02d4500e44c6aa0ba4f73305c2361e299bdc4a813625766062d1da79"]}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def manifest(path):
    rows = json.loads(Path(path).read_text())
    require(len(rows) == len(EXPECTED) and {r["slug"] for r in rows} == set(EXPECTED), "unexpected retry set")
    for r in rows:
        run, page, digest = EXPECTED[r["slug"]]
        require((r["run"], r["url"], r["sourceDigest"]) ==
                (run, page, digest), "unexpected origin")
    return rows


def get(path):
    return fc.gh("GET", path, timeout=30)


def check_commit(minimum, head):
    require(re.fullmatch("[0-9a-f]{40}", head), "missing head commit")
    if head != minimum:
        require(get(f"/compare/{minimum}...{head}?per_page=1")["status"] == "ahead",
                "required production revision missing")


def latest(state):
    return {e["slug"]: e for e in fc._latest_dispatches(state)}


def validate(r, state, inventory):
    slug, run, url, digest = r["slug"], r["run"], r["url"], r["sourceDigest"]
    e = latest(state)[slug]
    require(not e.get(INTENT), f"{slug}: unresolved POST, check Actions before any retry")
    previous = e.get("automatic_rule_recoveries", {}).get(RULE)
    if previous is not None:
        require(previous["run_id"] == run and previous["dispatch_run_id"] > 0, "invalid receipt")
        print(slug, "already dispatched", previous["dispatch_run_id"], flush=True)
        return None
    require(e["failed"] is True and e["source_quality_rejected"] is True
            and e["failure_stage"] == "editorial-or-render"
            and e.get("author") not in fc.COMPETITOR_AUTHORS
            and e["source_url"] == e["asset_url"] == url and fc.platform_of(e["source"]) in ("weibo","bilibili")
            and e["production_rules_version"] == fc.PRODUCTION_RULES_VERSION
            and e["editorial_profile"] == fc.experiment.TREATMENT
            and not any(e.get(k) for k in ("uploading", "repair_bvid", "weekly_full_week",
                                         "source_check_retry_after", "rule_recovery_pending",
                                         "reprocessing_quality", "parts_total"))
            and not fc.processed_part_indices(e) and slug not in fc.REVIEW_PAUSED_SLUGS,
            f"{slug}: no longer eligible")
    proof, summary = e["failure_evidence"], e["production_failure_summary"]
    ctx = summary["source_context"]
    require(summary["slug"] == slug and summary["run_id"] == proof["run_id"] == run
            and summary["artifact_id"] == proof["artifact_id"] > 0
            and proof["name"] == "production-reject-" + slug and proof["retained"] is True
            and type(summary["accepted"]) is int and summary["accepted"] == 0
            and ctx["passed"] is True and ctx["source_url"] == url and ctx["source_sha256"] == digest
            and any(f["stage"] == "part-quality" and "封面生成" in f["reason"]
                    for f in summary["failures"]), f"{slug}: wrong failure evidence")
    require(not guard.check(url, slug, json.loads(Path('linyuan/bilibili_seeds.json').read_text())['seeds'], state), f"{slug}: source restricted")
    for other in fc._latest_dispatches(state):
        source = (other.get("production_failure_summary") or {}).get("source_context") or {}
        if other["slug"] != slug:
            require(url not in (other.get("source_url"), other.get("asset_url")) and digest not in
                    (other.get("source_sha256"), other.get("experiment_mother_sha256"),
                     source.get("source_sha256")), f"{slug}: related dispatch")
    for record in inventory["artifacts"] + [dict(v, slug=k) for k, v in state["published"].items()]:
        require(record["slug"] != slug and record.get("source_url") != url
                and not any(p.get("source_sha256") == digest or p.get("source_origin_url") == url
                            for p in record.get("parts") or []), f"{slug}: existing stock or receipt")
    require(any("封面生成" in a.get("reason","") and "现场封面" in a.get("reason","") for a in summary["failures"]), "no previous cover objection")
    return e


def check_old(r, entry):
    old = get(f"/actions/runs/{r['run']}")
    require(old["id"] == r["run"] and old["status"] == "completed" and old["conclusion"] == "failure"
            and old["display_title"] == "中文源出片 · " + r["slug"] and old["head_branch"] == "main"
            and old["path"] == ".github/workflows/" + fc.WF_PRODUCE
            and old["updated_at"] > time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(entry["ts"])),
            "original failed run mismatch")
    return old


def capacity(rows, launched):
    active = set(launched)
    for status in ("queued", "in_progress", "waiting", "pending", "requested"):
        page = get(f"{WORKFLOW}/runs?status={status}&per_page=100")
        require(page["total_count"] == len(page["workflow_runs"]), "incomplete active runs")
        for run in page["workflow_runs"]:
            active.add(run["id"])
            require(all(run["display_title"] != "中文源出片 · " + r["slug"] for r in rows),
                    "target already running")
    print("active",len(active),"pending",len(rows),"max",fc.MAX_ACTIVE_SOURCES,flush=True)
    require(len(active) + len(rows) <= fc.MAX_ACTIVE_SOURCES, "insufficient production capacity")


def resolve_empty_response(old, stamp):
    """Legacy 204. Accept only one newly created matching main dispatch."""
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp - 2))
    for delay in (1, 2, 4, 8, 12, 15):
        time.sleep(delay)
        page = get(f"{WORKFLOW}/runs?branch=main&event=workflow_dispatch&per_page=100")
        runs = page["workflow_runs"]
        require(page["total_count"] == len(runs) or
                (runs and runs[-1]["created_at"] < since), "incomplete run window")
        matches = [r for r in runs if r["display_title"] == old["display_title"]
                   and r["created_at"] >= since and r["id"] != old["id"]
                   and r["workflow_id"] == old["workflow_id"]]
        require(len(matches) <= 1, "ambiguous 204, never redispatch")
        if matches:
            return matches[0]["id"]
    raise RuntimeError("204 without a visible run, never redispatch")


def confirm(run_id, old, minimum):
    for delay in (0, 2, 4, 8, 12, 15):
        time.sleep(delay)
        try:
            new = get(f"/actions/runs/{run_id}")
        except HTTPError as exc:
            if exc.code != 404:
                raise
            continue
        if new.get("display_title") != old["display_title"]:
            continue
        require(new["id"] == run_id and new["workflow_id"] == old["workflow_id"]
                and new["event"] == "workflow_dispatch" and new["head_branch"] == "main"
                and new["created_at"] > old["updated_at"] and new["conclusion"] in (None, "success"),
                "new run mismatch or already failed")
        check_commit(minimum, new["head_sha"])
        return new
    raise RuntimeError("new run not visible, do not repeat POST")


def inventory_snapshot():
    data = json.loads(fc.gh("GET", f"/contents/{fc.SOURCE_INVENTORY_KEY}?ref=main", raw=True))
    require(isinstance(data["artifacts"], list) and 0 <= time.time() - data["updated_at"] < 10800
            and data["quality_gate_version"] == fc.QUALITY_GATE_VERSION
            and data["editorial_policy_version"] == fc.editorial.VERSION, "stale or incompatible inventory")
    return data


def launch(rows, minimum, apply):
    check_commit(minimum, get("/git/ref/heads/main")["object"]["sha"])
    state, inventory = fc.load_state(), inventory_snapshot()
    ready=fc.source_inventory(state,inventory)
    count=sum((ready.get("experiment_ready") or {}).values())
    require(ready.get("inventory_fresh") and count<14,"inventory stale or already full")
    print("FIELD_READY",count,flush=True)
    pending, originals = [], {}
    for r in rows:
        entry = validate(r, state, inventory)
        if entry is not None:
            originals[r["slug"]] = check_old(r, entry)
            pending.append(r)
    if not pending:
        return {"dispatched": 0}
    pending=pending[:14-count]
    capacity(pending, [])
    if not apply:
        return {"would_dispatch": [r["slug"] for r in pending]}
    launched = []
    for i, r in enumerate(pending):
        slug = r["slug"]
        if i:
            capacity(pending[i:], launched)
        state = fc.load_state()
        e = validate(r, state, inventory_snapshot())
        require(e is not None, "state changed")
        inputs = dict(source=r["url"], slug=slug, speaker="林园", occasion=e["title"][:30],
                      source_platform=fc.platform_of(e['source']), auto_publish="false", include_full="false",
                      output_layout=e.get('output_layout','auto'), editorial_profile=fc.experiment.TREATMENT, recovery_run_id=str(r["run"]))
        # Commit intent while still rejected. Never replay an ambiguous dispatch POST.
        intent = dict(origin=r["run"], launcher=os.environ["GITHUB_RUN_ID"], ts=int(time.time()))
        e[INTENT] = intent
        require(fc.save_state(state), "cannot persist intent")
        require(latest(fc.load_state())[slug].get(INTENT) == intent, "intent not visible")
        posted_at = int(time.time())
        try:
            response = fc.gh("POST", WORKFLOW + "/dispatches",
                             dict(ref="main", inputs=inputs, return_run_details=True), timeout=45)
        except HTTPError as exc:
            if exc.code in (400, 401, 403, 404, 422):
                del e[INTENT]
                require(fc.save_state(state), "could not clear rejected intent")
            raise
        run_id = response.get("workflow_run_id")
        if not response:
            run_id = resolve_empty_response(originals[slug], posted_at)
        print(json.dumps(dict(slug=slug, origin=r["run"], workflow_run_id=run_id)), flush=True)
        require(type(run_id) is int and run_id > 0 and run_id != r["run"], "unknown POST outcome")
        new = confirm(run_id, originals[slug], minimum)
        current = fc.load_state()
        target = latest(current)[slug]
        require(target == e and slug not in current["published"], "target changed after POST")
        del target[INTENT]
        # Status collection associates runs with the dispatch timestamp. Never
        # use the later confirmation/save time, even when the runner clock leads.
        created = calendar.timegm(time.strptime(new["created_at"], "%Y-%m-%dT%H:%M:%SZ"))
        require(created >= posted_at - 2, "stale run receipt")
        stamp = min(posted_at, created)
        target.setdefault("automatic_rule_recoveries", {})[RULE] = dict(
            run_id=r["run"], reason=e["last_error"], ts=stamp, dispatch_run_id=run_id,
            head_sha=new["head_sha"], launcher=intent["launcher"])
        target.update(failed=False, source_quality_rejected=False, source_check_exhausted=False,
                      recovery_origin_run_id=r["run"], source_check_run_id=r["run"], ts=stamp,
                      source_check_attempts=int(e.get("source_check_attempts") or 0) + 1)
        require(fc.save_state(current), f"reconcile {slug} run {run_id}, never redispatch")
        saved = latest(fc.load_state())[slug]
        require(saved == target, f"verify receipt {slug} run {run_id}")
        print("STORY31",slug,run_id,flush=True)
        launched.append(run_id)
    return {"dispatched": len(launched), "run_ids": launched}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", default="inputs.json")
    parser.add_argument("--min-sha", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    require(re.fullmatch("[a-f0-9]{40}", args.min_sha), "full minimum commit required")
    rows = manifest(args.inputs)
    ref = os.getenv("GITHUB_REF", "")
    require(os.getenv("GITHUB_REPOSITORY") == fc.REPO and
            (ref == "refs/heads/main" or re.fullmatch(r"refs/heads/lab/readback-1227-[A-Za-z0-9._-]+", ref))
            and os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("GITHUB_RUN_ID", "").isdigit()
            and fc.TOKEN, "approved Actions context and GITHUB_TOKEN required")
    def action():
        return launch(rows, args.min_sha, args.apply)
    for _ in range(36):
        row = latest(fc.load_state())[rows[0]['slug']]
        if row.get("failed") and (row.get('failure_evidence') or {}).get('run_id')==rows[0]['run']:
            break
        time.sleep(12)
    else:
        raise RuntimeError("scheduler has not reconciled the prior rejection")
    for n in range(36):
        try:
            capacity(rows, [])
            result = fc.run_with_lease("dispatch", action) if args.apply else action()
        except RuntimeError as exc:
            if str(exc) != "insufficient production capacity" or n==35:raise
            print("Normal production full. Waiting without a lease.",flush=True)
            time.sleep(40)
            continue
        if not result.get("admission_busy"):break
        if n==35:raise RuntimeError('shared pipeline lease busy')
        print("Lease occupied. Waiting.",flush=True)
        time.sleep(15)
    print(json.dumps(result), flush=True)
    require(not result.get("admission_busy"), "shared pipeline lease busy")


if __name__ == "__main__":
    main()
