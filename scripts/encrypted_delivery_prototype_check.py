"""Synthetic transport test; private test keys are ephemeral, never uploaded."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"linyuan"))
from encrypted_delivery_prototype import digest, encrypt, decrypt

def keypair(root,name):
    key=root/name
    subprocess.run(["age-keygen","-o",str(key)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
    os.chmod(key,0o600)
    recipient=subprocess.check_output(["age-keygen","-y",str(key)],text=True).strip()
    return key,recipient

def fail(call, dest):
    try:
        call()
    except ValueError:
        assert not dest.exists(),"Failed operation exposed a partial output"
    else:
        raise AssertionError("Incorrectly accepted an invalid operation")

def prepare(root, export):
    key,recipient=keypair(root,"ephemeral-test.key")
    keypair(root,"wrong-test.key")
    video=root/"dummy.mp4"
    subprocess.run(["ffmpeg","-loglevel","error","-f","lavfi","-i","testsrc2=size=320x240:rate=12",
                    "-t","1","-an","-c:v","libx264","-pix_fmt","yuv420p",str(video)],check=True)
    # No executable business logic: configuration can be encrypted as data.
    original=root/"synthetic.zip"
    with zipfile.ZipFile(original,"w",compression=zipfile.ZIP_DEFLATED) as z:
        z.write(video,"dummy.mp4")
        z.writestr("policy.json",json.dumps({"schema":1,"synthetic":True,"threshold":0.75}))
    export.mkdir(parents=True,exist_ok=False)
    sealed=export/"delivery.age"
    cipher=encrypt(original,sealed,recipient)
    (root/"expected.json").write_text(json.dumps({"cipher":cipher,"plain":digest(original)}))
    assert {p.name for p in export.iterdir()}=={"delivery.age"}
    assert sealed.read_bytes().startswith(b"age-encryption.org/v1")
    assert b'"synthetic"' not in sealed.read_bytes()
    print("ENCRYPT_OK synthetic bundle; output only age ciphertext")

def verify(root, artifact):
    expected=json.loads((root/"expected.json").read_text())
    key=root/"ephemeral-test.key"
    sealed=artifact/"delivery.age"
    original=root/"synthetic.zip"
    assert set(p.name for p in artifact.iterdir())=={"delivery.age"}
    restored=root/"restored.zip"
    decrypt(sealed,restored,key,expected["cipher"],expected["plain"])
    assert original.read_bytes()==restored.read_bytes()
    with zipfile.ZipFile(restored) as z:
        assert sorted(z.namelist())==["dummy.mp4","policy.json"]
        p=json.loads(z.read("policy.json"))
        assert p=={"schema":1,"synthetic":True,"threshold":0.75}
        assert z.read("dummy.mp4")== (root/"dummy.mp4").read_bytes()
    wrong=root/"wrong.zip"
    fail(lambda:decrypt(sealed,wrong,root/"wrong-test.key",expected["cipher"],expected["plain"]),wrong)
    tampered=root/"tampered.age"
    data=bytearray(sealed.read_bytes());data[-1]^=1
    tampered.write_bytes(data)
    bad=root/"bad.zip"
    # Test both the immutable receipt and the authenticated ciphertext itself.
    fail(lambda:decrypt(tampered,bad,key,expected["cipher"],expected["plain"]),bad)
    fail(lambda:decrypt(tampered,bad,key,digest(tampered),expected["plain"]),bad)
    fail(lambda:decrypt(sealed,bad,key,expected["cipher"],"0"*64),bad)
    assert not list(root.glob(".sealed-*"))
    print("DECRYPT_OK byte-identical video and JSON; wrong key, tamper, wrong hash fail closed")

if __name__=="__main__":
    mode=sys.argv[1]
    root=Path(sys.argv[2]);artifact=Path(sys.argv[3])
    if mode=="prepare":prepare(root,artifact)
    elif mode=="verify":verify(root,artifact)
    else:raise SystemExit("Unknown test mode")
