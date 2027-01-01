"""A late or overlapping trigger must not become a second uploader."""
from datetime import datetime
from pathlib import Path
import sys
import json
import time

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "linyuan"))
import publish_clock as publisher
import slot_wake as wake


def stamp(h, m=0):
    return datetime(2026, 12, 31, h, m, tzinfo=wake.CST).timestamp()


class Trial:
    def __init__(self, h, m=0, hours=()):
        self.now = stamp(h, m)
        self.updated = self.now - 1800
        self.hours = hours
        self.posts = []
        self.busy = False
        self.inventory_runs = []

    def sleep(self, seconds):
        self.now += seconds

    def api(self, method, path, body=None, **options):
        if method == "POST":
            self.posts.append((self.now, path, body))
            return {}
        assert method == "GET"
        if "fc_state.json" in path:
            assert options["raw"] and path.endswith("?ref=main")
            return dict(daily_publish=dict(date="2026-12-31", published_hours=list(self.hours)))
        if "source_inventory.json" in path:
            return dict(updated_at=self.updated)
        if path.startswith(wake.REFRESH):
            return dict(workflow_runs=self.inventory_runs)
        assert publisher.WORKFLOW in path
        row = dict(path=".github/workflows/" + publisher.WORKFLOW, head_branch="main",
                   head_repository=dict(full_name=publisher.REPO), status="in_progress")
        return dict(workflow_runs=[row] if self.busy else [])

    def run(self, **opts):
        return wake.wake(self.api, lambda: self.now, self.sleep, **opts)


@pytest.mark.parametrize("hour", wake.HOURS)
def test_early_independent_clock_waits_for_slot(hour):
    r = Trial(hour - 1, 44, [h for h in wake.HOURS if h < hour])
    r.run()
    assert r.posts == [(stamp(hour), f"/actions/workflows/{publisher.WORKFLOW}/dispatches",
                        {"ref": "main", "inputs": {"preview": "false"}})]


def test_waking_early_never_assumes_a_missing_receipt():
    r = Trial(9, 44)
    def wait(seconds):
        r.now += seconds
        if r.now >= stamp(10):
            r.hours = [10]
    r.sleep = wait
    r.run()
    assert not r.posts


@pytest.mark.parametrize("hour,minute,hours", [(0, 1, []), (9, 34, []), (10, 31, [10]),
        (12, 55, [10]), (16, 10, [10, 14, 16]), (23, 2, wake.HOURS)])
def test_idle(hour, minute, hours):
    r = Trial(hour, minute, hours)
    r.run()
    assert not r.posts and r.now == stamp(hour, minute)


def test_late_missing_does_not_expire_or_delay_until_next_slot():
    r = Trial(13, 29)
    r.run()
    assert len(r.posts) == 1 and r.posts[0][0] == stamp(13, 29)


def test_busy_at_boundary_once_or_still_busy():
    r = Trial(10)
    r.busy = True
    r.run()
    assert not r.posts and r.now == stamp(10) + 90
    r.sleep = lambda _: setattr(r, "busy", False)
    r.run()
    assert len(r.posts) == 1


def test_existing_publisher_finishes_during_recheck():
    r = Trial(10)
    r.busy = True
    def done(_):
        r.busy = False
        r.hours = [10]
    r.sleep = done
    r.run()
    assert not r.posts


def test_ambiguous_dispatch_never_repeated():
    r = Trial(10)
    def interrupted(*args, **kwargs):
        result = Trial.api(r, *args, **kwargs)
        if args[0] == "POST":
            raise TimeoutError()
        return result
    r.api = interrupted
    with pytest.raises(TimeoutError):
        r.run()
    assert len(r.posts) == 1


def test_wake_on_stale_stock_requests_inventory_only():
    r = Trial(10)
    r.updated -= wake.FRESH_SECONDS
    r.run()
    assert r.posts == [(stamp(10), wake.REFRESH + "/dispatches", {"ref": "main"})]
    r.posts.clear()
    r.run(from_inventory=True)
    assert not r.posts
    for status in ("in_progress", "completed"):
        r.inventory_runs = [dict(status=status, created_at="2026-12-31T01:55:00Z")]
        r.run()
        assert not r.posts


def test_expiring_before_slot_refreshes_then_checks_live_stock():
    r = Trial(9, 44)
    r.updated = stamp(7)
    def wait(seconds):
        r.now += seconds
        r.updated = r.now
    r.sleep = wait
    r.run()
    assert len(r.posts) == 2
    assert r.posts[0][1] == wake.REFRESH + "/dispatches"
    assert r.posts[1][0] == stamp(10) and publisher.WORKFLOW in r.posts[1][1]


