"""Private preview must never become a publication or production fallback."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linyuan"))
import produce_cn as pc
import field_dialogue as fd


def test_daily_workflow_allows_public_main_and_preserves_opt_out():
    import yaml

    workflows = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    doc = yaml.safe_load((workflows / "linyuan-produce-cn.yml").read_text())
    steps = doc["jobs"]["produce"]["steps"]
    env = next(step["env"] for step in steps if step.get("id") == "render")
    assert env["LINYUAN_FIELD_DIALOGUE"] == (
        "${{ github.ref == 'refs/heads/main' && github.event_name == 'workflow_dispatch' "
        "&& vars.DISABLE_FIELD_DIALOGUE != '1' && '1' || '0' }}"
    )
    assert env["SOURCE_ORIGIN_URL"] == "${{ env.RUN_SOURCE }}"
    assert env["PUBLICATION_STATE_PATH"] == "_publication_state.json"
    assert env["LINYUAN_EDITORIAL_PROFILE"] == "${{ inputs.editorial_profile || 'baseline' }}"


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


ORIGIN = "https://www.bilibili.com/video/BV1abcdefghJ/"


def ledger():
    return dict(
        published={
            "old": dict(
                bvid="BV1abcdefghK",
                source_url="https://example.org/old",
                fingerprints=dict(transcript_simhash=["0000000000000000"]),
            )
        },
        dispatched=[],
    )


def evidence(src):
    return dict(
        passed=True,
        speaker="林园",
        source_sha256=pc._file_sha256(src),
        quality_gate_version=pc.QUALITY_GATE_VERSION,
        resolution=dict(width=1280, height=720, short_edge=720),
        duration_sec=40,
        visual_identity=dict(
            speaker="林园",
            version=pc.VISUAL_GATE_VERSION,
            confidence=0.99,
            same_person_frames=[1, 2, 3],
        ),
        clean_filter_verified=True,
        clean_strategy="direct",
        clean_output_resolution=dict(short_edge=720),
        has_existing_subtitles=False,
    )


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "  ",
        "https://www.bilibili.com/",
        "file:///x",
        "https://www.bilibili.com/video/not-a-video/",
    ],
)
def test_bad_url(bad):
    with pytest.raises(ValueError):
        fd.validate_history(ledger(), bad)


@pytest.mark.parametrize(
    "published",
    [
        {},
        {"x": {}},
        {"x": dict(bvid="BV1abcdefghK", fingerprints={"transcript_simhash": ["junk"]})},
    ],
)
def test_missing_receipts(published):
    with pytest.raises(ValueError):
        fd.validate_history(dict(published=published, dispatched=[]), ORIGIN)


@pytest.mark.parametrize(
    "override",
    [
        dict(source_sha256="other"),
        dict(source_url="https://example.org/unrelated"),
        dict(visual_identity={"verified": True}),
        dict(duration_sec=999),
        dict(clean_strategy="delogo"),
    ],
)
def test_provenance(tmp_path, monkeypatch, override):
    src = tmp_path / "source"
    src.write_bytes(b"clip")
    monkeypatch.setattr(pc, "video_size", lambda *_: (1280, 720))
    monkeypatch.setattr(pc, "probe", lambda *_: "40")
    with pytest.raises(ValueError, match="素材"):
        fd.preview(
            src, evidence(src) | override, cues(), "", tmp_path, ledger(), ORIGIN
        )
    assert not (tmp_path / "review").exists()


@pytest.mark.parametrize("duplicate", ["text", "range", "version"])
def test_duplicate_stops_before_render(monkeypatch, tmp_path, duplicate):
    src = tmp_path / "source"
    src.write_bytes(b"clip")
    monkeypatch.setattr(pc, "video_size", lambda *_: (1280, 720))
    monkeypatch.setattr(pc, "probe", lambda *_: "40")
    state = ledger()
    old = state["published"]["old"]
    if duplicate == "text":
        old["fingerprints"]["transcript_ngrams"] = pc.transcript_ngram_fingerprints(
            "".join(c["text"] for c in cues()[:4])
        )
    else:
        old.update(
            source_url=ORIGIN + "?p=1",
            source_sha256="a" * 64 if duplicate == "version" else pc._file_sha256(src),
            source_segments=[dict(start=0, end=20)],
        )
    with pytest.raises(ValueError, match="文字指纹重复|母片时间段重叠|哈希已改变"):
        fd.preview(src, evidence(src), cues(), "", tmp_path, state, ORIGIN)


def test_entrypoint_isolated(tmp_path, monkeypatch):
    src = tmp_path / "source"
    src.write_bytes(b"clip")
    monkeypatch.setattr(pc, "BASE", tmp_path)
    monkeypatch.setattr(pc, "load_key", lambda: "not-used")
    monkeypatch.setattr(pc, "transcribe", lambda *a: cues())
    report = tmp_path / "source.json"
    report.write_text(json.dumps(evidence(src)))
    history = tmp_path / "history.json"
    history.write_text(json.dumps(ledger()))
    import retired_mothers

    monkeypatch.setattr(
        retired_mothers,
        "comparison",
        lambda *_: pytest.fail("preview must keep all receipts"),
    )
    import source_profile_feasibility as pf

    monkeypatch.setattr(pf, "profile_for_source", lambda *a: "baseline")
    monkeypatch.delenv("PUBLICATION_STATE_PATH", raising=False)

    def check(src, report, asr, occasion, out, *args):
        assert out == tmp_path / "output" / "field-dialogue" / "case"
        assert asr == cues()
        assert args == (ledger(), ORIGIN)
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
            "--source-report",
            str(report),
            "--field-dialogue-preview",
        ],
    )
    monkeypatch.delenv("SOURCE_ORIGIN_URL", raising=False)
    with pytest.raises(SystemExit):
        pc.main()
    monkeypatch.setenv("PUBLICATION_STATE_PATH", str(history))
    with pytest.raises(SystemExit):
        pc.main()
    assert not (tmp_path / "output").exists()
    monkeypatch.setenv("SOURCE_ORIGIN_URL", ORIGIN)
    assert pc.main() == 0
    assert not (tmp_path / "deliver").exists()
    with pytest.raises(FileExistsError):
        pc.main()


def test_file_id_cannot_be_substituted(tmp_path):
    with pytest.raises(ValueError, match="编号"):
        fd.validate_evidence(tmp_path / "BV1abcdefghK.mp4", {}, ORIGIN)


def test_daily_full_answer_and_tint(monkeypatch,tmp_path):
    data=cues()
    monkeypatch.setattr(fd,'validate_evidence',lambda *a:None)
    monkeypatch.setattr(fd,'validate_history',lambda *a:None)
    monkeypatch.setattr(pc,'published_transcript_error',lambda *a:None)
    import editorial_policy as policy
    monkeypatch.setattr(policy,'MIN_SECONDS',policy.DURATION_POLICIES['reference_v1'])
    for key in ('source_version_error','source_reuse_error','transcript_integrity_error'):
        monkeypatch.setattr(policy,key,lambda *a:None)
    import source_selection
    monkeypatch.setattr(source_selection,'boundary_error',lambda *a:None)
    p=dict(start=0,end=3,selection_method='source_question_answer_v2')
    out=fd.production_picks(None,{'source_sha256':'abc'},data,[p],{},'https://example.org/test')
    assert out[0]['end']==3 and 'field_dialogue' not in p
    from landscape import read_captions
    path=tmp_path/'test.ass'
    path.write_text('Dialogue: 0,0:00:00.00,0:00:04.00,ZH,,0,0,0,,{\\an5}提问？\nDialogue: 0,0:00:14.00,0:00:20.00,ZH,,0,0,0,,{\\an5}回答。\n')
    before=read_captions(tmp_path,[path.name])
    fd.accent_question(path,out[0]['field_dialogue'])
    assert path.read_text().count('46CFFF')==1
    assert before==read_captions(tmp_path,[path.name])
    monkeypatch.setattr(policy,'source_reuse_error',lambda *a:'重复')
    with pytest.raises(ValueError,match='重复'):
        fd.production_picks(None,{'source_sha256':'abc'},data,[p],{},'https://example.org/test')


def story_case(monkeypatch):
    # Published words and story evidence, with a synthetic clock for the ASS test.
    d = json.loads((Path(__file__).parent / 'fixtures' /
                    'linyuan_actual_holding_company_context.json').read_text())
    rows = [dict(text=text, start=20 + i * 3, end=23 + i * 3,
                 caption_chars=[[ch, 20 + i * 3 + j * 3 / len(text), 20 + i * 3 + (j + 1) * 3 / len(text)]
                                for j, ch in enumerate(text)]) for i, text in enumerate(d['units'])]
    pick = dict(start=0, end=len(rows) - 1, selection_method='source_question_answer_v2',
                story_selection=d['selection'])
    monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY', 'true')
    monkeypatch.setenv('LINYUAN_FIELD_DIALOGUE', '1')
    monkeypatch.delenv('REPAIR_BVID', raising=False)
    monkeypatch.delenv('LINYUAN_LAYOUT_REVIEW', raising=False)
    return rows, pick, dict(source_sha256=d['source_sha256'], passed=True)


@pytest.mark.parametrize('width,height', [(1280,720), (720,1280)])
def test_story_ass_and_published_proof(monkeypatch, tmp_path, width, height):
    import publishing_experiment as experiment
    import editorial_policy as policy
    from landscape import read_captions
    rows, pick, report = story_case(monkeypatch)
    path = tmp_path / 'story.ass'
    entries = [dict(pc.cue_caption_entry(r, 20), semantic_group=True) for r in rows]
    pc.make_ass(entries, path, width, height)
    before = read_captions(tmp_path, [path.name])
    text = policy.subtitle_files_text(tmp_path, [path.name])
    proof = pc._story_dialogue(rows, pick, path, tmp_path, '林园', report, True)
    assert proof == dict(version=1, answer_sec=3.0, source_sha256=report['source_sha256'])
    assert 'field_dialogue' not in pick
    assert read_captions(tmp_path, [path.name]) == before
    assert policy.subtitle_files_text(tmp_path, [path.name]) == text
    lines = [s for s in path.read_text().splitlines() if s.startswith('Dialogue:')]
    assert r'\1c&H46CFFF&' in lines[0]
    assert all(('46CFFF' in line) == (row['end_sec'] <= 3.04) for line, row in zip(lines, before))
    meta = json.loads((Path(__file__).parent / 'fixtures' /
                       'linyuan_actual_published_holding_20261024.json').read_text())['meta']
    original = meta['experiment_proof']
    combined = experiment.attach_proof(dict(meta, column='field-dialogue-v1', field_dialogue=proof),
                                       rows, pick['story_selection'], original['source_duration_sec'])
    assert combined['experiment_proof'] == original
    assert combined['field_dialogue'] == proof
    assert experiment.actual_profile(combined) == 'field-story-v1'


@pytest.mark.parametrize('case', ['disabled', 'review', 'manual', 'repair', 'preview', 'card',
                                  'other', 'source', 'clock', 'mixed', 'subject', 'event',
                                  'digest', 'method', 'self', 'followup'])
def test_story_uncertain_retains_original(monkeypatch, tmp_path, case):
    import publishing_experiment as experiment
    rows, pick, report = story_case(monkeypatch)
    path = tmp_path / 'original.ass'
    question = rows[0]['text']
    answer = rows[1]['text']
    if case == 'disabled':
        monkeypatch.setenv('LINYUAN_FIELD_DIALOGUE', '0')
    if case == 'review':
        monkeypatch.setenv('LINYUAN_LAYOUT_REVIEW', '1')
    if case == 'manual':
        monkeypatch.setenv('LINYUAN_AUTOMATIC_ONLY', 'false')
    if case == 'repair':
        monkeypatch.setenv('REPAIR_BVID', 'BV1234567890')
    if case == 'source':
        report['passed'] = False
    if case == 'clock':
        rows[1]['caption_chars'] = []
    if case == 'subject':
        pick['story_selection']['subject_quote'] = answer
    if case == 'event':
        pick['story_selection']['event_quote'] = question
    if case == 'digest':
        pick['story_selection']['transcript_sha256'] = '0' * 64
    if case == 'method':
        pick['selection_method'] = 'speech'
    if case in ('self', 'followup'):
        if case == 'self':
            question = rows[0]['text'] = '为什么要投资茅台？'
            pick['story_selection']['subject_quote'] = question
            rows[0]['caption_chars'] = [[ch, 20+j*.1,20+(j+1)*.1] for j,ch in enumerate(question)]
        else:
            rows[-1]['text'] = '那您还想投资哪些公司？'
        pick['story_selection']['transcript_sha256'] = experiment.digest(''.join(r['text'] for r in rows))
    if case == 'mixed':
        question += answer
    path.write_text(f'Dialogue: 0,0:00:00.00,0:00:03.00,ZH,,0,0,0,,{{\\an5}}{question}\n'
                    f'Dialogue: 0,0:00:03.00,0:00:06.00,ZH,,0,0,0,,{{\\an5}}{answer}\n')
    before = path.read_bytes()
    assert not pc._story_dialogue(rows, pick, path, tmp_path / ('preview-x' if case == 'preview' else 'live'),
                                  '其他人' if case == 'other' else '林园', report, case != 'card')
    assert path.read_bytes() == before


def test_story_contiguous_multi_question(monkeypatch):
    import publishing_experiment as experiment
    rows, pick, report = story_case(monkeypatch)
    q='您还会再买吗？'
    rows.insert(1,dict(text=q,start=23,end=26,
        caption_chars=[[ch,23+j*.2,23+(j+1)*.2] for j,ch in enumerate(q)]))
    for row in rows[2:]:
        row['start']+=3
        row['end']+=3
        row['caption_chars']=[[ch,a+3,b+3] for ch,a,b in row['caption_chars']]
    pick['end']+=1
    pick['story_selection']['transcript_sha256']=experiment.digest(''.join(r['text'] for r in rows))
    from field_dialogue import _story_question
    question,proof=_story_question(rows,pick,report['source_sha256'])
    assert question==rows[0]['text']+q and proof['answer_sec']==6
