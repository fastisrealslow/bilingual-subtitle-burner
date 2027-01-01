"""Isolated GitHub signed ZIP byte-range proof. No real media or production secrets."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit
import zipfile

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linyuan"))
from artifact_range import RangeFile
from encrypted_delivery_prototype import digest, encrypt, decrypt, verified_bundle

def prepare(root, export):
    root.mkdir(mode=0o700)
    export.mkdir(mode=0o700)
    key = root / "test.key"
    subprocess.run(["age-keygen", "-o", str(key)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.chmod(key, 0o600)
    recipient = subprocess.check_output(["age-keygen", "-y", str(key)], text=True).strip()
    index = {}
    for n in range(2):
        original = root / f"part-{n}.zip"
        # Random data only; no real user media. 8 MiB per selected member.
        with zipfile.ZipFile(original, "w", compression=zipfile.ZIP_STORED) as z:
            z.writestr("synthetic.bin", os.urandom(8 * 1024**2))
        member = f"part-{n:03d}.age"
        cipher = encrypt(original, export / member, recipient)
        index[str(n)] = {"member": member, "format": "age-zip-v1",
                         "artifact_sha256": cipher, "bundle_sha256": digest(original)}
    plain = root / "index.json"
    plain.write_text(json.dumps(index))
    cipher = encrypt(plain, export / "index.age", recipient)
    (root / "trusted-test-receipt.json").write_text(json.dumps(
        {"cipher": cipher, "plain": digest(plain)}))
    assert {p.name for p in export.iterdir()} == {"index.age", "part-000.age", "part-001.age"}
    print("RANGE_PREP_OK only synthetic ciphertext exported")

def signed_url(artifact_id):
    # Read-only current repo artifact; authentication never flows to signed host.
    assert artifact_id.isdecimal()
    repo = os.environ["GITHUB_REPOSITORY"]
    assert repo == "fastisrealslow/bilingual-subtitle-burner"
    endpoint = f"https://api.github.com/repos/{repo}/actions/artifacts/{artifact_id}/zip"
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"],
               "Accept": "application/vnd.github+json"}
    for attempt in range(3):
        with requests.get(endpoint, headers=headers, allow_redirects=False, timeout=20) as res:
            if res.status_code == 302:
                url = res.headers["Location"]
                if urlsplit(url).scheme != "https":
                    raise ValueError("Insecure signed URL")
                return url
            status = res.status_code
        if attempt < 2 and status in (404, 429, 502, 503):
            time.sleep(3)
            continue
        raise ValueError(f"Artifact redirect HTTP {status}")

def select(root, level):
    receipt = json.loads((root / "trusted-test-receipt.json").read_text())
    stage = root / f"level-{level}"
    stage.mkdir(mode=0o700)
    started = time.monotonic()
    signed = signed_url(os.environ[f"ARTIFACT_{level}"])
    # No GH token or secrets are passed to the signed-storage HTTP session.
    with requests.Session() as session:
        with RangeFile(signed, session=session, timeout_sec=90, max_bytes=64*1024**2) as reader:
            with zipfile.ZipFile(reader) as archive:
                names = [i.filename for i in archive.infolist()]
                assert sorted(names) == ["index.age", "part-000.age", "part-001.age"]
                for name in ("index.age", "part-001.age"):
                    with archive.open(name) as src, (stage / name).open("wb") as out:
                        shutil.copyfileobj(src, out, length=1024**2)
                archive_bytes, transferred = reader.size, reader.transferred
    decrypt(stage / "index.age", stage / "index.json", root / "test.key",
            receipt["cipher"], receipt["plain"])
    index = json.loads((stage / "index.json").read_text())
    entry = index["1"]
    assert entry["member"] == "part-001.age"
    verified_bundle(stage / entry["member"], stage / "part.zip",
                    {k:v for k,v in entry.items() if k != "member"}, root / "test.key")
    assert digest(stage / "part.zip") == digest(root / "part-1.zip")
    assert not (stage / "part-000.age").exists()
    assert transferred < archive_bytes * 0.65, "Selected range download used too many bytes"
    print(f"RANGE_OK level={level} archive_bytes={archive_bytes} transferred_bytes={transferred} seconds={time.monotonic()-started:.3f}")

def main():
    mode = sys.argv[1]
    root = Path(sys.argv[2])
    if mode == "prepare":
        prepare(root, Path(sys.argv[3]))
    elif mode == "verify":
        for level in (0, 6):
            try:
                select(root, level)
            except Exception as exc:
                # Requests exceptions may embed the signed URL: never print them.
                print(f"RANGE_FAILED level={level} error_type={type(exc).__name__}")
                raise SystemExit(1) from None
    else:
        raise SystemExit("Unsupported mode")

if __name__ == "__main__":
    main()
