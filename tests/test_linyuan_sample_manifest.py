from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from live_tracking import identity_sample_manifest, source_reference_samples


@pytest.mark.parametrize('prefix',['identity','identity_scan','identity_sustained'])
def test_surviving_frames(tmp_path,prefix):
    frames=[tmp_path/f'{prefix}_{n}.jpg' for n in (1,3,4)]
    for frame in frames:frame.write_bytes(frame.name.encode())
    other=tmp_path/'identity_2.jpg'
    other.write_bytes(b'different person')
    identity=dict(same_person_frames=[2],reference_samples=identity_sample_manifest(frames,[2]))
    report=dict(passed=True,visual_identity=identity)
    assert source_reference_samples(tmp_path,report)==frames[1:2]
    frames[1].write_bytes(b'changed')
    assert source_reference_samples(tmp_path,report)==[]
    frames[1].unlink()
    assert source_reference_samples(tmp_path,report)==[]


@pytest.mark.parametrize('malformed',[None, [], [{'index':1,'file':'../identity_1.jpg'}]])
def test_no_unbound_fallback(tmp_path,malformed):
    (tmp_path/'identity_1.jpg').write_bytes(b'wrong')
    assert not source_reference_samples(tmp_path,dict(passed=True,visual_identity=dict(
        same_person_frames=[1],reference_samples=malformed)))


def test_legacy_scan_never_selects_initial_frames(tmp_path):
    for name in ['identity_3.jpg','identity_scan_3.jpg','identity_scan_8.jpg','identity_sustained_3.jpg']:
        (tmp_path/name).touch()
    identity=dict(same_person_frames=[3,8],verified_window_frames=[7,8,9])
    report=dict(passed=True,visual_identity=identity)
    assert [p.name for p in source_reference_samples(tmp_path,report)]==['identity_scan_3.jpg','identity_scan_8.jpg']
    identity['sustained_appearance']=dict(start=45)
    assert [p.name for p in source_reference_samples(tmp_path,report)]==['identity_sustained_3.jpg']
    report['passed']=False
    assert source_reference_samples(tmp_path,report)==[]
