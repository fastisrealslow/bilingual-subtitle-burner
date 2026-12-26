"""Classify actual deliveries without changing their story, source or video identity."""
import math
import re

COLUMN = 'field-dialogue-v1'
STORY = 'field-story-v1'
ARCHIVE = 'verified_story_subtitles'
HEX = re.compile(r'[0-9a-f]{64}')
QUESTION = re.compile(r'您|请问|想问|提问|林总|林老师|你觉得|你怎么看|你认为')
FOLLOW = re.compile(r'^(?:那么?|还有|以及|请问|您|你|是|还是|和|对于|如果|第二|另外)')
THANKS = re.compile(r'^(?:好[的吧]?|谢谢(?:您|林总|老师)?|感谢您)[。！!，]*$')


def _base(meta):
    if (not isinstance(meta, dict) or not isinstance(meta.get('fingerprints', {}), dict)
            or meta.get('render_mode') in (None, '', 'audio_card') or meta.get('content_type') == 'full_interview'
            or meta.get('layout_review_only') or meta.get('preview') or meta.get('publishable') is False
            or meta.get('status', 'verified') != 'verified' or meta.get('speaker', '林园') != '林园'):
        return False
    duration = meta.get('duration_sec')
    video = (meta.get('fingerprints') or {}).get('sha256') or meta.get('sha256')
    return (type(duration) in (float, int) and math.isfinite(duration) and 20 <= duration <= 5400
            and bool(HEX.fullmatch(str(meta.get('source_sha256'))))
            and bool(HEX.fullmatch(str(video))) and meta.get('sha256', video) == video)


def eligible(meta):
    if not isinstance(meta, dict) or meta.get('column') != COLUMN or not _base(meta):
        return False
    proof = meta.get('field_dialogue')
    if (not isinstance(proof, dict) or type(proof.get('version')) is not int or proof['version'] != 1
            or proof.get('source_sha256') != meta['source_sha256']):
        return False
    answer = proof.get('answer_sec')
    if (type(answer) not in (float, int) or not 1 <= answer <= meta['duration_sec'] - 5):
        return False
    if meta.get('editorial_profile') == STORY:
        from publishing_experiment import actual_profile
        if actual_profile(meta) != STORY:
            return False
    if proof.get('basis') == ARCHIVE:
        return (meta.get('editorial_profile') == STORY
                and proof.get('video_sha256') == (meta.get('fingerprints') or {}).get('sha256')
                and bool(HEX.fullmatch(str(proof.get('subtitle_sha256'))))
                and proof.get('subtitle_sha256') == (meta.get('subtitle_text_sha256') or meta.get('subtitle_sha256')))
    return True


def followup(text):
    return (len(text) <= 40 and not re.search('[。！!]', text)
            and (FOLLOW.search(text) or '您' in text))


def opening(rows, duration):
    """Recover a complete addressed question, including consecutive subquestions."""
    from speaker_attribution import named_handoffs
    if any(not t['target'] for t in named_handoffs([r[2] for r in rows])):
        return
    text = ''
    last = None
    for i, (start, end, cue) in enumerate(rows):
        if start > 22 or len(text) > 108:
            break
        text += cue
        if not cue.endswith(('？', '?')):
            continue
        if last is None:
            if (not QUESTION.search(text) or len(text) < 5
                    or re.search('别人问|有人问|问我|我说|我就问|自问|[“”「」]', text)):
                return
        else:
            tail = ''.join(r[2] for r in rows[last+1:i+1])
            if (not followup(tail) or rows[last+1][0] - rows[last][1] > 1.5):
                break
        last = i
    if last is None:
        return
    i = last + 1
    while i < len(rows) and THANKS.fullmatch(rows[i][2]):
        i += 1
    if i >= len(rows):
        return
    answer = rows[i][0]
    reply = ''.join(r[2] for r in rows[i:])
    if (not 1 <= answer <= min(26, duration-8) or len(reply) < 28
            or re.match(r'^(?:下一位|下一个问题|请问|您认为|您怎么看)', reply)):
        return
    return answer


def inspect(meta, directory):
    """Return only the additional fields for a verified delivery or the empty dict.

    Older files remain byte-identical. Never infer dialogue from an ordinary
    title, a requested profile or a question mark in a monologue.
    """
    if not _base(meta):
        return {}
    if meta.get('column') or meta.get('field_dialogue'):
        return (dict(column=COLUMN, field_dialogue=meta['field_dialogue'])
                if eligible(meta) else {})
    if ('dialogue_review_version' in meta or not isinstance(meta.get('segments'), list)
            or meta.get('editorial_profile') != STORY or len(meta['segments']) != 1
            or meta.get('speaker') != '林园'):
        return {}
    from publishing_experiment import actual_profile
    if actual_profile(meta) != STORY:
        return {}
    from clip_index import _timeline
    try:
        answer = opening(_timeline(meta, directory, meta['duration_sec']), meta['duration_sec'])
    except (KeyError, OSError, AttributeError, IndexError, TypeError, ValueError, RuntimeError):
        return {}
    if answer is None:
        return {}
    return dict(column=COLUMN, field_dialogue=dict(version=1, answer_sec=answer, basis=ARCHIVE,
                source_sha256=meta['source_sha256'], video_sha256=meta['fingerprints']['sha256'],
                subtitle_sha256=meta['subtitle_text_sha256']))


def for_slot(meta, plan):
    """Only the reserved slot uses dialogue packaging for a dual-qualified story."""
    if plan and plan.get('planned_column') == COLUMN and eligible(meta):
        return meta
    if meta.get('column') != COLUMN:
        return meta
    return {k: v for k, v in meta.items() if k not in ('column', 'field_dialogue')}


def rank(meta, plan):
    from publishing_experiment import rank as profile_rank, DIALOGUE_SINCE
    base = profile_rank(meta, plan)
    if not plan or plan.get('slot', '')[:10] < DIALOGUE_SINCE:
        return base
    dialogue = eligible(meta)
    if plan.get('planned_column') == COLUMN:
        if dialogue:
            # Prefer new productions with question styling to legacy Q&A footage.
            return -1 if meta['field_dialogue'].get('basis') == ARCHIVE else -2
        return base
    # Preserve a scarce dialogue for the evening within each eligible profile.
    return base + (0.5 if dialogue else 0)
