import sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'linyuan/fc'),str(root/'linyuan')]
import index as fc


def test_recovery_output_holds_apply_to_actual_file_and_cached_inventory():
    for sha,reason in fc.REVIEWED_OUTPUT_ERRORS.items():
        assert fc.artifact_quality_error(dict(fingerprints=dict(sha256=sha)))==reason
        assert fc.inventory_publication_error(dict(sha256=sha),{}, {})==reason
        assert fc.inventory_publication_error(dict(sha256=sha,fingerprints={}),{}, {})==reason


def test_hold_does_not_follow_mother_or_slug():
    held='ddb75759ed0be87a1148b0bd6cbf55297892af09f821c058cd42b9c0e5ae0603'
    assert held in fc.REVIEWED_OUTPUT_ERRORS
    assert not fc.reviewed_output_error(dict(slug='ly-1104-de4dbd',source_sha256=held,
                                              fingerprints=dict(sha256='1'*64)))
