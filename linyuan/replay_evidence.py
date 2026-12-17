"""Source observations for framing and independent transcript review."""
import json
from pathlib import Path


def repeated_columns(rows):
    columns = []
    for r in rows:
        if len(r.get('rect', ())) != 4 or len(r.get('text', '')) < 3:
            continue
        x,y,u,v = r['rect']
        if (float(r.get('confidence') or 0) >= .75 and 0 <= x < u <= 1
                and 0 <= y < v <= 1 and u-x <= .055 and v-y >= .13
                and 'frame' in r):
            columns.append(r)
    result = set()
    for row in columns:
        near = [r for r in columns if all(abs(a-b) <= .012
                for a,b in zip(row['rect'],r['rect']))]
        if len({r['frame'] for r in near}) >= 3:
            x,y,u,v = zip(*(r['rect'] for r in near))
            result.add((max(0,min(x)-.004),max(0,min(y)-.006),
                        min(1,max(u)+.004),min(1,max(v)+.006)))
    return sorted(result)


def still_crop(windows, intervals, width, height):
    """Reuse coordinates only, never sample the resized composition."""
    if len(intervals) != 1 or set(windows) != {1}:
        return ''
    proof = windows[1][1]
    frame = proof.get('framing') or {}
    box = proof.get('first_crop')
    if (proof.get('passed') is not True or not box or len(box) != 4
            or box != proof.get('last_crop') or proof.get('frames',0) < 2
            or frame.get('held_frames') != proof['frames']-1
            or frame.get('pan_frames') != 0 or frame.get('cut_frames') != []
            or frame.get('geometry_reframes') or any(type(i) != int for i in box)):
        return ''
    x,y,w,h = box
    if min(x,y) < 0 or min(w,h) <= 0 or x+w > width or y+h > height:
        return ''
    return f'crop={w}:{h}:{x}:{y}'


def recognition_notes(digest, start, end, text):
    """Additional ASR observations cannot modify subtitles or decide a verdict."""
    if not digest:
        return []
    data = json.loads(Path(__file__).with_name('replay_asr.json').read_text())
    return [row for row in data.get(digest, []) if row['quote'] in text
            and start <= row['window'][0]-2 and end >= row['window'][1]+2]
