"""Retry selected stories without substituting newly classified candidates.

The queue contains coordinates, not title overrides or release approvals.
The current source reader must independently propose the exact whole answer.
"""
import json
import re
from pathlib import Path

from publishing_experiment import digest,validate_choices,MIN_MOTHER_SECONDS,VERSION
from story_market_subject import market_event


def task(slug):
    rows=json.loads(Path(__file__).with_name('story_replay_queue.json').read_text())
    alternate=json.loads(Path(__file__).with_name('story_alternates.json').read_text())
    if set(alternate)&set(rows):raise ValueError('ambiguous replay identity')
    rows.update(alternate)
    # A retry number identifies an attempt, never new editorial evidence.
    attempt=re.fullmatch(r'(.+?)(?:-p([12]))?-r([2-9])',slug)
    single=attempt and attempt[2]
    if attempt:slug=attempt[1]
    if single:index=int(single)-1
    if slug not in rows:
        raise ValueError('没有对应的现场故事重试任务')
    if single:
        if len(rows[slug]['ranges'])!=2:raise ValueError('须对应原批次的两个独立选段')
        return dict(rows[slug],ranges=[rows[slug]['ranges'][index]])
    return rows[slug]


def select_ranges(row,source,url,cues,proposals):
    if (source.get('passed') is not True or not url or url!=row['url']
            or source.get('source_sha256')!=row['sha']
            or not MIN_MOTHER_SECONDS<=float(source.get('duration_sec') or 0)<=5400
            or not 1<=len(row['ranges'])<=2):
        raise ValueError('重试任务母片、来源或时长不符')
    if 'reference_sha' in row:
        from same_event import select
        if row['reference_sha']==row['sha'] or len(row['ranges'])!=1:
            raise ValueError('alternative needs a distinct source and a single answer')
        return [select(cues,row['ranges'][0])],[]
    selected=[]
    rejected=[]
    for r in row['ranges']:
        try:
            matches=[p for p in proposals if p.get('selection_method')=='source_question_answer_v2'
                     and cues[p['start']]['start']==r['start'] and cues[p['end']]['end']==r['end']]
            if len(matches)!=1:raise ValueError('本次选段没有独立复现原始完整问答')
            pick=matches[0]
            text=''.join(c['text'] for c in cues[pick['start']:pick['end']+1])
            if digest(text)!=r['text_sha']:raise ValueError('原文指纹已变化')
            if any(r['start']<cues[p['end']]['end'] and r['end']>cues[p['start']]['start']
                   for p in selected):raise ValueError('指定选段重叠')
            subject,event,detail=r['quotes']
            candidate=market_event(cues,dict(pick,story_selection=dict(kind=r['kind'],
                version=VERSION,transcript_sha256=r['text_sha'],subject_quote=text[slice(*subject)],event_quote=text[slice(*event)],
                detail_quote=text[slice(*detail)])))
            validated=validate_choices(cues,[pick],dict(choices=[
                dict(candidate['story_selection'],index=0)]))
            selected.extend(validated)
        except ValueError as exc:
            rejected.append(dict(start=r['start'],end=r['end'],reason=str(exc)))
    return selected,rejected
