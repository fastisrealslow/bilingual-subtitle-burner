"""Private preview must never become a publication or production fallback."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linyuan"))
import produce_cn as pc
import field_dialogue as fd


def cues():
    result = []
    parts = [
        "市场上有一种看法，",
        "您怎么看？",
        "我们会先研究企业的长期盈利能力。",
        "然后再看行业竞争和客户的需要。",
        "谢谢大家。",
    ]
    for i, text in enumerate(parts):
        result.append(
            dict(
                text=text,
                start=i * 6,
                end=i * 6 + 5,
                caption_chars=[
                    [z, i * 6 + j * 0.15, i * 6 + (j + 1) * 0.15]
                    for j, z in enumerate(text)
                ],
            )
        )
    return result


def test_question_context_and_response():
    rows = cues()
    x = fd.select(rows)
    assert x["lo"] == 0 and x["hi"] == 3
    assert [s[1] for s in x["cues"]] == ["问", "答", "答"]
    assert x["b"] <= rows[4]["start"]


def test_no_fabricated_question_or_unaligned_text():
    with pytest.raises(ValueError):
        fd.select(cues()[2:])
    rows = cues()
    rows[0]["caption_chars"] = []
    with pytest.raises(ValueError):
        fd.select(rows)


def test_shapes():
    assert fd.geometry(480, 852, [], [])[0:2] == (720, 1280)
    assert fd.geometry(852, 480, [], [])[0:2] == (1280, 720)
    marks = [["2018年", 1, 0.03, 0.08, 0.20, 0.15]] + [
        ["自带字幕测试", 1, 0.1, 0.82, 0.7, 0.9]
    ] * 6
    w, h, box, archive = fd.geometry(852, 480, marks, [])
    assert archive and box[0] == 852 and box[1] < 400


def test_provenance(tmp_path):
    src = tmp_path / "source"
    src.write_bytes(b"other")
    with pytest.raises(ValueError):
        fd.preview(
            src,
            dict(passed=True, speaker="林园", source_sha256="x"),
            cues(),
            "",
            tmp_path,
            {},
            "",
        )
    assert not (tmp_path / "review").exists()


def test_duplicate_stops_before_render(monkeypatch, tmp_path):
    src = tmp_path / "source"
    src.write_bytes(b"clip")
    monkeypatch.setattr(pc, "published_transcript_error", lambda *a: "duplicate")
    with pytest.raises(ValueError, match="duplicate"):
        fd.preview(
            src,
            dict(passed=True, speaker="林园", source_sha256=pc._file_sha256(src)),
            cues(),
            "",
            tmp_path,
            {},
            "",
        )


def test_entrypoint_isolated(tmp_path, monkeypatch):
    src = tmp_path / "source"
    src.write_bytes(b"clip")
    monkeypatch.setattr(pc, "BASE", tmp_path)
    monkeypatch.setattr(pc, "load_key", lambda: "not-used")
    monkeypatch.setattr(pc, "transcribe", lambda *a: cues())
    monkeypatch.setattr(
        pc,
        "run_source_quality_gate",
        lambda *a, **k: dict(
            passed=True,
            source_sha256=pc._file_sha256(src),
            resolution=dict(width=1280, height=720),
            visual_identity={"verified": True},
        ),
    )
    import source_profile_feasibility as pf

    monkeypatch.setattr(pf, "profile_for_source", lambda *a: "baseline")
    monkeypatch.delenv("PUBLICATION_STATE_PATH", raising=False)

    def check(src, report, asr, occasion, out, *args):
        assert out == tmp_path / "output" / "field-dialogue" / "case"
        assert asr == cues()
        return {"publishable": False}

    monkeypatch.setattr(fd, "preview", check)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "produce_cn",
            "--source",
            str(src),
            "--slug",
            "case",
            "--field-dialogue-preview",
        ],
    )
    assert pc.main() == 0
    assert not (tmp_path / "deliver").exists()
    with pytest.raises(FileExistsError):
        pc.main()
