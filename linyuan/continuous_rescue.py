"""Propose continuous sentence ranges for fresh review after an ASR objection."""
from bisect import bisect_right
import re

import editorial_policy as editorial
import source_selection as selection
import keynote_proposals as keynote


def _plain(text):
    return re.sub(r'[\W_]', '', text).casefold()


def _blocked(cues, first, last, issues):
    """Find every occurrence, including overlaps and quotes spanning cue edges."""
    chunks = []
    ends = []
    total = 0
    for i in range(first, last + 1):
        chunk = _plain(cues[i]['text'])
        chunks.append(chunk)
        total += len(chunk)
        ends.append(total)
    text = ''.join(chunks)
    blocked = set()
    for issue in issues:
        quote = _plain(issue) if isinstance(issue, str) else ''
        start = text.find(quote)
        if not quote or start < 0:
            return None
        while start >= 0:
            lo = first + bisect_right(ends, start)
            hi = first + bisect_right(ends, start + len(quote) - 1)
            blocked.update(range(lo, hi + 1))
            start = text.find(quote, start + 1)
    return blocked


def _runs(cues, first, last, blocked):
    # Segment the full track first. A pick edge cannot complete a partial sentence.
    run = []
    for unit in selection.sentence_units(cues):
        a, b = unit['start'], unit['end']
        if b < first:
            continue
        if a > last:
            break
        if (a < first or b > last or not selection.STOP.search(unit['text'])
                or not blocked.isdisjoint(range(a, b + 1))
                or selection.broken_timing_inside_sentence(unit, cues)):
            if run:
                yield run
                run = []
            continue
        if run and cues[a]['start'] - cues[run[-1]['end']]['end'] >= 20:
            yield run
            run = []
        run.append(unit)
    if run:
        yield run


def _independent_speech(cues, units):
    """Try only the original run head. Never mine a punchline inside an answer."""
    if len(units) < 3:
        return
    a, opening = units[0]['start'], units[0]['text']
    if (not keynote.opening_allowed(opening) or selection.refers_to_previous_answer(opening)
            or re.match(r'^(?:才|就|则|否则|而|却|只是|只有|前提|如果|其中|[0-9%％])', opening)):
        return
    if a:
        j = a - 1
        while j > 0 and not selection.STOP.search(cues[j-1]['text']):
            j -= 1
        before = ''.join(c['text'] for c in cues[j:a])
        previous = re.split(r'[。！？!?]', before.rstrip('。！？!?'))[-1]
        if (not selection.STOP.search(before) or selection.question_unit(previous)
                or re.search(r'[？?][”’」』"]?\s*$', before)
                or re.search(r'如果|只要|只有|除非|假如|虽然|前提|百分之|[零〇一二两三四五六七八九十百千万亿0-9]$', previous)):
            return

    # The primary reader owns Q&A. Only embedded reported speech may contain
    # a question here; it must be followed by a substantive sentence.
    substantial = 0
    support = False
    ends = []
    for i, unit in enumerate(units):
        text, b = unit['text'], unit['end']
        if cues[b]['end'] - cues[a]['start'] > 330:
            break
        if (selection.question_unit(text) or selection.HOST_BRIDGE.search(text)
                or (re.search(r'[？?]', text) and not re.fullmatch(
                    r'[^。！？!?]*(?:问|说)[：:][^。！？!?]+[？?]', text))):
            break
        if len(_plain(text)) < 8:
            continue
        substantial += 1
        if i and re.search(r'因为|比如|例如|原因|通过|证据|数据显示', text):
            support = True
            continue
        if (substantial < 3 or not support
                or not re.fullmatch(r'[^。！？!?]+[。！!]', text)
                or selection.INCOMPLETE_TAIL.search(text) or selection.DANGLING_RESTART.search(text)):
            continue
        if i < len(units)-1 and not re.search(r'因此|所以|可见|说明|这就是|可以|结论|结果|总之', text):
            continue
        # Check the actual following source, including a rejected sentence.
        # A qualifier, correction or numerical continuation is not disposable.
        following = ''.join(c['text'] for c in cues[b+1:b+4]).lstrip('啊嗯呃，, ')
        if (re.match(r'但|却|而|不过|只是|如果|只有|除非|前提|条件|其实|不是|不对|相反|否则|'
                     r'才|则|也就是说|换句话|可[是能]|风险|是?因为|所以|因此|[0-9%％]|百分之|[零〇一二两三四五六七八九十百千万亿]+[元倍年万亿]', following)
                or re.search(r'(?:百分之|第|[零〇一二两三四五六七八九十百千万亿0-9])[。！!]$', text)
                or re.match(r'^(?:如果|只要|只有|虽然|假如|除非)', text)):
            continue
        ends.append(b)
    for b in reversed(ends):
        if not keynote.proposal_error(cues, opening, a, b):
            return dict(start=a, end=b, score=7, selection_method='continuous_rescue_v1',
                        reason='连续整句含论述和依据，须重新独立审核')


