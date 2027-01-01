"""Wake only the existing publisher. Its live lock, upload reconciliation and gates decide."""
from datetime import datetime, timedelta, timezone
import json
import os
import subprocess
import time

import fc_cost_policy
from private_slot_check import idle
from publish_clock import REPO, request

CST = timezone(timedelta(hours=8))
HOURS = (10, 14, 16, 21)
LEAD = 25 * 60
PREFLIGHT = 2 * 3600
FRESH_SECONDS = 3 * 3600
INVENTORY = "linyuan-source-inventory.yml"
REFRESH = f"/actions/workflows/{INVENTORY}"


def api(method, path, body=None, *, timeout=40, raw=False):
    args = ["gh", "api", "repos/" + REPO + path, "--method", method]
    if raw:
        args.extend(["-H", "Accept: application/vnd.github.raw+json"])
    if body is not None:
        args.extend(["--input", "-"])
    data = subprocess.check_output(args, input=json.dumps(body).encode() if body is not None else None,
                                   timeout=timeout)
    return json.loads(data) if data else {}


def snapshot(gh, name):
    return gh("GET", f"/contents/linyuan/.automation/{name}.json?ref=main", raw=True)


def ensure_inventory(gh, now, target, *, from_inventory=False):
    """Refresh before expiry, without recursively requesting our own upstream."""
    updated = int(snapshot(gh, "source_inventory").get("updated_at") or 0)
    fresh = now - updated < FRESH_SECONDS
    if target + 600 - updated < FRESH_SECONDS:
        return True
    if not from_inventory:
        request_inventory(gh, now)
    return fresh


def request_inventory(gh, now, *, on_gap=False):
    """Do not bounce a missing slot between the inventory and publisher jobs."""
    rows = gh("GET", REFRESH + "/runs?branch=main&per_page=10")["workflow_runs"]
    if any(row["status"] != "completed" for row in rows):
        return "inventory_active"
    latest = rows[0] if rows else {}
    # After a failed scheduled check a single recovery can run immediately.
    # Its own dispatch, even on failure, observes the normal cooldown.
    retry_failed = (on_gap and latest.get("conclusion") == "failure"
                    and latest.get("event") == "schedule")
    for row in rows:
        if retry_failed and row.get("event") != "workflow_dispatch":
            continue
        stamp = row.get("updated_at") or row["created_at"]
        if datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() > now - 900:
            return "inventory_recent"
    gh("POST", REFRESH + "/dispatches", {"ref": "main"})
    return "inventory_requested"


def publication_gap(fc, result, *, gh=api, clock=time.time):
    """After releasing the lease, verify all due slots, including partial batches.

    Only the ordinary inventory verifier may be requested here. The next
    publisher still reconciles pending uploads and checks the original gates.
    """
    if result.get("preview") or result.get("visibility_pending"):
        return None
    current = fc.load_state()
    now = clock()
    missing = fc.due_publication_slots(current, now)
    if not missing:
        return None
    alert = {"missing_slots": missing}
    last = (result.get("attempts") or [{}])[-1]
    if (any(e.get("uploading") for e in fc._latest_dispatches(current))
            or last.get("upload_reconciliation_not_saved") or last.get("upload_reconciliation_pending")
            or (result.get("published") and not result.get("new_bvids"))):
        return dict(alert, reason="upload_receipt_pending")
    if not fc.catchup_deficit(current, now):
        return dict(alert, reason="quota_or_receipt_guard")
    if last.get("verified_stock_empty") or last.get("no_verified_content_for_due_slots"):
        alert["reason"] = "no_verified_content"
    else:
        alert["reason"] = "publication_incomplete"
    try:
        alert["recovery"] = request_inventory(gh, now, on_gap=True)
    except Exception as exc:
        # A timeout may mean the invocation succeeded. Do not repeat the POST.
        alert.update(recovery="request_unconfirmed", error_type=type(exc).__name__)
    return alert


def check_due(gh, clock, sleep, from_inventory):
    """One recheck only if a different publisher was already working at the bell."""
    for attempt in range(2):
        now = datetime.fromtimestamp(clock(), CST)
        if now.hour < HOURS[0] or idle(now, snapshot(gh, "fc_state").get("daily_publish") or {}):
            return {"reason": "slots_already_recorded"}
        if not ensure_inventory(gh, clock(), now.timestamp(), from_inventory=from_inventory):
            return {"reason": "awaiting_verified_inventory"}
        result = request(gh)
        if attempt or result.get("reason") != "publisher_already_active":
            return result
        # A run launched just before the hour can finish with no_due_slot.
        # request() made no POST. Both the ledger and the active queue are read again.
        sleep(90)


def wake(gh, clock=time.time, sleep=time.sleep, *, from_inventory=False):
    if not (fc_cost_policy.CI_CLOCK_ENABLED and fc_cost_policy.RUNNER_PUBLISH_ENABLED):
        return {"reason": "clock_disabled"}
    now = datetime.fromtimestamp(clock(), CST)
    slots = [now.replace(hour=h, minute=0, second=0, microsecond=0) for h in HOURS]
    imminent = next((s for s in slots if 0 < (s - now).total_seconds() <= LEAD), None)
    results = []
    if now >= slots[0]:
        results.append(check_due(gh, clock, sleep, from_inventory))
    # Use the earlier clock (including the 52-minute tick) to start long
    # inventory audits. Never wait, publish early, or recurse from an audit.
    if (not from_inventory and not imminent
            and (not results or results[0].get("reason") == "slots_already_recorded")):
        upcoming = next((s for s in slots if LEAD < (s - now).total_seconds() <= PREFLIGHT), None)
        if upcoming:
            ensure_inventory(gh, clock(), upcoming.timestamp())
    if now < slots[0] and not imminent:
        return {"reason": "before_first_slot"}
    if imminent:
        target = imminent.timestamp()
        ensure_inventory(gh, clock(), target, from_inventory=from_inventory)
        # No video credentials, publication lease or file transfer while waiting.
        while (remaining := target - clock()) > 0:
            sleep(min(30, remaining))
        current = datetime.fromtimestamp(clock(), CST)
        if current.date() != now.date() or current < imminent:
            return {"reason": "clock_changed", "checks": results}
        results.append(check_due(gh, clock, sleep, from_inventory))
    return {"checks": results}


if __name__ == "__main__":
    if os.environ["GITHUB_REPOSITORY"] != REPO or os.environ["GITHUB_REF"] != "refs/heads/main":
        raise SystemExit("Trusted main only")
    result = wake(api, from_inventory=os.environ.get("UPSTREAM_PATH") == ".github/workflows/" + INVENTORY)
    print(result)
    if any(item.get("reason") == "awaiting_verified_inventory" for item in result.get("checks", [])):
        print("::warning::到期档位仍缺回执，等待库存复核。未触发直接上传。")
