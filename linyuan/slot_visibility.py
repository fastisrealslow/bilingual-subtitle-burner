"""Read exact archive receipts after the upload lease is released. No posting APIs."""
import time

import bili_archive_status


def confirm(targets, owner, cookies, *, max_pages=3):
    ids = sorted(set(targets))
    if not ids:
        raise ValueError("A saved BV receipt is required")
    result = {"visibility_pending": True}
    for attempt, delay in enumerate((0, 30, 60, 90), 1):
        if delay:
            time.sleep(delay)
        result["visibility_checks"] = attempt
        try:
            proof = bili_archive_status.archive_status(ids, owner, cookies, max_pages=max_pages)
            result["creator_verification"] = proof
            result.pop("creator_verification_error", None)
            if proof.get("response_error") == "archive_owner_mismatch":
                break
            visible = {v["bvid"] for v in proof["videos"] if v.get("public") is True}
            if proof.get("owner_verified") is True and visible == set(ids):
                result["visibility_pending"] = False
                break
        except Exception as exc:
            result["creator_verification_error"] = type(exc).__name__
            if isinstance(exc, ValueError):
                break
    return result
