"""Synthetic input and routing checks. No cloud credentials or real media."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from person_profiles.engine import (
    ProfileError, load_profile, native_plan, check_fixture_evidence, _fixture, _workdir,
)


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.ly=load_profile("linyuan")
        self.cm=load_profile("munger")

    def test_routes_are_explicit_and_namespaced(self):
        a,b=(native_plan(p,"trial") for p in (self.ly,self.cm))
        self.assertEqual((a["language"],b["language"]),("zh","en"))
        self.assertEqual((a["target_daily"],b["target_daily"]),(4,2))
        self.assertEqual((a["native_adapter_preview_only"][0],b["native_adapter_preview_only"][0]),
                         ("linyuan/produce_cn.py","produce.py"))
        self.assertIn("--no-llm-cache",b["native_adapter_preview_only"])
        self.assertTrue(set(a["namespaces"].values()).isdisjoint(b["namespaces"].values()))
        for p in (a,b):
            self.assertFalse(p["publish_allowed"])
            self.assertFalse(p["rights_verified"])
            self.assertFalse(p["production_equivalent"])
            self.assertNotIn("--do-upload",p["native_adapter_preview_only"])

    def test_paths_are_never_commands(self):
        for name in ("../linyuan","../../foo","/tmp/a","a;echo","MUNGER","foo/bar",""):
            with self.subTest(name=name),self.assertRaises(ProfileError):
                load_profile(name)
        with self.assertRaises(ProfileError):
            native_plan(self.cm,"../escape")

    def test_strict_json_rejects_live_or_cross_account_settings(self):
        original=json.loads((Path(__file__).parent/"profiles/munger.json").read_text())
        for change in ({"production_enabled":True},{"account_namespace":"linyuan"},{"unknown":True},
                       {"schema":True},{"native_adapter":"linyuan-cn"},{"source_language":"zh"},
                       {"aliases":["Charlie Munger"]},{"target_daily":True},
                       {"research_domains":["https://url.example/a"]}):
            with self.subTest(change=change),tempfile.TemporaryDirectory() as td:
                p=Path(td)/"munger.json"
                p.write_text(json.dumps(original|change))
                with self.assertRaises(ProfileError):
                    load_profile("munger",td)

    def test_new_name_reuses_same_known_adapter_without_code_change(self):
        original=json.loads((Path(__file__).parent/"profiles/munger.json").read_text())
        third=original|{"id":"example","account_namespace":"example",
                        "display_name":"Example Person","aliases":["Example Person"]}
        with tempfile.TemporaryDirectory() as td:
            (Path(td)/"example.json").write_text(json.dumps(third))
            preview=native_plan(load_profile("example",td),"trial")
            self.assertEqual(preview["native_adapter_preview_only"][0],"produce.py")
            self.assertFalse(preview["publish_allowed"])

    def test_separate_namespaces_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            first=_workdir(td,self.ly,"same")
            second=_workdir(td,self.cm,"same")
            self.assertNotEqual(first,second)
            with self.assertRaises(FileExistsError):
                _workdir(td,self.cm,"same")
        with self.assertRaises(ProfileError):
            _workdir(Path(__file__).resolve().parents[1]/"deliver",self.cm,"same")
        with tempfile.TemporaryDirectory() as td,tempfile.TemporaryDirectory() as other:
            (Path(td)/"munger").symlink_to(other,target_is_directory=True)
            with self.assertRaises((ProfileError,FileExistsError)):
                _workdir(td,self.cm,"same")


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.profile=load_profile("munger")
        self.digest="a"*64
        self.evidence={"synthetic":True,"source_sha256":self.digest,
                       "language":"en","reviewed":True}
        self.segments=_fixture(self.profile)

    def check(self,evidence=None,segments=None):
        check_fixture_evidence(self.profile,self.digest,
                               self.evidence if evidence is None else evidence,
                               self.segments if segments is None else segments)

    def test_exact_target_and_binding(self):
        self.check()
        rows=copy.deepcopy(self.segments);rows[0]["speaker"]="Charlie Munger"
        self.check(segments=rows)

    def test_buffett_unknown_and_text_mention_are_not_identity_proof(self):
        for speaker in ("Warren Buffett","沃伦·巴菲特","Unknown","Charlie Munger and Buffett",""):
            rows=copy.deepcopy(self.segments)
            rows[0]["speaker"]=speaker
            rows[0]["text"]="Charlie Munger is mentioned in this synthetic example."
            with self.subTest(speaker=speaker),self.assertRaises(ProfileError):
                self.check(segments=rows)

    def test_rights_not_implied_by_self_reported_source(self):
        for update in ({"synthetic":False},{"reviewed":False},{"source_sha256":"b"*64},
                       {"language":"zh"},{"untrusted":True}):
            with self.subTest(update=update),self.assertRaises(ProfileError):
                self.check(evidence=self.evidence|update)

    def test_any_unverified_turn_or_missing_translation_blocks(self):
        for update in ({"speaker":"Buffett"},{"translation":""},{"translation":"English only"},
                       {"text":"这里不是英文"},{"start":2.0},{"end":8.0},
                       {"end":float("inf")},{"speaker":None}):
            rows=copy.deepcopy(self.segments)
            # Second turn starts at 3.0 and must not overlap the preceding turn.
            rows[1].update(update)
            with self.subTest(update=update),self.assertRaises(ProfileError):
                self.check(segments=rows)
        with self.assertRaises(ProfileError):
            self.check(segments=[])


if __name__ == "__main__":
    unittest.main()
