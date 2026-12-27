"""A second crop proposal from real source OCR after a caption rejection."""
from temporal_source_text import changing_text_tracks
import math


def proposed_bands(rows):
    # Form tracks within a line, not across stacked rows of a stationary title.
    # The rendered-output OCR check remains independent and unchanged.
    candidates=[]
    for r in rows:
        box=r.get('rect') or ()
        if (len(box)!=4 or not all(type(x) in (int,float) and math.isfinite(x) for x in box)
                or not 0<=box[0]<box[2]<=1 or not .5<=box[1]<box[3]<=1):
            continue
        candidates.append(r)
    result=[]
    for r in candidates:
        _,top,_,bottom=r['rect']
        close=[q for q in candidates if abs(q['rect'][1]-top)<=.014 and abs(q['rect'][3]-bottom)<=.014]
        if not changing_text_tracks(close):continue
        lo=min(q['rect'][1] for q in close)-.006
        hi=min(1,max(q['rect'][3] for q in close)+.006)
        # Exclude a repeated speaker strap immediately above the changing
        # caption, including the backing strip. Keep all face margins.
        for q in candidates:
            x,y,right,end=q['rect']
            if (not 0<=top-end<=.045 or right-x<.18 or end-y<.015
                    or float(q.get('confidence') or 0)<.8 or len(str(q.get('text') or ''))<3):
                continue
            times={u.get('frame') for u in candidates if type(u.get('frame')) is int
                   and u.get('text')==q.get('text') and abs(u['rect'][1]-y)<.008}
            if len(times)>=3:lo=min(lo,y-.01)
        band=(0,lo,1,hi)
        if band not in result:result.append(band)
    return result


def clipped_caption(rows, tracking, height):
    """Catch source captions cropped to unreadable fragments at the lower edge."""
    if not tracking or not tracking.get('passed') or not height:
        return False
    for _, top, _, bottom in proposed_bands(rows):
        for key in ('first_crop', 'last_crop'):
            crop = tracking.get(key)
            if not crop or len(crop) != 4:
                continue
            _, y, _, h = crop
            # Ignore the 0.006 safety margin on each original caption.
            if y < top * height and (top + .006) * height + 1 < y + h < (bottom - .006) * height:
                return True
    return False


def measured_footer(evidence, height):
    """Distinguish a measured recurring line from a broad edge-text guess.

    Only one changing, highly confident, horizontally centred lower line may
    supply a retry. Preserve the existing proposed_bands safety margin and the
    smallest observed top, including short lines that OCR didn't flag as wide.
    """
    if height<600 or not evidence:return
    lines=proposed_bands(evidence)
    if len(lines)!=1:return
    _,top,_,bottom=lines[0]
    if not .81<=top<bottom<.98 or bottom-top>.12:return
    matching=[]
    for row in evidence:
        l,t,r,b=row['rect']
        if t>=bottom or b<=top:continue
        if not l<=.5<=r:continue
        if (row.get('image_height')!=height or min(t-top,bottom-b)<.003 or
                abs((l+r)/2-.5)>.08 or float(row.get('confidence') or 0)<.90):
            return
        matching.append(row)
    if len({v['frame'] for v in matching})<4 or not changing_text_tracks(matching):return
    if (max(v['rect'][1] for v in matching)-min(v['rect'][1] for v in matching))*height>4:return
    # Never move a safety edge past a measured subtitle, even by rounding.
    edge=math.floor(min(top,min(v['rect'][1] for v in matching)-.006)*height)/height
    return edge,tuple(v['rect'][1]-.015 for v in matching)


def refit(marks, measurement, immutable, *, local_rows=(), height=0):
    """Only replace a known padded caption. Preserve unrelated exclusions."""
    edge,prior=measurement
    # A cut probe can see a different glyph with a one-pixel taller box.
    # Require the same centred line in this frame, not just a nearby y value.
    if local_rows and height>=600 and prior:
        for row in local_rows:
            l,t,r,b=row['rect']
            if (row.get('image_height')==height and l<=.5<=r and abs((l+r)/2-.5)<=.08
                    and .018<=b-t<=.09 and float(row.get('confidence') or 0)>=.90
                    and min(prior)<=t-.015<=max(prior) and t-edge>=.006):
                prior=(*prior,t-.015)
    fixed={tuple(v) for v in immutable}
    return [(0,edge,1,1) if (l==0 and r==1 and b==1 and t<edge and
            (l,t,r,b) not in fixed and any(abs(t-y)<1.e-8 for y in prior))
            else (l,t,r,b) for l,t,r,b in marks]