def _paired_examples(cues, units):
    """Nominate a contiguous example, second case and explicit conclusion.

    Only after both readers failed. Keep rhetorical tags, never detach a
    qualification, and require a new topic after the concluding sentence.
    """
    for i in range(1, len(units) - 3):
        one, two, end, following = units[i:i+4]
        first, second, last = (u['text'] for u in (one, two, end))
        if not (re.match(r'^(?:比如|例如|举个例子)', first)
                and len(_plain(first)) >= 16 and len(_plain(second)) >= 12
                and re.search(r'(?:这个|这就|这些|这都|这也|所以|可见|说明|总之)', last)
                and re.fullmatch(r'[^。！？?!]{8,36}[。!！]', last)
                and re.match(r'^(?:当然[，,]?(?:我们|大家)说|另外[，,]|再说|接下来|下面)', following['text'])):
            continue
        prior = units[i-1]['text']
        if (not re.search(r'[。！!]$', prior)
                or re.search(r'如果|只[要有]|除非|假如|虽然|前提|仅当|条件|风险|百分之|[0-9%％]', prior)
                or re.search(r'但|除非|条件|风险|其实|如果|只[要有]|不对|相反|不过|前提|并非',
                             following['text'])
                or any(selection.question_unit(t) or selection.HOST_BRIDGE.search(t)
                       or selection.INCOMPLETE_TAIL.search(t) or selection.DANGLING_RESTART.search(t)
                       for t in (first, second, last))
                or re.search(r'[？?]', re.sub(r'(?:是吧|对吧)[？?]$', '', first) + second)
                or selection.refers_to_previous_answer(first)):
            continue
        a, b = one['start'], end['end']
        if (not keynote.opening_allowed(first) or keynote.proposal_error(cues, first, a, b)
                or max(cues[j]['start']-cues[j-1]['end'] for j in range(a+1,b+1)) > 5):
            continue
        return dict(start=a, end=b, score=7, selection_method='continuous_rescue_v1',
                    reason='连续举例和结论，须重新独立核对原声与完整观点')


