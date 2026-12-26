"""Replay exact, source-selected questions. A request never carries an approval."""
from hashlib import sha256
import json
from pathlib import Path
import time

from historical_sections import discovery_state, fingerprint, fresh
from source_selection import boundary_error


def recovery_layout(parent, *, child=None):
    """A new ordinary answer follows current stock demand, not an old wide quota."""
    import inventory_targets
    prior=parent.get('output_layout','auto')
    # A short answer can originate from a story or weekly mother. Only the
    # new dispatch determines the current format obligations.
    target=parent if child is None else child
    if (prior=='landscape' and inventory_targets.active()
            and not target.get('weekly_full_week')
            and target.get('editorial_profile') in (None,'','baseline')):
        return 'auto'
    return prior


def request(slug):
    plan=json.loads(Path(__file__).with_suffix('.json').read_text())
    if slug not in plan:raise ValueError('Unknown transcript retry')
    return plan[slug]



def refresh_ledger(state, inventory, now, digest, text):
    """Only allow replacing unavailable cross-source renders. Keep every receipt.

    Let the live publisher identify its own repair queue. No usable stock,
    untracked records, same-source intervals or published matches are removed.
    No file, dispatch or delivery is changed.
    """
    from source_supply import fc
    from publication_fingerprints import transcript_duplicate
    repair=set()
    if not fc.source_inventory(state,inventory,ready_parts=repair)['inventory_fresh']:
        raise ValueError('库存复核未完成')
    entries={e['slug']:e for e in fc._latest_dispatches(state)}
    rows=[]; replaced=[]
    current=fingerprint(text)
    for rec in inventory['artifacts']:
        entry=entries.get(rec['slug']) or {}
        kept=[]
        for p in rec.get('parts') or []:
            key=(rec['artifact_id'],p.get('index'),p.get('sha256'))
            if (key in repair and p.get('sha256') and p.get('source_sha256')
                    and p['source_sha256']!=digest and p.get('status')=='verified'
                    and not entry.get('publication_quarantined')
                    and not fc.automatic_cover_policy_current(p,now)
                    and not fc.editorial.framing_hold(p)
                    and (not fc.portrait_release_ready(p) or not fc.final_person_verified(p))
                    and transcript_duplicate(current,p.get('fingerprints'))):
                replaced.append(key)
            else:
                kept.append(p)
        rows.append(dict(rec,parts=kept))
    if replaced: print('[旧版成片] 仅重制不可排期的同内容旧版，保留台账与可用库存',[(a,i) for a,i,_ in replaced],flush=True)
    return discovery_state(state,dict(inventory,artifacts=rows),time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(now)))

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
                active=ledger
                if (not why and inventory.get('quality_gate_version') and
                        not fresh(cues,pick,digest,url,ledger,blocked,fingerprint)):
                    active=refresh_ledger(state,inventory,now,digest,text)
                if not why and not fresh(cues,pick,digest,url,active,blocked,fingerprint):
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


def duplicate_result(slug, row, rejected):
    # A normal dedup is terminal only for these exact requested intervals.
    # No inference outage and no verdict on other portions of the source.
    if (not rejected or len(rejected)!=len(row['ranges'])
            or any(r.get('reason')!='命中历史、库存或同批重复' for r in rejected)
            or [(r['start'],r['end']) for r in rejected]!=[(r['start'],r['end']) for r in row['ranges']]):
        return
    return dict(slug=slug,accepted=0,accepted_finals=[],selection_completed=True,
                retryable=False,rejected=[dict(stage='part-quality',part=i,category='duplicate',
                  error_type='TranscriptDuplicate',retryable=False,
                  **r)
                  for i,r in enumerate(rejected,1)])


def replacement_view(inventory, state, slug, digest):
    """During an in-place layout repair, only the single quarantined self receipt is replaceable."""
    from source_supply import fc
    entry=next((e for e in fc._latest_dispatches(state) if e.get('slug')==slug),{})
    old=entry.get('quality_reprocess_artifact_id')
    if (not old or slug in state.get('published',{}) or not entry.get('reprocessing_quality')
            or entry.get('uploading') or entry.get('publication_quarantined') or not digest):
        return inventory
    rows=[]
    for rec in inventory['artifacts']:
        parts=rec.get('parts') or []
        if rec.get('slug')==slug and rec.get('artifact_id')==old and len(parts)==1:
            part=parts[0]
            proof=part.get('final_live_identity') or {}
            if (part.get('status')=='verified' and part.get('source_sha256')==digest
                    and part.get('sha256') and proof.get('media_sha256')==part['sha256']
                    and proof.get('primary_scope')=='fixed_equal_interview_pane'
                    and not fc.portrait_release_ready(part)
                    and not fc.automatic_cover_policy_current(part,time.time())
                    and not fc.editorial.framing_hold(part)):
                print('[同稿重制] 仅替换本稿已隔离的不兼容竖版',old,flush=True)
                continue
        rows.append(rec)
    return dict(inventory,artifacts=rows)
