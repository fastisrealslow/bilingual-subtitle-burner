"""Find untouched answers only after all stories and all controls failed."""
from collections import Counter


def exhausted_ranges(cues, picks, failures, start, review, requested, initial, active):
    from publishing_experiment import TREATMENT
    from keynote_proposals import disjoint_retry_ranges
    if (type(start) is not int or not 0 < start < len(picks)
            or len(failures) != len(picks)
            or not requested == initial == active == review.get('requested_profile') == TREATMENT
            or review.get('selection_completed') is not True or review.get('retryable') is not False
            or review.get('unresolved') != [] or review.get('selected') != picks[:start]):
        return ()
    def span(row):
        return row.get('start'),row.get('end')
    for i,(pick,failure) in enumerate(zip(picks,failures),1):
        a,b=span(pick)
        if (type(a) is not int or type(b) is not int or not 0<=a<=b<len(cues)
                or bool(pick.get('story_selection')) != (i<=start)
                or failure.get('stage')!='part-quality' or failure.get('part')!=i
                or failure.get('retryable') is not False or not isinstance(failure.get('reason'),str)):
            return ()
        if i<=start and not failure['reason'].startswith('封面生成/人物/角标复检失败：'):
            if not disjoint_retry_ranges(cues,[pick],[dict(failure,part=1)]):return ()
    # Confirm every reviewed range really had its baseline attempt, including
    # candidates excluded by the experiment's separate history comparison.
    original=picks[start:]
    spans=Counter(map(span,original))
    if (Counter(map(span,picks[:start]))-spans
            or spans!=Counter(map(span,review.get('candidates',[])+review.get('excluded_published',[])))):
        return ()
    terminal=[dict(f,part=i) for i,f in enumerate(failures[start:],1)]
    return disjoint_retry_ranges(cues,original,terminal)
