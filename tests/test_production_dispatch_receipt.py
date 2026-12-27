"""A failed receipt write must never replay an accepted production request."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from test_linyuan_experiment_duration_probe import F, candidate, dispatch_env


@pytest.mark.parametrize("outcome", ["persisted", "repaired", "unavailable", "newer"])
def test_dispatch_receipt_failure_does_not_enqueue_another_post(dispatch_env, monkeypatch, outcome):
    state, candidates, posts, _ = dispatch_env
    candidates.extend([candidate(1), candidate(2)])
    events = []
    writes = []
    remote = deepcopy(state)

    def save(st):
        writes.append(deepcopy(st))
        if outcome == "persisted":
            remote.update(deepcopy(st))
            raise TimeoutError()
        if outcome == "newer":
            remote.update(deepcopy(st))
            remote["dispatched"][-1]["ts"] += 1
        return outcome == "repaired" and len(writes) == 2

    def load():
        if not writes:
            return state
        if outcome == "unavailable":
            raise TimeoutError()
        return deepcopy(remote)

    monkeypatch.setattr(F, "save_state", save)
    monkeypatch.setattr(F, "load_state", load)
    monkeypatch.setattr(F, "log_event", lambda kind, *args: events.append(kind))
    stopped = outcome in ("unavailable", "newer")
    result = F._dispatch_admitted(dict(execution_backend="github", _refill_count=2 if stopped else 1))
    assert len(posts) == 1 and not state["pending_retry"]
    assert len(writes) == (1 if outcome in ("persisted", "newer") else 2)
    if stopped:
        assert result == dict(dispatched=0, production_receipt_unconfirmed=1, slug=posts[0]["slug"])
        assert "dispatch_ok" not in events and "state_lost" in events
    else:
        assert result["dispatched"] == 1 and events.count("dispatch_ok") == 1


@pytest.mark.parametrize("second", [True, False])
def test_quality_retry_rewrites_only_receipt_and_preserves_prior_stock(dispatch_env, monkeypatch, second):
    state, _, posts, _ = dispatch_env
    row = dict(slug="reserve", source_url="https://example.org/interview", ts=1,
               parts_total=3, published_parts=1, processed_part_indices=[2])
    state["dispatched"].append(row)
    remote = deepcopy(state)
    save = Mock(side_effect=[False, second])
    events = []
    monkeypatch.setattr(F, "load_state", lambda: deepcopy(remote))
    monkeypatch.setattr(F, "save_state", save)
    monkeypatch.setattr(F, "publisher_code_is_current", lambda: True)
    monkeypatch.setattr(F, "log_event", lambda kind, *args: events.append(kind))
    if second:
        assert F._request_quality_reprocess(state, row, "reserve", "audit")
        assert events == ["quality"]
    else:
        with pytest.raises(F.ProductionReceiptUnconfirmed, match="reserve"):
            F._request_quality_reprocess(state, row, "reserve", "audit")
        assert events == ["state_lost"]
    assert save.call_count == 2 and len(posts) == 1 and row["quality_retries"] == 1
    assert F.processed_part_indices(row) == {0, 2}
    assert F._has_unpublished_part(row, state) and not row.get("failed")


def test_stale_retry_counter_does_not_confirm_same_second_attempt(monkeypatch):
    row = dict(slug="sample", ts=10, quality_retries=2, source_url="https://example.org/mother")
    state = dict(dispatched=[row])
    monkeypatch.setattr(F, "load_state", lambda: dict(dispatched=[dict(row, quality_retries=1)]))
    monkeypatch.setattr(F, "save_state", lambda _: False)
    monkeypatch.setattr(F, "log_event", lambda *args: None)
    with pytest.raises(F.ProductionReceiptUnconfirmed):
        F._save_production_receipt(state, row)


def test_quality_failure_stops_admission_before_new_candidate(dispatch_env, monkeypatch):
    state, candidates, posts, _ = dispatch_env
    candidates.append(candidate(2))
    entry = dict(slug="old", ts=1, source_url="https://example.org/interview")
    state["dispatched"].append(entry)
    remote = deepcopy(state)
    monkeypatch.setattr(F, "load_state", Mock(side_effect=[state, remote, remote]))
    monkeypatch.setattr(F, "save_state", lambda _: False)
    monkeypatch.setattr(F, "publisher_code_is_current", lambda: True)
    monkeypatch.setattr(F, "obsolete_review_candidates", lambda *a: [(entry, dict(artifact_id=123))])
    result = F._dispatch_admitted(dict(execution_backend="github"))
    assert result == dict(dispatched=0, production_receipt_unconfirmed=1, slug="old")
    assert [post["slug"] for post in posts] == ["old"]


@pytest.mark.parametrize("saved_id", [101,102,None])
def test_acknowledged_run_id_is_confirmed_without_rewriting_success(monkeypatch,saved_id):
    entry=dict(slug='archived',ts=513,production_dispatch_run_id=100)
    st=dict(dispatched=[entry])
    write=Mock(return_value=True)
    monkeypatch.setattr(F,'save_state',write)
    monkeypatch.setattr(F,'log_event',lambda *_:None)
    monkeypatch.setattr(F,'load_state',lambda:dict(dispatched=[dict(entry,production_dispatch_run_id=saved_id)]))
    if saved_id==101:
        F._save_production_receipt(st,entry,dict(workflow_run_id=101))
    else:
        with pytest.raises(F.ProductionReceiptUnconfirmed):
            F._save_production_receipt(st,entry,dict(workflow_run_id=101))
    assert entry['production_dispatch_run_id']==101
    write.assert_called_once_with(st)


def test_old_empty_ack_does_not_reuse_another_run_id(monkeypatch):
    entry=dict(slug='archived',ts=513,production_dispatch_run_id=100)
    st=dict(dispatched=[entry])
    monkeypatch.setattr(F,'save_state',lambda _:True)
    F._save_production_receipt(st,entry,{})
    assert 'production_dispatch_run_id' not in entry
