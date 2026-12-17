from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import replay_evidence as evidence
from historical_queue import PLAN, task


def test_column_needs_distinct_frames():
    rows = [dict(frame=i,text='投资董事长',confidence=.9,rect=[.732,.105,.754,.409]) for i in range(3)]
    assert not evidence.repeated_columns(rows[:2]*3)
    assert evidence.repeated_columns(rows)[0][0] < .732
    assert not evidence.repeated_columns([dict(r,confidence=.6) for r in rows])


def test_original_pixels_only_for_static_tracking():
    proof = dict(passed=True,first_crop=[162,162,474,352],last_crop=[162,162,474,352],
                 frames=4094,framing=dict(held_frames=4093,cut_frames=[],pan_frames=0))
    def crop():
        return evidence.still_crop({1:(None,proof)},[(436,572)],1006,576)
    assert crop() == 'crop=474:352:162:162'
    proof['framing']['cut_frames'] = [321]
    assert not crop()


def test_notes_bound_to_mother_interval_and_quote():
    for row in PLAN:
        assert task(row['previous_child']) == row
    key = next(r['source_sha256'] for r in PLAN if r['slug'].endswith('9245a4'))
    notes = evidence.recognition_notes(key,669,863,'一股都没有')
    assert len(notes)==1 and notes[0]['sensevoice']==notes[0]['paraformer']==2
    assert not evidence.recognition_notes(key,800,863,'一股都没有')
    assert not evidence.recognition_notes('other',669,863,'一股都没有')
    assert not evidence.recognition_notes(key,669,863,'其他')
