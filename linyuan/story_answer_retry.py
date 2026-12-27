"""Last-resort whole answers from a rejected on-camera story.

Only original contiguous cues can be proposed. This module does not accept
media, certify the speaker, edit a transcript or approve an editorial claim.
"""
import re
import time

import editorial_policy as editorial
import publishing_experiment as story
from source_selection import boundary_error, question_unit, sentence_units
from story_turn import framing_failure


def picture_blocked(error, start, end):
    """Only measured tracker failures, never an editorial, cover or service error."""
    if not isinstance(error, ValueError):
        return False
    if str(error) == '该镜头未核实林园，不能切换到其他人':
        return True
    if not str(error).startswith('整段取景预检：源 '):
        return False
    at = framing_failure(str(error))
    return at is not None and start <= at < end


def _same_subject(old, new):
    if old['kind'] != new['kind']:
        return False
    if old['kind'] == 'personal_story':
        return old['subject_quote'] == new['subject_quote']
    names = story.title_focus(old)['subjects']
    return (len(names) == 1 and names == story.title_focus(new)['subjects']
            and names[0] in new['subject_quote'] and names[0] in old['subject_quote'])


def candidate(cues, pick):
    """A complete question, a self-contained answer and optionally a new turn."""
    old = pick.get('story_selection') or {}
    if (pick.get('selection_method') != 'source_question_answer_v2' or pick.get('field_dialogue')
            or set(old) != {'kind','version','subject_quote','event_quote','detail_quote','transcript_sha256'}
            or old['version'] != story.VERSION or old['kind'] not in ('company_case','personal_story')
            or not 0 <= pick['start'] < pick['end'] < len(cues)):
        return
    offset = pick['start']
    rows = cues[offset:pick['end']+1]
    text = ''.join(c['text'] for c in rows)
    if (old['transcript_sha256'] != story.digest(text)
            or any(text.count(old[k]) != 1 for k in ('subject_quote','event_quote','detail_quote'))
            or story.future_holding_subject(old['subject_quote'])):
        return
    units = sentence_units(rows)
    if len(units) < 3:
        return
    question = units[0]['text']
    if (not question_unit(question) or not question.endswith(('。','？','?','！','!'))
            or not re.search('您|请问|请教', question)
            or re.search('假如|如果|前提|除非|仅供|风险|免责声明|不构成', question)):
        return
    first = units[1]
    lo = first['start']
    if rows[lo]['start'] - rows[lo-1]['end'] < .16:
        return
    # Both original pieces of evidence must be entire, separate sentences.
    # Do not choose two sentences out of the middle of a longer answer.
    evidence = {old['event_quote'], old['detail_quote']}
    if len(evidence) != 2 or not evidence.issubset({u['text'] for u in units[1:]}):
        return
    last = max(i for i,u in enumerate(units) if u['text'] in evidence)
    hi = units[last]['end']
    if last + 1 < len(units):
        tail = ''.join(u['text'] for u in units[last+1:])
        # A following host question can share its display cue with a reply.
        # Drop that entire next turn only after a pause and a clear handover.
        if (rows[hi+1]['start'] - rows[hi]['end'] < .16
                or not re.match(r'^[^。！？!?]{2,75}[？?](?:对对|是的|好的|您|请问)', tail)
                or re.search(r'但|不过|其实不|不是|不对|并不|不完全|纠正|更正|风险|除非|条件|前提|仅供|不构成|并非|如果|建议', tail)):
            return
    answer = ''.join(c['text'] for c in rows[lo:hi+1])
    if (not editorial.MIN_SECONDS <= rows[hi]['end'] - rows[lo]['start'] <= 330
            or not answer.endswith(('。','！','!')) or re.search(r'[？?]|您|请问|请教', answer)
            or not re.search('我', answer) or editorial.transcript_integrity_error(answer)
            or any(not r['start'] < r['end'] for r in rows[lo:hi+1])
            or any(a['end'] > b['start'] for a,b in zip(rows[lo:hi],rows[lo+1:hi+1]))):
        return
    proposed = dict(start=lo+offset, end=hi+offset, selection_method='story_complete_answer_v1',
                    reason='原问答取景受阻，按原始句界重新审核完整回答')
    if boundary_error(cues, proposed):
        return
    subject = first['text']
    if not _same_subject(old, dict(kind=old['kind'], subject_quote=subject)):
        return
    choice = dict(index=0, kind=old['kind'], subject_quote=subject,
                  event_quote=old['event_quote'], detail_quote=old['detail_quote'])
    try:
        validated = story.validate_choices(cues, [proposed], dict(choices=[choice]))
    except ValueError:
        return
    if len(validated)==1:
        # The reader must choose its own evidence from scratch.
        return proposed


def reselect(cues, candidate_pick, original, call, path):
    from story_market_subject import market_event
    result = story.choose_stories(cues, [candidate_pick], call, path)
    if not result['selection_completed'] or len(result['selected']) != 1:
        return
    picked = market_event(cues, result['selected'][0])
    old, new = original['story_selection'], picked['story_selection']
    if (_same_subject(old, new)
            and {old['event_quote'], old['detail_quote']} == {new['event_quote'], new['detail_quote']}):
        return picked


def unpublished(cues, proposal, source, url, state, inventory, verified_ranges, preflight, now):
    from historical_sections import discovery_state, fresh, fingerprint
    if (not url or not state.get('published') or not source.get('passed')
            or not re.fullmatch('[a-f0-9]{64}', source.get('source_sha256') or '')
            or not 0 <= now - inventory['updated_at'] < 10800):
        return False
    interval = cues[proposal['start']]['start'], cues[proposal['end']]['end']
    if editorial.verified_stock_duplicate([interval], verified_ranges):
        return False
    ledger = discovery_state(state, inventory, time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(now)))
    return (fresh(cues, proposal, source['source_sha256'], url, ledger, (), fingerprint)
            and preflight(cues, [proposal], source, url, state)[0] == [proposal])


def append_retries(items, pending, select):
    """Append only after every old part was tried. Never renumber an earlier turn."""
    seen = {(a,b) for a,b,_ in items}
    staged = []
    for original, proposal in pending[:2]:
        a,b = proposal['start'], proposal['end']
        if (a,b) in seen:
            continue
        seen.add((a,b))
        picked = select(original, proposal)
        if picked and (picked['start'],picked['end']) == (a,b):
            staged.append((a,b,[dict(picked,start=0,end=b-a)]))
    start = len(items)
    items.extend(staged)
    return set(range(start, len(items)))