def test_disabled_is_noop(monkeypatch):
    monkeypatch.setattr(wake.fc_cost_policy, "RUNNER_PUBLISH_ENABLED", False)
    r = Trial(10)
    assert r.run()["reason"] == "clock_disabled" and not r.posts


def config(name):
    return yaml.safe_load((ROOT / ".github" / "workflows" / (name + ".yml")).read_text())


def test_only_trusted_main_clocks_with_no_account_access():
    w = config("slot-wake")
    assert "workflow_call" in w[True]
    assert w["permissions"] == {"contents": "read", "actions": "write"}
    assert w["concurrency"]["cancel-in-progress"] is False
    job = w["jobs"]["clock"]
    assert job["timeout-minutes"] * 60 > wake.LEAD + 180
    assert "head_repository.full_name == github.repository" in job["if"]
    assert "secrets." not in str(job) and job["steps"][0]["with"]["ref"] == "main"
    clock = config("private-clock")["jobs"]
    assert clock["public-slot"]["uses"] == "./.github/workflows/slot-wake.yml"
    assert "!github.event.repository.private" in clock["public-slot"]["if"]
    assert clock["request"]["if"].startswith("github.event.repository.private &&")


def test_readback_pending_then_public_is_read_only(tmp_path, monkeypatch):
    import bili_archive_status
    workflow = config("slot-receipt-read")
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["verify"]
    assert "head_repository.full_name == github.repository" in job["if"]
    assert "github.event.repository.private" not in job["if"]
    src = job["steps"][-1]["run"].split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    monkeypatch.chdir(tmp_path)
    p = Path("linyuan/.automation/fc_state.json")
    p.parent.mkdir(parents=True)
    part = dict(bvid="BVtest", ts=int(time.time()) - 20, status="published")
    p.write_text(json.dumps(dict(published=dict(x=dict(parts=[part])))))
    monkeypatch.setenv("BILIBILI_COOKIES", "test")
    monkeypatch.setattr(time, "sleep", lambda _: None)
    reads = []
    def status(targets, *args, **kw):
        reads.append(targets)
        ok = len(reads) == 2
        return dict(owner_verified=True, videos=[dict(bvid="BVtest", public=ok, state_desc=str(ok))])
    monkeypatch.setattr(bili_archive_status, "archive_status", status)
    exec(src, {})
    assert reads == [["BVtest"], ["BVtest"]]


@pytest.mark.parametrize("mode", ["wrong_id", "owner_mismatch", "still_pending", "read_error"])
def test_unverified_receipts_never_pass(monkeypatch, mode):
    import slot_visibility
    reads = []
    def status(ids, *args, **kwargs):
        reads.append(ids)
        if mode == "read_error":
            raise TimeoutError()
        vid = "other" if mode == "wrong_id" else ids[0]
        return dict(owner_verified=mode != "owner_mismatch",
                    videos=[dict(bvid=vid, public=mode != "still_pending")])
    monkeypatch.setattr(slot_visibility.bili_archive_status, "archive_status", status)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    result = slot_visibility.confirm(["BVsaved"], "test", "test")
    assert result["visibility_pending"] and reads == [["BVsaved"]] * 4


def test_dispatch_inline_retry_never_reenters_publisher(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "linyuan" / "fc"))
    monkeypatch.setenv("LINYUAN_PUBLISH_BACKEND", "ci-preferred")
    import publish_on_runner as runner
    import bili_archive_status
    events = []
    state = dict(published={})
    def upload(event):
        events.append("upload")
        state["published"]["x"] = dict(parts=[dict(status="published", bvid="BVsaved")])
        return dict(published=1)
    def leased(kind, action):
        result = action()
        events.append("unlocked")
        return result
    def status(ids, *args, **kwargs):
        assert ids == ["BVsaved"]
        events.append("read")
        return dict(owner_verified=True, videos=[dict(bvid=ids[0], public=events.count("read") == 2)])
    monkeypatch.setattr(runner.fc, "load_state", lambda: state)
    monkeypatch.setattr(runner.fc, "run_with_lease", leased)
    monkeypatch.setattr(runner.fc, "catchup_deficit", lambda s: not s["published"])
    monkeypatch.setattr(runner.fc, "publish_catchup", upload)
    monkeypatch.setattr(runner.fc, "flush_logs", lambda: None)
    monkeypatch.setattr(bili_archive_status, "archive_status", status)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    result = runner.run(backend="ci-preferred")
    assert result["published"] == 1 and result["visibility_pending"] is False
    assert result["visibility_checks"] == 2
    assert events == ["upload", "unlocked", "read", "read"]


