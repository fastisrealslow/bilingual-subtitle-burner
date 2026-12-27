"""Run the real publish handler against a detached, in-memory remote ledger."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "linyuan/fc"), str(ROOT / "linyuan")]
import index as fc
import activity_topics
import navigation_plan

BV = "BV1234567890"
SHA = hashlib.sha256(b"video").hexdigest()
SLOT = "2026-11-16 10"


@pytest.fixture
def run(monkeypatch, tmp_path):
    now = fc.publication_slot_time(SLOT) + 30
    entry = dict(slug="sample", ts=now-100, source_url="https://example.org/film")
    part = dict(title="林园：公司经营情况", render_mode="direct", duration_sec=100,
                resolution=dict(width=720, height=1280), fingerprints=dict(sha256=SHA),
                source_sha256="a"*64, segments=[[0, 100]], status="verified", index=0, sha256=SHA)
    ctx = SimpleNamespace(remote=dict(dispatched=[entry], published={}), trace=[], parts=[part],
                          event=dict(batch_slug="sample", artifact_id=123), save_result=True,
                          read=lambda x: x, delete_error=False)

    def load():
        state = fc.StateSnapshot(deepcopy(ctx.remote))
        if state["published"]:
            ctx.trace.append("read")
            return ctx.read(state)
        return state

    def save(state):
        if state["published"]:
            ctx.trace.append("save")
            if isinstance(ctx.save_result, Exception):
                raise ctx.save_result
            if ctx.save_result is False:
                return False
        ctx.remote = json.loads(json.dumps(state))
        state.baseline = deepcopy(dict(state))
        return ctx.save_result if state["published"] else True

    def gh(method, path, **kwargs):
        if method == "GET" and path.startswith("/actions/workflows/"):
            return {"workflow_runs": []}
        if path == "/actions/artifacts/123":
            if method == "DELETE":
                ctx.trace.append("delete")
                if ctx.delete_error:
                    raise TimeoutError()
            return dict(name="deliver-sample")
        assert method == "GET" and fc.SOURCE_INVENTORY_KEY in path
        return json.dumps(dict(artifacts=[dict(slug="sample", artifact_id=123, parts=ctx.parts)]))

    def download(aid, index, directory):
        (directory / "final.mp4").write_bytes(b"video")
        (directory / "meta.json").write_text(json.dumps(ctx.parts))
        return True

    def upload(*args, **kwargs):
        ctx.trace.append("upload")
        return SimpleNamespace(returncode=0, stdout=BV, stderr="")

    monkeypatch.setattr(fc.time, "time", lambda: now)
    monkeypatch.setattr(fc.time, "sleep", lambda _: None)
    monkeypatch.setattr(fc.tempfile, "mkdtemp", lambda: str(tmp_path / "delivery"))
    monkeypatch.setattr(fc, "COOKIES_JSON", "{}")
    monkeypatch.setattr(fc, "load_state", load)
    monkeypatch.setattr(fc, "save_state", save)
    monkeypatch.setattr(fc, "gh", gh)
    monkeypatch.setattr(fc, "download_inventory_part", download)
    monkeypatch.setattr(fc, "source_inventory", lambda *a: dict(inventory_fresh=True))
    monkeypatch.setattr(fc, "_collect_source_rejections", lambda _: 0)
    monkeypatch.setattr(fc, "mp4_duration", lambda _: 100)
    monkeypatch.setattr(fc, "log_event", lambda kind, *a: ctx.trace.append(kind))
    monkeypatch.setattr(fc, "refresh_after_experiment_publication", lambda *a: ctx.trace.append("refresh"))
    for name in ("artifact_quality_error", "artifact_subtitle_error", "artifact_cover_error",
                 "bili_find_duplicate", "inventory_publication_error"):
        monkeypatch.setattr(fc, name, lambda *a: None)
    for name in ("metadata_error", "source_reuse_error", "subtitle_files_text"):
        monkeypatch.setattr(fc.editorial, name, lambda *a: None)
    monkeypatch.setattr(fc.editorial, "publication_tags", lambda *a, **kw: ["林园"])
    monkeypatch.setattr(activity_topics, "select_topic", lambda *a, **kw: None)
    monkeypatch.setattr(navigation_plan, "for_upload", lambda *a: ("", dict(theme="", marks=[], targets=[])))
    monkeypatch.delenv("LINYUAN_PUBLISH_BACKEND", raising=False)
    monkeypatch.setitem(sys.modules, "biliup", SimpleNamespace(__file__="fake"))
    monkeypatch.setattr(fc.subprocess, "run", upload)
    return ctx


@pytest.mark.parametrize("result", [True, None])
def test_manual_receipt_read_before_cleanup(run, result):
    run.save_result = result
    assert fc.publish_handler(run.event) == {"published": 1}
    assert run.trace == ["upload", "save", "read", "delete", "refresh", "publish_ok"]
    receipt = run.remote["published"]["sample"]["parts"][0]
    assert receipt["bvid"] == BV and "scheduled_slot" not in receipt


@pytest.mark.parametrize("failure", [False, TimeoutError()])
def test_final_write_failure_keeps_original_intent_and_blocks_repeat(run, failure):
    run.save_result = failure
    assert fc.publish_handler(run.event) == dict(published=0, upload_receipt_not_saved=1,
                                                  slug="sample", bvid=BV)
    assert run.remote["dispatched"][0]["uploading"]
    assert not run.remote["published"]
    assert fc.publish_handler(run.event)["upload_reconciliation_pending"] == 1
    assert run.trace == ["upload", "save"]


def test_later_authenticated_reconciliation_restores_timer_receipt_once(run):
    run.save_result = False
    assert fc.publish_handler()["upload_receipt_not_saved"] == 1
    run.save_result = True
    started = run.remote["dispatched"][0]["uploading_ts"]

    def lookup(title):
        return dict(verification_origin="authenticated-creator-read", api_code=0,
                    owner_verified=True, scan_complete=True, owner_mid=fc.OWNER_MID,
                    videos=[dict(mid=fc.OWNER_MID, title=title, bvid=BV, ctime=started,
                                 duration=100, public=True)])

    recovery = fc.upload_recovery.reconcile(fc, fc.load_state(), lookup=lookup,
                                            now=started + fc.upload_recovery.LEASE_SECONDS + 1)
    assert recovery["recovered"] == 1
    receipt, = run.remote["published"]["sample"]["parts"]
    assert (receipt["scheduled_slot"], receipt["bvid"], receipt["fingerprints"]["sha256"]) == (SLOT, BV, SHA)
    assert fc.publish_handler()["slot_already_published"] == 1
    assert run.trace.count("upload") == 1 and "delete" not in run.trace


def test_partial_batch_and_delayed_read(run):
    run.parts.append(dict(run.parts[0], index=1))
    run.read = lambda state: {} if run.trace.count("read") == 1 else state
    assert fc.publish_handler(run.event) == {"published": 1}
    assert run.trace == ["upload", "save", "read", "read", "refresh", "publish_ok"]


def test_timer_uses_scheduled_slot_without_makeup(run):
    assert fc.publish_handler() == {"published": 1}
    receipt = run.remote["published"]["sample"]["parts"][0]
    assert receipt["scheduled_slot"] == SLOT and "makeup_slot" not in receipt
    assert run.remote["daily_publish"]["published_hours"] == [10]
    assert fc.publish_handler() == {"published": 0, "slot_already_published": 1}
    assert run.trace.count("upload") == 1


def test_none_save_result_needs_independent_confirmation(run):
    run.save_result = None
    run.read = lambda state: {}
    assert fc.publish_handler(run.event)["upload_receipt_unconfirmed"] == 1
    assert run.trace == ["upload", "save", "read", "read", "read"]


@pytest.mark.parametrize("identity", [{}, {"sha256":"e"*64}])
def test_missing_or_mismatched_video_identity_stops_before_upload(run, identity):
    run.parts[0]["fingerprints"] = identity
    assert fc.publish_handler(run.event)["upload_receipt_invalid"] == 1
    assert not run.remote["dispatched"][0].get("uploading")
    assert run.trace == []


def test_readback_cannot_authorize_deletion_of_another_artifact(run):
    def read(state):
        state["dispatched"][0]["upload_artifact_id"] = 456
        return state

    run.read = read
    assert fc.publish_handler(run.event) == {"published": 1}
    assert "delete" not in run.trace


def test_delete_failure_after_confirmation_is_nonfatal(run):
    run.delete_error = True
    assert fc.publish_handler(run.event) == {"published": 1}
    assert run.trace[-3:] == ["delete", "refresh", "publish_ok"]


@pytest.mark.parametrize("missing", ["bvid", "fingerprints", "part_index", "scheduled_slot",
                                    "makeup_slot", "makeup_receipts", "daily_publish", "dispatched",
                                    "unavailable", None])
def test_makeup_requires_complete_matching_receipt(run, missing):
    run.event.update(makeup_slot=SLOT, expected_sha256=SHA, batch_remaining=1,
                     title=run.parts[0]["title"], source_url=run.remote["dispatched"][0]["source_url"])

    def read(state):
        if missing == "unavailable":
            raise TimeoutError()
        if missing:
            if missing in state:
                del state[missing]
            else:
                del state["published"]["sample"]["parts"][0][missing]
        return state

    run.read = read
    result = fc.publish_handler(run.event)
    if missing:
        assert result == dict(published=0, upload_receipt_unconfirmed=1, slug="sample", bvid=BV)
        assert run.trace == ["upload", "save", "read", "read", "read"]
    else:
        assert result == {"published": 1}
        assert run.trace == ["upload", "save", "read", "delete", "refresh", "publish_ok"]
