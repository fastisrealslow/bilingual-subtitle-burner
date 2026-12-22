"""Private reader for independent media jobs; never edits the live publication ledger."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import zipfile

BASE = Path(__file__).resolve().parents[1] / "linyuan"
sys.path.insert(0, str(BASE))
import editorial_policy as editorial
from publication_history import read
from produce_cn import published_transcript_error
from source_admission_guard import restriction, official_page_key

LIMITS = {
    "source.json": 8 << 20,
    "checks.json": 1 << 20,
    "clip.mp4": 512 << 20,
    "captions.srt": 1 << 20,
    "transcript.txt": 1 << 20,
}


def inspect_package(archive, url, state, seeds, version):
    if not state["published"] or not official_page_key(url):
        raise ValueError("Missing publication history or unauthorized source type")
    if (
        archive.is_symlink()
        or not archive.is_file()
        or archive.stat().st_size > 530 << 20
    ):
        raise ValueError("Invalid input file")
    with zipfile.ZipFile(archive) as z:
        if sorted(z.namelist()) != sorted(LIMITS) or any(
            i.file_size <= 0 or i.file_size > LIMITS[i.filename] for i in z.infolist()
        ):
            raise ValueError("Unexpected package members")
        source = json.loads(z.read("source.json"))
        checks = json.loads(z.read("checks.json"))
        if not (
            source["url"] == url
            and source["commit"] == version
            and re.fullmatch("[0-9a-f]{40}", version)
            and str(source["run"]).isdigit()
            and checks["publishable"] is False
            and checks["source_sha256"] == source["source_sha256"]
            and re.fullmatch("[0-9a-f]{64}", source["source_sha256"])
        ):
            raise ValueError("Source, version or review scope mismatch")
        if set(checks["sha256"]) != {"clip.mp4", "captions.srt", "transcript.txt"}:
            raise ValueError("Incomplete manifest")
        for name, expected in checks["sha256"].items():
            with z.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError("Media digest mismatch")
        text = z.read("transcript.txt").decode().strip()
        if not text or checks["sha256"]["clip.mp4"] != checks["output"]["sha256"]:
            raise ValueError("Missing transcript or clip binding")
        start, end = map(float, checks["interval"])
        if not (
            0 <= start < end <= float(source["duration"]) <= 720
            and all(
                abs(float(checks["output"][key]) - (end - start)) < 0.16
                for key in ("video", "audio")
            )
        ):
            raise ValueError("Invalid time range")
        candidate = dict(
            source_sha256=source["source_sha256"], segments=[dict(start=start, end=end)]
        )
        problem = (
            restriction(url, seeds)
            or editorial.source_version_error(candidate, url, state)
            or editorial.source_reuse_error(candidate, url, state)
            or published_transcript_error(
                [dict(text=text)], [dict(start=0, end=0)], state
            )
        )
        return dict(
            source=url,
            run=source["run"],
            source_sha256=source["source_sha256"],
            clip_sha256=checks["output"]["sha256"],
            interval=[start, end],
            publishable=False,
            decision="blocked" if problem else "review",
            reason=problem
            or "Requires original source, identity, cover and final quality checks",
        )


def receive(spool, private, state, seeds, version):
    # Only read an exact URL from a separate, private allowlist. The public
    # worker cannot create requests, override a decision, or grant acceptance.
    with (private / "inbox.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for request in sorted((private / "approved").glob("*.url")):
            url = request.read_text().strip()
            key = hashlib.sha256(url.encode()).hexdigest()
            archive = spool / "complete" / (key + ".zip")
            target = private / "review" / key
            if target.exists() or not archive.exists():
                continue
            if (
                archive.is_symlink()
                or not archive.is_file()
                or archive.stat().st_size > 530 << 20
            ):
                raise ValueError("Invalid archive")
            target.parent.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=private) as tmp:
                packet = Path(tmp) / "package.zip"
                shutil.copyfile(archive, packet)
                verdict = inspect_package(packet, url, state, seeds, version)
                (Path(tmp) / "decision.json").write_text(
                    json.dumps(verdict, ensure_ascii=False)
                )
                Path(tmp).rename(target)
                print("Received review package", key[:12], verdict["decision"])


def enqueue(private, ready, state, seeds):
    """Export only an explicitly allocated public URL. No account, state, or private paths."""
    if not state.get("published") or not ready.is_dir():
        raise ValueError("Missing history or worker queue")
    sent = private / "sent"
    sent.mkdir(exist_ok=True)
    occupied = {
        editorial.source_key(row.get("source_url"))
        for row in [*state.get("dispatched", []), *state["published"].values()]
    }
    with (private / "inbox.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for request in sorted((private / "approved").glob("*.url")):
            if request.is_symlink() or request.stat().st_size > 512:
                continue
            url = request.read_text().strip()
            if not re.fullmatch(
                r"https://www\.(?:bilibili\.com/video/BV[A-Za-z0-9]{10}/?|yicai\.com/video/[0-9]{9}\.html)",
                url,
            ):
                continue
            if editorial.source_key(url) in occupied or restriction(url, seeds):
                continue
            key = hashlib.sha256(url.encode()).hexdigest()
            marker = sent / key
            if marker.exists() or (private / "review" / key).exists():
                continue
            # Reserve first. An interrupted write requires review, never a blind repeat.
            marker.touch(exist_ok=False)
            with tempfile.NamedTemporaryFile(dir=ready) as tmp:
                tmp.write((url + "\n").encode())
                tmp.flush()
                os.fchmod(tmp.fileno(), 0o640)
                os.link(tmp.name, ready / (key + ".url"))
            print("Released approved URL", key[:12])


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("--spool", required=True, type=Path)
    p.add_argument("--private", required=True, type=Path)
    p.add_argument("--version", required=True)
    p.add_argument("--ready", type=Path)
    args = p.parse_args()
    if args.spool.resolve() in (
        args.private.resolve(),
        *args.private.resolve().parents,
    ):
        raise SystemExit("Private approval directory cannot be on the worker share")
    state = read(BASE / ".automation/fc_state.json")
    seeds = json.loads((BASE / "bilibili_seeds.json").read_text())["seeds"]
    receive(args.spool, args.private, state, seeds, args.version)
    if args.ready is not None:
        if args.ready.resolve().is_relative_to(
            args.private.resolve()
        ) or args.private.resolve().is_relative_to(args.ready.resolve()):
            raise SystemExit("Separate private and outbound directories required")
        enqueue(args.private, args.ready, state, seeds)
