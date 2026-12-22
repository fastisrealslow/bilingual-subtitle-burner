import hashlib, json, tempfile, zipfile, unittest
from pathlib import Path
from media_inbox import enqueue, inspect_package, receive


class ReviewTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.private = Path(t.name) / "private"
        self.spool = Path(t.name) / "shared"
        (self.private / "approved").mkdir(parents=True)
        (self.spool / "complete").mkdir(parents=True)
        self.url = "https://www.yicai.com/video/102599301.html"
        self.key = hashlib.sha256(self.url.encode()).hexdigest()
        self.packet = self.spool / "complete" / (self.key + ".zip")
        self.version = "c" * 40
        self.state = dict(
            published={
                "old": {
                    "source_url": "https://www.yicai.com/video/100000000.html",
                    "bvid": "BV1abcdefghJ",
                }
            },
            dispatched=[],
        )
        self.make()

    def make(self, bad=False):
        data = {
            "clip.mp4": b"fixture",
            "captions.srt": b"test",
            "transcript.txt": b"example transcript",
        }
        hashes = {k: hashlib.sha256(v).hexdigest() for k, v in data.items()}
        if bad:
            data["clip.mp4"] = b"damaged"
        with zipfile.ZipFile(self.packet, "w") as z:
            for k, v in data.items():
                z.writestr(k, v)
            z.writestr(
                "source.json",
                json.dumps(
                    dict(
                        url=self.url,
                        run="123",
                        commit=self.version,
                        duration=53,
                        source_sha256="a" * 64,
                    )
                ),
            )
            z.writestr(
                "checks.json",
                json.dumps(
                    dict(
                        source_sha256="a" * 64,
                        interval=[10, 32],
                        publishable=False,
                        sha256=hashes,
                        output=dict(video=22, audio=22, sha256=hashes["clip.mp4"]),
                    )
                ),
            )

    def inspect(self):
        return inspect_package(self.packet, self.url, self.state, [], self.version)

    def test_review_only(self):
        self.assertFalse(self.inspect()["publishable"])
        self.assertEqual(self.inspect()["decision"], "review")

    def test_duplicate(self):
        self.state["published"]["old"].update(
            source_url=self.url,
            source_sha256="a" * 64,
            source_segments=[dict(start=12, end=23)],
        )
        self.assertEqual(self.inspect()["decision"], "blocked")

    def test_changed(self):
        self.make(True)
        with self.assertRaises(ValueError):
            self.inspect()

    def test_wrong_build(self):
        self.version = "d" * 40
        with self.assertRaises(ValueError):
            self.inspect()

    def test_empty_history(self):
        self.state["published"] = {}
        with self.assertRaises(ValueError):
            self.inspect()

    def test_outbound(self):
        ready = self.spool / "ready"
        ready.mkdir()
        for i, url in enumerate(
            [
                self.url,
                "http://localhost/a",
                "https://www.yicai.com/video/100000000.html",
                self.url + "?private=a",
            ]
        ):
            (self.private / "approved" / (str(i) + ".url")).write_text(url)
        enqueue(self.private, ready, self.state, [])
        sent = list(ready.iterdir())
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].read_text().strip(), self.url)
        sent[0].unlink()
        enqueue(self.private, ready, self.state, [])
        self.assertEqual(list(ready.iterdir()), [])

    def test_claim(self):
        def poll():
            receive(self.spool, self.private, self.state, [], self.version)

        poll()
        self.assertFalse((self.private / "review").exists())
        (self.private / "approved" / "ok.url").write_text(self.url)
        poll()
        poll()
        self.assertEqual(
            len(list((self.private / "review").glob("*/decision.json"))), 1
        )
        self.assertFalse((self.private / "deliver").exists())


if __name__ == "__main__":
    unittest.main()
