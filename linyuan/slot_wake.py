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
        rows = gh("GET", REFRESH + "/runs?branch=main&per_page=10")["workflow_runs"]
        if not any(r["status"] != "completed" or
                   datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")).timestamp() > now - 900
                   for r in rows):
            gh("POST", REFRESH + "/dispatches", {"ref": "main"})
            print("Inventory refresh requested before slot")
    return fresh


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
    if now < slots[0] and not imminent:
        return {"reason": "before_first_slot"}
    results = []
    if now >= slots[0]:
        results.append(check_due(gh, clock, sleep, from_inventory))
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
    print(wake(api, from_inventory=os.environ.get("UPSTREAM_PATH") == ".github/workflows/" + INVENTORY))
