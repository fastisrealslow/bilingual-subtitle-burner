"""Keep archived one-time workflows separate from the live workflow graph."""
import hashlib
import json
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/archive/legacy-actions"
LIVE = ROOT / ".github/workflows"

class TestActionArchive(unittest.TestCase):
    def test_archived_files_are_byte_identical_and_inactive(self):
        manifest = json.loads((ARCHIVE / "manifest.json").read_text())
        live_sources = [p.read_text() for p in LIVE.glob("*.y*ml")]
        for row in manifest:
            with self.subTest(workflow=row["file"]):
                raw = (ARCHIVE / row["file"]).read_bytes()
                git_blob = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
                self.assertEqual(git_blob, row["sha"])
                self.assertFalse((LIVE / row["file"]).exists())
                data = yaml.load(raw, Loader=yaml.BaseLoader)
                triggers = data["on"]
                self.assertIsInstance(triggers, dict)
                self.assertLessEqual(set(triggers), {"push", "workflow_dispatch"})
                self.assertEqual(triggers["push"]["paths"], [".github/workflows/" + row["file"]])
                for text in live_sources:
                    self.assertNotIn(row["file"], text)
                    self.assertNotIn(data["name"], text)

    def test_production_workflow_entrypoints_still_exist(self):
        for name in ("linyuan-produce-cn.yml", "linyuan-publish-runner.yml",
                     "linyuan-source-inventory.yml", "linyuan-dispatch-runner.yml",
                     "linyuan-creator-inbox.yml", "linyuan-comments.yml",
                     "linyuan-chapters.yml", "linyuan-operations-regression.yml",
                     "fc-production-deploy.yml"):
            self.assertTrue((LIVE / name).is_file(), name)

if __name__ == "__main__":
    unittest.main()
