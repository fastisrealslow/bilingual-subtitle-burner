"""Find intermittent account marks on the source plate, even when they move."""
import re
import unicodedata


def account_marks(rows, *, shot_local=False):
    tracks = {}
    for row in rows:
        if not row.get('confidence', 0) >= .94:
            continue
        text = unicodedata.normalize('NFKC', row['text']).strip()
        if not re.fullmatch(r'@[\w.-]{3,32}', text):
            continue
        tracks.setdefault(text, {})[row['frame']] = tuple(row['rect'])
    return list(dict.fromkeys(box for frames in tracks.values()
                              if shot_local or len(frames) >= 2 for box in frames.values()))
