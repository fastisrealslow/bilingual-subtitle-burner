"""Localize a fully evidenced published excerpt for candidate discovery only."""
import hashlib
import re


def occupied(cues, bounds, history, grams, simhash):
    from publication_fingerprints import iter_published_parts, transcript_duplicate
    start,end=bounds
    if cues[end]['end']-cues[start]['start']<90:
        return bounds
    index=[]
    pieces=[]
    for i in range(start,end+1):
        t=re.sub(r'[^0-9A-Za-z\u4e00-\u9fff]+','',cues[i]['text']).lower()
        index.extend([i]*len(t))
        pieces.append(t)
    text=''.join(pieces)
    raw=''.join(c['text'] for c in cues[start:end+1])
    fp=dict(transcript_ngrams=grams(raw),transcript_simhash=simhash(raw))
    positions={}
    for i in range(len(text)-4):
        key=hashlib.blake2b(text[i:i+5].encode('utf-8'),digest_size=8).hexdigest()
        positions.setdefault(key,[]).append(i)
    hits=[]
    for _,part in iter_published_parts(history):
        old=part['fingerprints']
        if not transcript_duplicate(fp,old):continue
        keys=set(old.get('transcript_ngrams') or [])
        # Ambiguous, truncated or only partially matched receipts cannot
        # justify making a previously excluded range available for search.
        if not 12<=len(keys)<96 or not keys.issubset(positions):return bounds
        hits.extend(i for key in keys for i in positions[key])
    if not hits:return bounds
    a,b=index[min(hits)],index[max(hits)+4]
    if cues[b]['end']-cues[a]['start']<12:return bounds
    lo,hi=cues[a]['start']-10,cues[b]['end']+10
    while a>start and cues[a-1]['end']>=lo:a-=1
    while b<end and cues[b+1]['start']<=hi:b+=1
    # remaining_windows also removes any sentence touching these cues.
    return a,b
