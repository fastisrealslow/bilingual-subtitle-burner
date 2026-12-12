"""Locate one sustained appearance for independent source verification."""

def sustained_span(rows):
    spans = []
    first = last = None
    count = 0
    for timestamp, matched in rows:
        if not matched or (last is not None and not 0 < timestamp - last <= 2.5):
            first = last = None
            count = 0
        if matched:
            if first is None:
                first = timestamp
            last = timestamp
            count += 1
            if count >= 10 and last - first >= 20:
                spans.append((first, last))
    return max(spans, key=lambda pair: pair[1]-pair[0], default=None)


def confirmed(verdict, times, gate):
    return (len(times) == 6 and times[-1] - times[0] >= 20
            and all(b > a for a, b in zip(times, times[1:]))
            and sorted(verdict.get('same_person_frames', [])) == list(range(1, 7))
            and not verdict.get('different_person_frames')
            and gate(verdict, 6))
