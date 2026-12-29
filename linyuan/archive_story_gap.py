"""Recover unread story proposals from original ASR. No review or release grants."""
import math
import re

import editorial_policy as editorial
import publishing_experiment as story
from publication_fingerprints import transcript_duplicate
from source_selection import boundary_error, sentence_units
from story_event_proposals import additional


def _span(cues, pick):
    a, b = pick['start'], pick['end']
    if type(a) is not int or type(b) is not int or not 0 <= a <= b < len(cues):
        raise ValueError('Invalid archive cue indices')
    lo, hi = cues[a]['start'], cues[b]['end']
    if not 0 <= lo < hi or not math.isfinite(hi):
        raise ValueError('Invalid archive cue timestamps')
    return lo, hi


_WHEN = re.compile(r'那时|小时候|当时|以前|过去|昨天|前天|去年|有一次|当年|那年|我记得|有一年|[零一二三四五六七八九0-9]{2,4}年')
_ACTION = re.compile(r'我(?:们)?[^。？！!?]{0,24}(?:买|卖了|去了|去过|碰到|开了|见过|出差|工作|调研了|投资了|遇到|旁边说|打电话|走了|参观|上班|进了|卖过|亲身参与|取出|投过|考察|拿了|见到)')
_DETAIL = re.compile(r'商店|工厂|公司|银行|股票|行业|出差|调研|大学|家里|[一二两三四五六七八九十百千万亿0-9]+(?:个|块|辆|次|年|趟|台|笔|家|元|天|倍|万|亿)')


def _event(text):
    # Only nominate concrete recollections. The ordinary story reader judges
    # speaker, event, supporting detail and whether the passage stands alone.
    return (_WHEN.search(text) and _ACTION.search(text) and _DETAIL.search(text)
            and not re.search(r'如果我|假如我|假设我|我(?:们)?(?:准备|建议|打算|计划)', text))


def _recollections(cues):
    """Search past the original three-proposal limit for dated first-person turns."""
    units = sentence_units(cues)
    for i, unit in enumerate(units):
        text = unit['text']
        if not (_WHEN.search(text) and _ACTION.search(text)):
            continue
        if re.search(r'主持人|您|请问|假设|如果|假如|(?:您|你)觉得', text):
            continue
        a = unit['start']
        if a and cues[a]['start'] - cues[a-1]['end'] < .16:
            continue
        for j in range(i, min(i + 10, len(units))):
            current = units[j]
            if re.search(r'请问|主持人|林总|您|[？?]$', current['text']):
                break
            b = current['end']
            seconds = cues[b]['end'] - cues[a]['start']
            if seconds > 90:
                break
            tail = j+1 == len(units)
            pause = tail or cues[b+1]['start'] - cues[b]['end'] >= 1.6
            change = not tail and re.search(r'^(?:那么今天|接下来|请问|主持人|林总)|[？?]$', units[j+1]['text'])
            if (pause or change) and j > i and seconds >= 20 and current['text'].endswith(('。','！','!')):
                yield dict(start=a, end=b, selection_method='personal_event_proposal_v1')
                break
            if change or (not tail and cues[b+1]['start'] - cues[b]['end'] > 3):
                break


def _early_questions(cues):
    """Recover informal past-action questions followed by a whole first-person answer."""
    units = sentence_units(cues)
    for i, question in enumerate(units):
        line = question['text']
        if (not re.search(r'^(?:那|那么|请问|啊|嗯|，)*(?:你|您)(?:最初|最早|最开始|第一次|当初|那时|当时|当年|小时候)', line)
                or not line.endswith(('？', '?')) or re.search(r'如果|假设|假如|计划|准备', line)
                or not re.search(r'买|卖|投资|入市|创业|工作|接触|调研', line)):
            continue
        a = question['start']
        for j in range(i+1, min(i+13, len(units))):
            row = units[j]
            b = row['end']
            if (cues[row['start']]['start'] - cues[row['start']-1]['end'] > 3
                    or cues[b]['end'] - cues[a]['start'] > 120):
                break
            tail = j+1 == len(units)
            next_question = not tail and units[j+1]['text'].endswith(('？','?'))
            if not (tail or next_question) or cues[b]['end']-cues[a]['start'] < 20:
                continue
            answer = ''.join(u['text'] for u in units[i+1:j+1])
            if (row['text'].endswith(('。','！','!')) and _event(answer)
                    and not re.search(r'我想问|请问|主持人|广告|下面有请', answer)):
                yield dict(start=a, end=b, selection_method='source_question_answer_v2')
            break