@pytest.mark.parametrize("hour,posted,missing", [
    (9, [], []), (10, [], [10]), (14, [10], [14]),
    (16, [10, 16], [14]), (21, [10, 14, 16, 21], [])])
def test_gap_uses_real_receipts_even_on_a_partial_success(monkeypatch, hour, posted, missing):
    monkeypatch.syspath_prepend(str(ROOT / "linyuan" / "fc"))
    import index as fc
    state = dict(daily_publish=dict(date="2026-12-31", count=len(posted), published_hours=posted))
    monkeypatch.setattr(fc,"load_state",lambda:state)
    r = Trial(hour)
    result = dict(published=len(posted), new_bvids=["BV"] if posted else [],
                  attempts=[{"verified_stock_empty": 1}])
    gap = wake.publication_gap(fc, result, gh=r.api, clock=lambda:r.now)
    if not missing:
        assert gap is None and not r.posts
    else:
        assert gap["missing_slots"] == [f"2026-12-31 {h}" for h in missing]
        assert r.posts == [(r.now, wake.REFRESH + "/dispatches", {"ref":"main"})]


@pytest.mark.parametrize("mode", ["already_active","recent","ambiguous","pending","visibility","uploading","preview","quota"])
def test_gap_never_reposts_or_loops(monkeypatch, mode):
    monkeypatch.syspath_prepend(str(ROOT / "linyuan" / "fc"))
    import index as fc
    state = dict(dispatched=[dict(slug="source",uploading=mode=="uploading")])
    if mode=="quota":
        state["daily_publish"]=dict(date="2026-12-31", count=4, published_hours=[])
    monkeypatch.setattr(fc,"load_state",lambda:state)
    r = Trial(10)
    if mode=="already_active":
        r.inventory_runs=[{"status":"queued"}]
    if mode=="recent":
        r.inventory_runs=[dict(status="completed",created_at="2026-12-31T01:05:00Z",
                                updated_at="2026-12-31T01:58:00Z")]
    def api(*args, **opts):
        data = r.api(*args, **opts)
        if args[0]=="POST":
            raise TimeoutError()
        return data
    result = dict(published=0, preview=mode=="preview", visibility_pending=mode=="visibility",
                  attempts=[dict(upload_reconciliation_pending=mode=="pending")])
    gap = wake.publication_gap(fc, result, gh=api, clock=lambda:r.now)
    if mode == "ambiguous":
        assert gap["recovery"]=="request_unconfirmed" and len(r.posts)==1
    else:
        assert not r.posts
    assert (gap is None)==(mode in ("preview","visibility"))


def test_real_publisher_records_alert_before_failing():
    step = next(s for s in config("linyuan-publish-runner")["jobs"]["publish"]["steps"]
                if "publication_gap" in s.get("run",""))
    body = step["run"]
    assert body.index("publication_gap(fc,result)") < body.index(".write_text(") < body.index("::error::")
    assert "not preview and not canary" in body
    compile(body.split("<<'PY'\n")[1].rsplit("\nPY",1)[0], "publisher", "exec")


def test_failed_scheduled_check_has_one_immediate_recovery():
    r = Trial(10, 11)
    failed = dict(status="completed",event="schedule",conclusion="failure",
                  created_at="2026-12-31T02:07:00Z", updated_at="2026-12-31T02:09:00Z")
    r.inventory_runs = [failed]
    assert wake.request_inventory(r.api,r.now,on_gap=True) == "inventory_requested"
    r.inventory_runs.insert(0,dict(failed,event="workflow_dispatch"))
    assert wake.request_inventory(r.api,r.now,on_gap=True) == "inventory_recent"
    assert r.posts == [(r.now, wake.REFRESH + "/dispatches", {"ref":"main"})]


@pytest.mark.parametrize("hour", wake.HOURS)
def test_early_stock_check_only_if_not_valid_through_slot(hour):
    r = Trial(hour - 1, 8, [h for h in wake.HOURS if h < hour])
    start = r.now
    r.run()
    assert not r.posts
    r.updated = stamp(hour - 3, 5)
    r.run(from_inventory=True)
    assert not r.posts
    r.run()
    assert r.now == start
    assert r.posts == [(start, wake.REFRESH + "/dispatches", {"ref": "main"})]
    r.inventory_runs = [dict(status="queued")]
    r.run()
    assert len(r.posts) == 1


def test_early_stock_check_does_not_compete_with_previous_missing_slot():
    r = Trial(15, 8, [10])
    r.updated = stamp(13)
    r.run()
    assert len(r.posts) == 1 and publisher.WORKFLOW in r.posts[0][1]
    r = Trial(18, 59, [10, 14, 16])
    r.updated = stamp(16)
    r.run()
    assert not r.posts
