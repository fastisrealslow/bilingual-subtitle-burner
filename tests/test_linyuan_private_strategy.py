"""Use synthetic fixtures only; no production passphrase or prompt."""
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"linyuan"))
from strategy_config import load_title_style,apply_private_title_style,PolicyError,MODE,KEY

class PrivateStrategyTest(unittest.TestCase):
    def test_baseline_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(apply_private_title_style("a FACT b","FACT",td,{}),"a FACT b")
            self.assertEqual(load_title_style(td,{}),())
            for mode in ("bad","sealed-v1"):
                with self.assertRaises(PolicyError):load_title_style(td,{MODE:mode})

    @unittest.skipUnless(shutil.which("gpg"),"GPG integration")
    def test_real_cipher_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as td,tempfile.TemporaryDirectory() as home:
            root=Path(td);secret=secrets.token_urlsafe(48)
            note="Synthetic preference, not a real strategy."
            payload=root/"fixture.json";payload.write_text(json.dumps({"schema":1,"title_style_notes":[note]}))
            cipher=root/"policy.json.gpg"
            subprocess.run(["gpg","--homedir",home,"--no-options","--batch","--no-tty",
                            "--pinentry-mode","loopback","--no-symkey-cache","--passphrase-fd","0",
                            "--cipher-algo","AES256","--s2k-mode","3","--output",str(cipher),"--symmetric",str(payload)],
                           input=(secret+"\n").encode(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=20)
            payload.unlink()
            (root/"manifest.json").write_text(json.dumps({"schema":1,"ciphertext_sha256":hashlib.sha256(cipher.read_bytes()).hexdigest()}))
            env={MODE:"sealed-v1",KEY:secret}
            self.assertEqual(load_title_style(root,env),(note,))
            p=apply_private_title_style("a FACT b","FACT",root,env)
            self.assertLess(p.index(note),p.index("FACT"))
            self.assertEqual(p.count("FACT"),1)
            self.assertNotIn(note.encode(),cipher.read_bytes())
            self.assertEqual({x.name for x in root.iterdir()},{"manifest.json","policy.json.gpg"})
            for bad in ({},{MODE:"sealed-v1"},{MODE:"sealed-v1",KEY:secrets.token_urlsafe(48)}):
                with self.assertRaises(PolicyError):load_title_style(root,bad)
            with self.assertRaises(PolicyError):apply_private_title_style("no boundary","FACT",root,env)
            cipher.write_bytes(cipher.read_bytes()+b"x")
            with self.assertRaises(PolicyError):load_title_style(root,env)

    def test_cookie_only_in_actual_publication_step(self):
        data=yaml.load((ROOT/".github/workflows/linyuan-publish-runner.yml").read_text(),Loader=yaml.BaseLoader)
        job=data["jobs"]["publish"]
        self.assertNotIn("BILIBILI_COOKIES",job.get("env",{}))
        scoped=[x for x in job["steps"] if "BILIBILI_COOKIES" in x.get("env",{})]
        self.assertEqual(len(scoped),1)
        self.assertIn("from publish_on_runner import run",scoped[0]["run"])
        self.assertEqual(scoped[0]["env"]["BILIBILI_COOKIES"],"${{ secrets.BILIBILI_COOKIES }}")

if __name__=="__main__":
    unittest.main()