def proposals(cues, reports, source, url, state, inventory):
    """Read same-mother reports containing batch_report, story_selection and cues.

    Only a transcript-bound report can nominate ranges. All reports, including
    different ASR revisions, veto overlapping decisions by elapsed seconds.
    The caller supplies current snapshots and runs normal source rights checks.
    """
    try:
        if (not reports or not cues or not url or source['source_url'] != url
                or source['passed'] is not True or not isinstance(state['published'], dict)
                or not any(p.get('bvid') and p.get('status', 'published') == 'published'
                           for v in state['published'].values() for p in (v.get('parts') or [v]))
                or not isinstance(inventory['artifacts'], list)):
            return []
        sha = source['source_sha256']
        duration = float(source['duration_sec'])
        story.family_metadata(sha, duration)
        transcript = story.digest(cues)
        blocked, prior, unread = [], [], []
        # A later failed production may have tried a new event. Its absence
        # from the current inventory cannot prove the event was never read.
        known = {r['batch_report']['slug'] for r in reports}
        for entry in state.get('dispatched', []):
            failure = entry.get('production_failure_summary') or {}
            context = failure.get('source_context') or {}
            if (entry.get('failed') and entry.get('editorial_profile') == story.TREATMENT
                    and entry.get('slug') not in known
                    and sha in (entry.get('experiment_mother_sha256'), context.get('source_sha256'))):
                return []
        bound = False
        for report in reports:
            batch = report['batch_report']
            ctx = batch['source_context']
            old, review = report['cues'], report['story_selection']
            if (ctx['passed'] is not True or ctx['source_sha256'] != sha
                    or not abs(float(ctx['duration_sec']) - duration) <= .3
                    or review['requested_profile'] != story.TREATMENT):
                return []
            matches = (ctx['source_url'] == url and review.get('transcript_sha256') == transcript
                       and story.digest(old) == transcript)
            bound |= matches
            candidates = review['candidates']
            prior.extend(_span(old, p) for p in candidates)
            blocked.extend(_span(old, p) for p in review['selected'])
            blocked.extend(_span(old, p) for p in review.get('excluded_published', []))
            read = {i for call in review.get('calls', []) for i in call['indices']}
            read.update(r['index'] for r in review.get('rejected', []))
            budget = {r['index'] for r in review.get('unresolved', [])
                      if r.get('error') == 'selection_budget_exhausted'} - read
            for i, pick in enumerate(candidates):
                if i not in budget:
                    blocked.append(_span(old, pick))
                elif matches and pick.get("selection_method") == "source_question_answer_v2":
                    unread.append((i, pick))
        if not bound:
            return []
        stock = [p for r in inventory['artifacts'] for p in r['parts'] if p['status'] == 'verified']
        for part in stock:
            if part.get('source_sha256') == sha:
                spans = editorial.intervals(part.get('segments'))
                if not spans:
                    return []
                blocked.extend(spans)
        from produce_cn import story_selection_inputs, transcript_fingerprints, transcript_ngram_fingerprints
        result = []
        events = list(_early_questions(cues)) + additional(cues, []) + list(_recollections(cues))
        for i, pick in unread + [(None, p) for p in events]:
            lo, hi = _span(cues, pick)
            if (hi > duration or not max(20, editorial.MIN_SECONDS) <= hi-lo <= 330
                    or any(min(hi, b) - max(lo, a) > .3 for a, b in
                           (blocked + prior if i is None else blocked))):
                continue
            text = ''.join(c['text'] for c in cues[pick['start']:pick['end']+1])
            if (not _event(text) or editorial.transcript_integrity_error(text)
                    or boundary_error(cues, pick)
                    or not story_selection_inputs(cues, [pick], source, url, state)[0]):
                continue
            fp = dict(transcript_simhash=transcript_fingerprints(text),
                      transcript_ngrams=transcript_ngram_fingerprints(text))
            if any(transcript_duplicate(fp, p.get('fingerprints')) for p in stock):
                continue
            # Never carry an old verdict, title, or proof into a fresh review.
            result.append(dict(start=pick['start'], end=pick['end'], score=7,
                               selection_method=pick['selection_method'],
                               gap_origin='event' if i is None else 'budget', gap_index=i,
                               reason='原始连续片段尚未评选，须独立审核事件、细节及完整性'))
            blocked.append((lo, hi))
        return result
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
        return []
