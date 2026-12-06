"""Paint and subtitle colors must agree without moving verified source pixels."""
import json
from pathlib import Path
import sys

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import presentation as V
import produce_cn as P
import editorial_cover as C


def test_portrait_review_moves_only_the_caption_anchor(tmp_path):
    from portrait_replay import move_ass

    old = V.live_card_layout()
    new = V.portrait_review_layout('contrast', P.LIVE_REGION)
    assert new['canvas'] == old['canvas']
    assert new['live_region'] == P.LIVE_REGION
    assert new['subtitle_font_px'] == old['subtitle_font_px']
    region = new['subtitle_region']
    assert region['y'] + region['height'] < P.LIVE_REGION['y'] + P.LIVE_REGION['height']
    before, after = tmp_path / 'before.ass', tmp_path / 'after.ass'
    font = 'Noto Sans CJK SC'
    V.write_ass([dict(start_sec=.35, end_sec=2.3, zh='我看好这个行业？')], before, old, font)
    move_ass(before, after, old['subtitle_region'], region, font)
    anchor = region['y'] + region['height'] // 2
    assert after.read_text() == before.read_text().replace(r'\pos(360,957)', rf'\pos(360,{anchor})')


def test_portrait_enlargement_rejects_excessive_zoom_or_distortion(tmp_path):
    from portrait_replay import validate_enlargement

    for crop in ((0, 48, 300, 332), (0, 48, 400, 332), (300, 48, 380, 420)):
        with pytest.raises(ValueError, match='在原真人区内等比取景'):
            validate_enlargement(tmp_path / 'unused.mp4', P.LIVE_REGION, crop,
                                 V.PORTRAIT_LARGE_LIVE_REGION)


def test_single_person_view_can_wrap_without_rewriting_the_ass_cue(tmp_path):
    from portrait_replay import move_ass

    old = V.live_card_layout()
    new = V.portrait_review_layout('contrast', dict(x=124, y=256, width=472, height=752))
    before, after = tmp_path / 'before.ass', tmp_path / 'after.ass'
    font = 'Noto Sans CJK SC'
    V.write_ass([dict(start_sec=.35, end_sec=2.3, zh='我觉得我们看好这个行业')], before, old, font)
    move_ass(before, after, old['subtitle_region'], new['subtitle_region'], font, line_capacity=9)
    cue = next(line for line in after.read_text().splitlines() if line.startswith('Dialogue:'))
    assert r'\N' in cue
    assert cue.split(',', 9)[1:3] == ['0:00:00.35', '0:00:02.30']
    assert cue.split('}', 1)[1].replace(r'\N', '') == '我觉得我们看好这个行业'


def test_fixed_guest_plan_uses_the_whole_timeline_without_a_host_pane(tmp_path):
    from portrait_replay import single_person_turns

    plan = tmp_path / 'guest.json'
    guest = [242, 134, 236, 376]
    plan.write_text(json.dumps(dict(input_sha256='accepted', panes=dict(guest=guest), host_turns=[])))
    region = dict(x=124, y=256, width=472, height=752)
    assert single_person_turns(plan, 'accepted', region, (0, 94, 480, 422), 110) == (
        {'guest': guest}, [], None)


def test_wider_guest_framing_requires_the_explicit_preview_option(tmp_path):
    from portrait_replay import single_person_turns

    plan = tmp_path / 'guest.json'
    panes = dict(guest=[242, 158, 236, 352])
    plan.write_text(json.dumps(dict(input_sha256='accepted', panes=panes, host_turns=[])))
    region = dict(x=64, y=228, width=592, height=884)
    with pytest.raises(ValueError, match='不超过 2 倍'):
        single_person_turns(plan, 'accepted', region, (0, 94, 480, 422), 110)
    assert single_person_turns(plan, 'accepted', region, (0, 94, 480, 422), 110, framing_preview=True) == (
        panes, [], None)


def test_compact_portrait_scales_ass_coordinates_and_type_together(tmp_path):
    from portrait_replay import move_ass

    old = V.live_card_layout()
    before, after = tmp_path / 'before.ass', tmp_path / 'after.ass'
    font = 'Noto Sans CJK SC'
    V.write_ass([dict(start_sec=.35, end_sec=2.3, zh='投资这个行业')], before, old, font)
    move_ass(before, after, old['subtitle_region'], dict(x=64, y=770, width=448, height=112), font,
             line_capacity=11, canvas=dict(width=576, height=1024))
    ass = after.read_text()
    assert 'PlayResX: 576\nPlayResY: 1024' in ass
    assert r'{\an5\pos(288,826)\fs51}投资这个行业' in ass


def test_black_card_caption_contrast_and_geometry(tmp_path, monkeypatch):
    try:
        font = C.font_path()
    except ValueError:
        pytest.skip('Chinese font required')
    monkeypatch.setenv('AUDIO_CARD_FONT_FILE', str(font))
    reference = tmp_path / 'portrait.png'
    Image.new('RGB', (640, 480), '#b98768').save(reference)
    for theme in ('light', 'contrast'):
        image = tmp_path / (theme + '.png')
        P.make_audio_card(image, '林园', '人均收入不减少，十二三年回本',
                         portrait_path=reference, require_portrait=True,
                         live_video=True, live_theme=theme)
        proof = json.loads(Path(str(image) + '.title-proof.json').read_text())
        assert ''.join(proof['headline_lines']) == '人均收入不减少十二三年回本'
        assert all(b[2] <= 682 and b[3] <= 325 for b in proof['text_boxes'])
        layout = V.live_card_layout(theme)
        assert layout['subtitle_region'] == V.layout_for(720, 1280, True)['subtitle_region']
        ass = tmp_path / (theme + '.ass')
        V.write_ass([dict(start_sec=0, end_sec=3, zh='人均收入比今天不减少')], ass, layout, 'Noto Sans CJK SC')
        style = next(line for line in ass.read_text(encoding='utf-8-sig').splitlines() if line.startswith('Style:'))
        pixel = Image.open(image).getpixel((100, 950))
        if theme == 'contrast':
            assert max(pixel) < 20
        else:
            assert min(pixel) > 240
        # A glyph outline remains readable on either card theme without adding
        # an opaque white subtitle slab over the moving source window.
        assert '&H00FFFFFF' in style and '&H00000000' in style and ',1,2.5,0,5,' in style
    with pytest.raises(ValueError):
        V.live_card_layout('unknown')


def test_encoded_card_checks_source_borders_independently_of_template(tmp_path):
    import cv2
    import numpy as np
    layout = V.live_card_layout('contrast')
    for background, dirty in [(0, False), (238, True)]:
        frame = np.full((1280, 720, 3), background, dtype=np.uint8)
        frame[360:830, 44:676] = (95, 140, 180)
        if dirty:
            frame[360:830, 44:80] = 0
        path = tmp_path / ('bad.mp4' if dirty else 'good.mp4')
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 12, (720, 1280))
        assert writer.isOpened()
        for _ in range(12):
            writer.write(frame)
        writer.release()
        if dirty:
            with pytest.raises(ValueError, match='黑色'):
                V.verify_render(path, layout)
        else:
            result = V.verify_render(path, layout)
            assert result['render_checks']['black_edge_hits'] == 0
            assert result['render_checks']['black_edge_scope'] == 'source_window'