def propose(cues, pick, issues, *, limit=3):
    """Return original cue indices only, never a verdict or inherited approval."""
    if (type(limit) is not int or limit <= 0 or not isinstance(pick, dict)
            or not isinstance(issues, list) or not issues):
        return []
    try:
        editorial.range_seconds(cues, pick)
    except (KeyError, IndexError, TypeError, ValueError):
        return []
    first, last = pick['start'], pick['end']
    blocked = _blocked(cues, first, last, issues)
    if not blocked:
        return []

    ranked = []
    runs = list(_runs(cues, first, last, blocked))
    for run in runs:
        units = list(run)
        while units and (selection.unresolved_question_tail(units[-1]['text'])
                         or selection.INCOMPLETE_TAIL.search(units[-1]['text'])
                         or selection.DANGLING_RESTART.search(units[-1]['text'])):
            units.pop()
        if len(units) < 2:
            continue
        offset = units[0]['start']
        rows = cues[offset:units[-1]['end'] + 1]
        # Use the ordinary reader only to nominate intervals in this clean run.
        # Restore full-track context for attribution, handovers and host premises.
        for candidate in selection.select(rows, limit=None, whole_source=True, prefer_complete=True):
            a, b = offset + candidate['start'], offset + candidate['end']
            proposal = dict(start=a, end=b, score=7, selection_method='continuous_rescue_v1',
                            reason='避开原审核疑句的连续整句候选，须重新独立审核')
            body = [u for u in units if a <= u['start'] and u['end'] <= b]
            if (len(body) < 2 or body[0]['start'] != a or body[-1]['end'] != b
                    or selection.boundary_error(cues, proposal)):
                continue
            try:
                seconds = editorial.range_seconds(cues, proposal)
            except ValueError:
                continue
            text = ''.join(u['text'] for u in body)
            if editorial.transcript_integrity_error(text):
                continue
            # A reason or example helps rank alternatives; it cannot certify them.
            support = bool(re.search(r'因为|所以|比如|例如|举例|原因|如果|说明|证据|数据', text))
            rank = (support, selection.opening_bonus(cues, proposal), len(body), seconds, -a)
            ranked.append((rank, proposal))

    if not ranked:
        for run in runs:
            proposal = _independent_speech(cues, run)
            if proposal:
                seconds = editorial.range_seconds(cues, proposal)
                ranked.append(((seconds, -proposal['start']), proposal))

    if not ranked:
        for run in runs:
            proposal = _paired_examples(cues, run)
            if proposal:
                ranked.append(((editorial.range_seconds(cues, proposal), -proposal['start']), proposal))

    result = []
    for _, item in sorted(ranked, key=lambda pair: pair[0], reverse=True):
        if any(item['start'] <= old['end'] and old['start'] <= item['end'] for old in result):
            continue
        result.append(item)
        if len(result) == limit:
            break
    return result


def _onset(scores):
    # Reframe only after a clean lead-in and two consecutive edge detections.
    for i in range(2, len(scores)-1):
        if (max(scores[i-2:i]) < .70 and min(scores[i:i+2]) >= .70):
            return i
    return None


def corner_onset(plate, tracking, score):
    """Locate a framing change on the actual rejected, uncaptioned plate."""
    import cv2
    count=tracking.get('frames')
    if (tracking.get('passed') is not True or type(count) is not int
            or count<=0 or count!=tracking.get('decoded_frames')
            or count!=tracking.get('encoded_frames') or count!=tracking.get('matched_frames')):
        return None
    cap=cv2.VideoCapture(str(plate))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        if (not 1<=fps<=120 or count!=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                or not 2*editorial.MIN_SECONDS<=count/fps<=330
                or tracking['source_first_frame']!=round(tracking['source_start']*fps)
                or abs(count/fps-tracking['encoded_duration'])>.05):
            return None
        indices=range(0,count,round(fps))
        values=[]
        for idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES,idx)
            ok,frame=cap.read()
            if not ok:
                return None
            values.append(float(score(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY))))
        i=_onset(values)
        if i is not None:
            return dict(time=(tracking['source_first_frame']+indices[i])/fps,
                        frame=indices[i],fps=fps,scores=values,final_quality_approved=False)
    finally:
        cap.release()


def corner_sentence(cues, start, end, when):
    """Do not split a clause, repeat its words elsewhere or join the two sides."""
    for unit in selection.sentence_units(cues):
        a,b=unit['start'],unit['end']
        if (start<a<=b<end and cues[a]['start']<=when<cues[b]['end']
                and selection.STOP.search(unit['text'])):
            return ''.join(c['text'] for c in cues[a:b+1])
