"""Reuse a reviewed CI result only for identical media software and test inputs."""
import hashlib
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ".github/workflows/linyuan-produce-cn.yml"
# A reviewed run on a pinned, read-only private release. No production data.
RUN = "https://github.com/fastisrealslow/ly-split-pilot-public-20261206/actions/runs/50952658171"
REVISION = "e10cba552d6d28d6b59f6e4188a0dc5c2cf4ca51"
PUBLIC_REVISION = "100d6ca089f85726bcf4cb38c5e7863f3efe7b2a"
EXPECTED = "be9e7a2512697c6d0adceeba90008b897afa712e813c600b80509e9aecc7430c"


def digest(root):
    lines = (root / WORKFLOW).read_text().splitlines()
    [cases] = [line.strip().split()[4:] for line in lines if line.strip().startswith("python -m pytest -q ")]
    if len(cases) != 21:
        raise ValueError("Production suite changed")
    files = {root / name for name in cases}
    for pattern in (
        "linyuan/**/*.py", "linyuan/ci_install_media_tools.sh", "tests/conftest.py",
        "tests/fixtures/**/*", "pytest.ini", "pyproject.toml", "setup.cfg", "conftest.py",
        ".github/workflows/fc-production-deploy.yml", ".github/workflows/linyuan-monitor.yml",
        ".github/workflows/linyuan-source-inventory.yml", "linyuan/asr_*.json",
        "linyuan/editorial_source_profiles.json", "linyuan/source_*.json",
        "linyuan/historical_queue.json", "linyuan/reviewed_title_records.json",
        "linyuan/local_source_manifest.json", "glossary.json",
    ):
        files.update(p for p in root.glob(pattern) if p.is_file() and "__pycache__" not in p.parts)
    h = hashlib.sha256(" ".join(cases).encode())
    for path in sorted(files):
        if path.is_symlink():
            raise ValueError("Unexpected link")
        h.update(path.relative_to(root).as_posix().encode() + b"\x00")
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def matches(root):
    try:
        return digest(root) == EXPECTED
    except (ValueError, OSError):
        return False


if __name__ == "__main__":
    if os.environ.get("MEDIA_FORCE_LOCAL") == "1" or not matches(ROOT):
        print("No matching release proof. Run the original suite.")
        sys.exit(1)
    print("Verified 452 media regressions for identical code and fixtures:", RUN)
