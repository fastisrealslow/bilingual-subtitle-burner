"""Preserve native-pixel framing around recurring source headings."""
import re


def frequent_boxes(evidence, *, clipped=False):
    # A source heading can sit between two vertically stacked video panels.
    # After zooming in, only the bottom half of the characters may be left.
    candidates=[]
    for r in evidence:
        x,y,b,d=r['rect']
        if r.get('frame') is None or not (0<=x<b<=1 and 0<=y<d<=1):continue
        chars=re.sub(r'\W+','',r.get('text') or '')
        score=float(r.get('confidence') or 0)
        if clipped:
            if not (y<=.005 and .10<d-y<=.19 and b-x>=.50 and len(chars)>=3 and score>=.55):continue
        elif not (b-x>=.55 and .015<=d-y<=.065 and len(chars)>=8 and score>=.9):
            continue
        candidates.append((r['frame'],chars,(x,y,b,d)))
    boxes=[]
    for _,text,box in candidates:
        nearby={i:r for i,t,r in candidates if (clipped or text==t)
                and max(abs(a-b) for a,b in zip(box,r))<=.012}
        if len(nearby)<5:continue
        coords=list(zip(*nearby.values()))
        combined=(min(coords[0]),min(coords[1]),max(coords[2]),max(coords[3]))
        if combined not in boxes:boxes.append(combined)
    return boxes
