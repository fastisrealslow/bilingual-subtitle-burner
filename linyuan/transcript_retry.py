"""Replay exact, source-selected questions. A request never carries an approval."""
from hashlib import sha256
import json
from pathlib import Path
import time

from historical_sections import discovery_state, fingerprint, fresh
from source_selection import boundary_error


def request(slug):
    plan=json.loads(Path(__file__).with_suffix('.json').read_text())
    if slug not in plan:raise ValueError('Unknown transcript retry')
    return plan[slug]


def select_bound(cues, candidates, row, report, url, state, inventory, now):
    digest=report.get('source_sha256')
    if (not url or row['url']!=url or not digest or row['source_sha256']!=digest
            or report.get('passed') is not True or not state or not state.get('published')
            or not inventory.get('artifacts') or not 0<=now-inventory.get('updated_at',0)<10800
            or not 1<=len(row['ranges'])<=2):
        raise ValueError('字幕重试原片、来源、台账或库存无效')
    ledger=discovery_state(state,inventory,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(now)))
    picks=[]; blocked=[]; issues=[]
    for r in row['ranges']:
        lo,hi=r['start'],r['end']
        found=[p for p in candidates if p.get('selection_method')=='source_question_answer_v2'
               and cues[p['start']]['start']==lo and cues[p['end']]['end']==hi]
        why='原文选择器未唯一命中'
        if len(found)==1:
            pick=found[0]
            text=''.join(c['text'] for c in cues[pick['start']:pick['end']+1])
            why='选段文字已变化'
            if sha256(text.encode()).hexdigest()==r['text_sha']:
                why=boundary_error(cues,pick)
                if not why and not fresh(cues,pick,digest,url,ledger,blocked,fingerprint):
                    why='命中历史、库存或同批重复'
                if not why:
                    picks.append(pick);blocked.append((lo,hi))
                    continue
        issues.append(dict(start=lo,end=hi,reason=why))
    return picks,issues


def verify_result(cues,picks,row):
    if not picks:raise ValueError('字幕重试无有效段，禁止替补')
    for p in picks:
        text=''.join(c['text'] for c in cues[p['start']:p['end']+1])
        if (p.get('selection_method')!='source_question_answer_v2'
                or not any((r['start'],r['end'],r['text_sha'])==
                           (cues[p['start']]['start'],cues[p['end']]['end'],sha256(text.encode()).hexdigest())
                           for r in row['ranges'])):
            raise ValueError('字幕重试选段已改变，禁止替补')
