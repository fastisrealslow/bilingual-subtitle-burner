"""Find independent, continuous argument candidates in previously used sources.

This is candidate discovery only. Never replace an old boundary or promote a
candidate to verified stock. The usual speaker, argument and media gates apply.
"""
import re

import editorial_policy as editorial
import keynote_proposals as keynote
import source_selection as selection
from publication_fingerprints import find_transcript_duplicate

TOPIC = re.compile(selection.SPOKEN_SUBJECT.pattern +
    r'|茅台|白酒|白马股|片仔癀|五粮液|房地产|赚钱|风险|基金|行业|利率|指数|股东|资本市场|创新药|养老|资产|产品|现金流|利润|生意')
REASON = re.compile(r'因为|原因|举个例子|比如|举例|比方|为什么|如果|当时|过去|举一个例子')
CONCLUSION = re.compile(r'所以|因此|总之|归根|就是这样|这就是|结论|我的观点|我认为|我觉得|我的看法|我的意思|我的判断|我的理解|我的体会')
DEPENDENT = re.compile(r'^(?:第[一二三四五]+个|对[，,]|我估计这|并且|或者|尤其|并且|他|对好|那|这|但|而|还有|就|也|比如|再一个|另外一个|包括|就是说|其实这个)')
CONTINUES = re.compile(r'^(?:因为|所以|因此|但是|例如|比如|第二|第三|还有|而且|也就是说|也就是|换句话|或者|如果|然后)')


def historical(state, url, slug, digest):
    key = editorial.source_key(url) if url else None
    if not key or not digest:
        return False
    for entry in state.get('dispatched', []):
        if not entry.get('source_url') or editorial.source_key(entry['source_url']) != key:
            continue
        prior = (entry.get('production_failure_summary') or {}).get('source_context') or {}
        if entry.get('slug') != slug or prior.get('source_sha256') == digest:
            return True
    return any(p.get('source_sha256') == digest for item in state.get('published', {}).values()
               for p in item.get('parts') or [item])


def fresh(cues, pick, digest, url, state, blocked, fingerprint):
    a, b = cues[pick['start']]['start'], cues[pick['end']]['end']
    if any(min(b, hi) > max(a, lo) for lo, hi in blocked):
        return False
    meta = dict(source_sha256=digest, segments=[dict(start=a, end=b)])
    if editorial.source_reuse_error(meta, url, state):
        return False
    text = ''.join(c['text'] for c in cues[pick['start']:pick['end']+1])
    return not find_transcript_duplicate(fingerprint(text), state)


def proposals(cues, digest, url, state, blocked, fingerprint, limit=2):
    """Search whole sentences, never concatenate across a prior publication."""
    if not (url and re.fullmatch('[a-f0-9]{64}', digest or '') and state.get('published')):
        return []
    units = selection.sentence_units(cues)
    options = []
    for i, first in enumerate(units):
        text = first['text']
        topics = set(TOPIC.findall(text))
        if not topics or DEPENDENT.search(text) or not keynote.opening_allowed(text):
            continue
        a = first['start']
        for j in range(i+1, len(units)):
            last = units[j]
            b = last['end']
            seconds = cues[b]['end'] - cues[a]['start']
            if (seconds > 330 or selection.question_unit(last['text'])
                    or selection.TRANSITION.search(last['text'])
                    or selection.HOST_BRIDGE.search(last['text'])
                    or selection.OUTRO.search(last['text'])):
                break
            if seconds < 120 or j-i < 3 or selection.unresolved_question_tail(last['text']):
                continue
            end = ''.join(u['text'] for u in units[j-1:j+1])
            if (not CONCLUSION.search(end) or not selection.STOP.search(last['text'])
                    or re.search(r'林总|林老师|请教|您|接下来|下面我们|谢谢|[？?]', last['text'])
                    or selection.INCOMPLETE_TAIL.search(last['text'])):
                continue
            if j+1 < len(units) and CONTINUES.search(units[j+1]['text']):
                continue
            middle = ''.join(u['text'] for u in units[i+1:j])
            if (not REASON.search(middle) or not any(t in middle and t in end for t in topics)
                    or re.search(r'刚才我们说|前面说过|刚才提到|另外一个问题|接下来请|我再问', middle)):
                continue
            # Rank a clean handover above an internal closing statement.
            handover = j+1 == len(units) or selection.question_unit(units[j+1]['text'])
            options.append((not handover, abs(seconds-180), a, b, text))
    picks = []
    occupied = list(blocked)
    for _, _, a, b, text in sorted(options)[:80]:
        pick = dict(start=a, end=b, score=7, selection_method='historical_argument_v1',
                    reason='同一主题的连续原句，含理由和结论，待独立观点、身份与画面审核')
        if not fresh(cues, pick, digest, url, state, occupied, fingerprint):
            continue
        if (keynote.proposal_error(cues, text, a, b)
                or any(c['end'] <= c['start'] for c in cues[a:b+1])):
            continue
        picks.append(pick)
        occupied.append((cues[a]['start'], cues[b]['end']))
        if len(picks) >= limit:
            break
    return picks


def discovery_state(state, inventory, now):
    # Stock is evidence for exclusion only. Never represent it as a publication
    # to the publisher or to the final acceptance gates.
    ledger = dict(state['published'])
    for record in inventory['artifacts']:
        if (record.get('expires_at') or '') <= now:
            continue
        for n, part in enumerate(record.get('parts') or []):
            if part.get('status') != 'verified':
                continue
            key = 'stock-%s-%s-%s' % (record.get('run_id'), record.get('slug'), n)
            ledger[key] = dict(bvid=key, fingerprints=part.get('fingerprints'),
                               source_sha256=part.get('source_sha256'),
                               source_segments=part.get('segments'))
    return dict(published=ledger)


def fingerprint(text):
    from produce_cn import transcript_ngram_fingerprints, transcript_fingerprints
    return dict(transcript_ngrams=transcript_ngram_fingerprints(text),
                transcript_simhash=transcript_fingerprints(text))


def discover(cues, digest, url, state, inventory, existing, now):
    """Preserve existing viable long choices and all verified stock intervals."""
    if not state.get('published') or not isinstance(inventory.get('artifacts'), list):
        return []
    history = discovery_state(state, inventory, now)
    blocked = [(cues[p['start']]['start'], cues[p['end']]['end']) for p in existing
               if cues[p['end']]['end'] - cues[p['start']]['start'] >= 120
               and fresh(cues, p, digest, url, history, (), fingerprint)]
    return proposals(cues, digest, url, history, blocked, fingerprint)
