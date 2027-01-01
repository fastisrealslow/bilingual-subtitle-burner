"""Offline prototype: age sealed transport; does not read/post real production content."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import zipfile
import subprocess
import tempfile

RECIPIENT = re.compile(r"age1[0-9a-z]{58}")
DIGEST = re.compile(r"[0-9a-f]{64}")

def digest(path):
    with Path(path).open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()

def _input(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected regular input file")
    return path

def _transform(args, source, destination, expected=None):
    source = _input(source)
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Output already exists")
    fd, name = tempfile.mkstemp(prefix=".sealed-", dir=destination.parent)
    tmp = Path(name)
    try:
        with source.open("rb") as src, os.fdopen(fd, "wb") as output:
            result = subprocess.run(["age", *args], stdin=src, stdout=output,
                                    stderr=subprocess.DEVNULL, timeout=300, check=False)
        if result.returncode != 0:
            raise ValueError("Age operation failed")
        if expected is not None and digest(tmp) != expected:
            raise ValueError("Output identity mismatch")
        # No overwrite, and never expose a failed or partial plaintext output.
        os.link(tmp, destination)
        return digest(destination)
    finally:
        tmp.unlink(missing_ok=True)

def encrypt(source, destination, recipient):
    if not isinstance(recipient,str) or not RECIPIENT.fullmatch(recipient):
        raise ValueError("Invalid age public recipient")
    return _transform(["-e","-r",recipient],source,destination)

def decrypt(source, destination, identity, ciphertext_sha256, plaintext_sha256):
    # Expected hashes must come from a trusted, immutable workflow receipt, not
    # an unverified artifact or version supplied by the artifact itself.
    if not all(isinstance(v,str) and DIGEST.fullmatch(v)
               for v in (ciphertext_sha256,plaintext_sha256)):
        raise ValueError("Missing authenticated identity evidence")
    source=_input(source)
    if digest(source)!=ciphertext_sha256:
        raise ValueError("Ciphertext identity mismatch")
    identity=_input(identity)
    if identity.stat().st_mode & 0o077:
        raise ValueError("Identity file must be private")
    return _transform(["-d","-i",str(identity)],source,destination,plaintext_sha256)

def verified_bundle(source, destination, receipt, identity=None):
    """Read one versioned bundle, without downgrade/fallback on any error.

    Caller already checked the receipt is from an allowed repository/run,
    committed trusted ledger, and matches the requested artifact ID and slug.
    This boundary does not accept metadata obtained solely from the payload.
    """
    if type(receipt) is not dict or set(receipt)!={"format","artifact_sha256","bundle_sha256"}:
        raise ValueError("Invalid immutable delivery receipt")
    if not all(isinstance(receipt[k],str) and DIGEST.fullmatch(receipt[k])
               for k in ("artifact_sha256","bundle_sha256")):
        raise ValueError("Invalid immutable delivery hashes")
    source=_input(source)
    destination=Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Output already exists")
    if receipt["format"]=="legacy-zip-v1":
        if receipt["artifact_sha256"]!=receipt["bundle_sha256"] or digest(source)!=receipt["bundle_sha256"]:
            raise ValueError("Legacy delivery identity mismatch")
        if not zipfile.is_zipfile(source):
            raise ValueError("Expected a legacy ZIP")
        fd,name=tempfile.mkstemp(prefix=".sealed-",dir=destination.parent)
        tmp=Path(name)
        try:
            with source.open("rb") as src, os.fdopen(fd,"wb") as output:
                shutil.copyfileobj(src,output)
            if digest(tmp)!=receipt["bundle_sha256"]:
                raise ValueError("Legacy output identity mismatch")
            os.link(tmp,destination)
        finally:
            tmp.unlink(missing_ok=True)
    elif receipt["format"]=="age-zip-v1":
        if identity is None:
            raise ValueError("No decrypt identity; encrypted delivery stays unavailable")
        # Stage fully verified output privately; don't expose a non-ZIP payload.
        with tempfile.TemporaryDirectory(prefix=".sealed-",dir=destination.parent) as t:
            tmp=Path(t)/"bundle.zip"
            decrypt(source,tmp,identity,receipt["artifact_sha256"],receipt["bundle_sha256"])
            if not zipfile.is_zipfile(tmp):
                raise ValueError("Expected encrypted ZIP delivery")
            os.link(tmp,destination)
    else:
        raise ValueError("Unsupported delivery version")
    return digest(destination)
