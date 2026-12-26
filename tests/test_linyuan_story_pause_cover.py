"""Additional natural frames must be inside the retained story, with full checks."""
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import produce_cn as producer


def test_pause_windows_are_bounded_and_speech_is_unchanged():
    rows = [dict(start=x, end=x+1) for x in [2, 10, 11.5, 14, 18, 19.5, 21, 25, 27, 32, 44]]
    gaps = producer.story_pause_windows(rows, 10, 33)
    assert len(gaps) == 3
    assert all(10 < a < b < 33 and not any(
        row['start'] < b and a < row['end'] for row in rows) for a,b in gaps)
    assert producer.story_pause_windows(rows[:1], 0, 5) == []


@pytest.mark.parametrize("success", [False, True])
def test_only_an_independently_passing_native_scene_is_accepted(tmp_path, monkeypatch, success):
    calls = []
    def render(src, start, end, title, speaker, path, **options):
        assert src == 'mother' and options['style'] == 'scene'
        assert options['clean_scene_crop'] and not options['allow_editorial_fallback']
        assert not options.get('adjacent_to') and not options.get('video_filter')
        calls.append((start,end))
        if len(calls) < 2 or not success:
            raise producer.VisualQualityError('来源文字')
    monkeypatch.setattr(producer, 'make_cover', render)
    def attempt():
        return producer.make_new_video_cover('mother', None, [(10,30)], '', '林园',
            tmp_path/'cover.jpg', retained_only=True, allow_editorial_fallback=False,
            story_cues=[dict(start=10,end=18),dict(start=20,end=30)])
    if success:
        assert attempt() == ('scene', None)
    else:
        with pytest.raises(producer.VisualQualityError, match='来源文字'):
            attempt()
    assert calls == [(10,30), (18.1,19.9)]
