from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import editorial_policy as e
import keynote_proposals as k


def test_repeated_subject_incompatible_comparisons_are_not_silently_reversed():
    text='需求量远远大于供给，甚至需求量是正是供给的一个零头。'
    error=e.transcript_integrity_error(text)
    assert error and e.transcript_integrity_error('供应量大于需求量甚至供应量只是需求量的零头')
    for clean in ['需求量远远大于供给，甚至供给只是需求量的零头。',
                  '需求量大于供给，过去需求量是供给的零头。',
                  '需求量远远大于供给，甚至需求量是供给的两倍。',
                  '需求量远远大于供给，甚至需求量不是供给的零头。']:
        assert not e.transcript_integrity_error(clean)
    c=[dict(text=t,start=i*12,end=i*12+11) for i,t in enumerate([text[:15],text[15:],'换个角度看。'])]
    failure=dict(stage='part-quality',part=1,reason=error,retryable=False)
    assert k.disjoint_retry_ranges(c,[dict(start=0,end=1)],[failure])==((0,1),)
    assert not k.disjoint_retry_ranges(c,[dict(start=2,end=2)],[failure])
    assert not k.disjoint_retry_ranges(c,[dict(start=0,end=1)],[dict(failure,retryable=True)])
