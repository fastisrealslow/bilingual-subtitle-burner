from pathlib import Path
import sys
import hashlib
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from published_sections import occupied


def hashes(t):
    return sorted({hashlib.blake2b(t[i:i+5].encode(),digest_size=8).hexdigest() for i in range(len(t)-4)})


def trial(missing=False,short=False):
    c=[dict(start=5*i,end=5*i+4,text=''.join(chr(0x4e00+10*i+j) for j in range(10))) for i in range(38)]
    fingerprints=hashes(''.join(t['text'] for t in c[14:19]))
    if missing:fingerprints.append('deadbeefdeadbeef')
    if short:fingerprints=fingerprints[:10]
    state=dict(published=dict(old=dict(bvid='old',fingerprints=dict(transcript_ngrams=fingerprints))))
    return occupied(c,(0,37),state,hashes,lambda t:[])


def test_contained_excerpt_with_both_context_margins():
    assert trial()==(12,20)


def test_partial_or_weak_anchors_keep_the_full_exclusion():
    assert trial(missing=True)==(0,37)
    assert trial(short=True)==(0,37)


def test_short_original_stays_excluded():
    assert occupied([dict(start=0,end=55)],(0,0),{},None,None)==(0,0)


def test_question_has_an_explicit_subject_and_verb():
    from keynote_proposals import opening_allowed
    assert opening_allowed('那么我们应该研究什么？')
    assert opening_allowed('那么，我们应该研究什么行业呢？')
    assert not opening_allowed('那么我们应该研究这个吗？')
    assert not opening_allowed('那么我们应该研究什么，刚才他说过。')
    assert not opening_allowed('那么我们刚才说的那几个怎么办？')
