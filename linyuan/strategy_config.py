"""Optional encrypted editorial data in the same public repository (never executable)."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent / "private_strategy"
MODE = "LINYUAN_STRATEGY_MODE"
KEY = "LINYUAN_STRATEGY_PASSPHRASE"

class PolicyError(ValueError):
    """Never include decrypted content, passphrase or full prompt in errors."""

def _unique(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise PolicyError("Duplicate strategy field")
        out[k] = v
    return out

def _parse(raw):
    try:
        return json.loads(raw, object_pairs_hook=_unique)
    except (UnicodeError, ValueError):
        raise PolicyError("Malformed strategy JSON") from None

def _read(path, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise PolicyError("Missing or invalid strategy file")
    return path.read_bytes()

def _decrypt(contents, password):
    gpg = shutil.which("gpg")
    if not gpg:
        raise PolicyError("Strategy decryption unavailable")
    # No credentials passed to GPG except passphrase on stdin. No reusable
    # GPG home, no plaintext output file and no subprocess error text.
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
    with tempfile.TemporaryDirectory(prefix="linyuan-policy-") as home:
        cipher = Path(home) / "policy.gpg"
        fd = os.open(cipher, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd,"wb") as f:
            f.write(contents)
        try:
            p = subprocess.run(
                [gpg,"--homedir",home,"--no-options","--batch","--no-tty",
                 "--pinentry-mode","loopback","--no-symkey-cache",
                 "--passphrase-fd","0","--max-output","16384","--decrypt",str(cipher)],
                input=(password+"\n").encode(), stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=env, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise PolicyError("Strategy decryption failed") from None
        if p.returncode or not 0 < len(p.stdout) <= 16384:
            raise PolicyError("Strategy decryption failed")
        return p.stdout

def load_title_style(directory=None, environ=None):
    directory = ROOT if directory is None else Path(directory)
    env = os.environ if environ is None else environ
    mode = env.get(MODE,"baseline")
    manifest = directory / "manifest.json"
    cipher = directory / "policy.json.gpg"
    if directory.is_symlink():
        raise PolicyError("Invalid strategy directory")
    if mode == "baseline":
        if any(p.exists() or p.is_symlink() for p in (manifest,cipher)):
            raise PolicyError("Sealed strategy requires explicit activation")
        return ()
    if mode != "sealed-v1":
        raise PolicyError("Unsupported strategy mode")
    password = env.get(KEY,"")
    if not isinstance(password,str) or len(password)<32 or any(c in password for c in "\r\n\0"):
        raise PolicyError("Strategy key unavailable")
    try:
        meta = _parse(_read(manifest,4096))
        if (type(meta) is not dict or set(meta)!={"schema","ciphertext_sha256"}
            or type(meta["schema"]) is not int or meta["schema"]!=1
            or not isinstance(meta["ciphertext_sha256"],str)
            or not re.fullmatch(r"[0-9a-f]{64}",meta["ciphertext_sha256"])):
            raise PolicyError("Invalid strategy manifest")
        contents = _read(cipher,65536)
        if not hmac.compare_digest(hashlib.sha256(contents).hexdigest(),meta["ciphertext_sha256"]):
            raise PolicyError("Strategy ciphertext identity mismatch")
        # Decrypt the exact bytes checked against reviewed, versioned manifest.
        data = _parse(_decrypt(contents,password))
    except OSError:
        raise PolicyError("Strategy input not readable") from None
    if (type(data) is not dict or set(data)!={"schema","title_style_notes"}
        or type(data["schema"]) is not int or data["schema"]!=1):
        raise PolicyError("Unsupported strategy schema")
    notes = data["title_style_notes"]
    if (type(notes) is not list or not 1<=len(notes)<=8 or
        any(type(x) is not str or not 1<=len(x)<=180 or not x.strip()
            or any(ord(ch)<32 for ch in x) for x in notes)):
        raise PolicyError("Invalid title style data")
    return tuple(notes)

def apply_private_title_style(prompt, factual_constraints, directory=None, environ=None):
    notes = load_title_style(directory,environ)
    if not notes:
        return prompt
    if prompt.count(factual_constraints)!=1:
        raise PolicyError("Title constraint boundary changed")
    guidance = ("以下是补充编辑文风偏好，只影响表达，不改变原话、证据、归属、限定和审核标准：\n"
                +"\n".join("· "+x for x in notes)+"\n")
    return prompt.replace(factual_constraints,guidance+factual_constraints,1)
