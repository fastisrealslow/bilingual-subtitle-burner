"""Read only newly dispatched, transcript-bound proposals for a long mother."""
import math

import editorial_policy as editorial
import publishing_experiment as story
from archive_story_gap import _event, _span
from historical_sections import fingerprint
from publication_fingerprints import transcript_duplicate
from source_selection import boundary_error, sentence_units


def receipt(state, slug, source, url):
    if (not slug.startswith('ly-story-gap-') or not url or source.get('passed') is not True
            or source.get('source_url',url)!=url or story.profile()!=story.TREATMENT
            or not isinstance(state.get('published'),dict) or slug in state['published']
            or not any(p.get('bvid') and p.get('status','published')=='published'
                       for entry in state['published'].values() for p in entry.get('parts') or [entry])):
        raise ValueError('缺少有效发布历史、现场任务或原片凭证')
    sha=source['source_sha256']
    story.family_metadata(sha,float(source['duration_sec']))
    matches=[r for r in state['dispatched'] if r.get('slug')==slug]
    if len(matches)!=1:
        raise ValueError('补选任务没有唯一调度回执')
    row=matches[0]
    if (row.get('source_url')!=url or row.get('experiment_mother_sha256')!=sha
            or row.get('editorial_profile')!=story.TREATMENT or row.get('uploading')):
        raise ValueError('补选任务与来源、原片或现场类型不符')
    gap=row.get('archive_gap')
    if (not isinstance(gap,dict) or set(gap)-{'fingerprints','retry_of','correction','recheck_run_id'}!={'version','transcript_sha256','picks'}
            or type(gap['version']) is not int or gap['version']!=1
            or not isinstance(gap['picks'],list) or not gap['picks']):
        raise ValueError('补选回执缺少指定选段或版本无效')
    if 'recheck_run_id' in gap:
        previous=gap.get('retry_of')
        prior=[r for r in state['dispatched'] if r.get('slug')==previous]
        original={k:v for k,v in gap.items() if k not in ('retry_of','recheck_run_id')}
        run=gap['recheck_run_id']
        if (not isinstance(previous,str) or not previous.startswith('ly-story-gap-')
                or previous==slug or len(prior)!=1 or previous in state['published']
                or type(run) is not int or run<=0 or 'correction' in gap
                or type(row.get('recovery_origin_run_id')) is not int or row['recovery_origin_run_id']<=0
                or not row.get('experiment_parent_slug') or prior[0].get('uploading')
                or prior[0].get('production_dispatch_run_id')!=run
                or any(prior[0].get(k)!=row.get(k) for k in ('source_url','experiment_mother_sha256',
                        'editorial_profile','experiment_parent_slug','recovery_origin_run_id','output_layout'))
                or story.digest(prior[0].get('archive_gap'))!=story.digest(original)):
            raise ValueError('复核与原始补选任务或来源不一致')
    elif 'retry_of' in gap or 'correction' in gap:
        retry=gap.get('retry_of')
        proof=gap.get('correction')
        prior=[r for r in state['dispatched'] if r.get('slug')==retry]
        if (not isinstance(retry,str) or not retry.startswith('ly-story-gap-') or retry==slug
                or not isinstance(proof,dict) or proof.get('retry_of')!=retry or len(prior)!=1
                or proof.get('source_sha256')!=sha or proof.get('source_url')!=url
                or not proof.get('corrected_sha256') or retry in state['published']):
            raise ValueError('校对补选缺少唯一原始任务')
        old=prior[0]
        original={k:v for k,v in gap.items() if k not in ('retry_of','correction')}
        if (old.get('uploading') or old.get('source_url')!=url or old.get('experiment_mother_sha256')!=sha
                or old.get('editorial_profile')!=story.TREATMENT or len(gap['picks'])!=1
                or old.get('experiment_parent_slug')!=row.get('experiment_parent_slug')
                or type(old.get('production_dispatch_run_id')) is not int or old['production_dispatch_run_id']<=0
                or old['production_dispatch_run_id']!=row.get('recovery_origin_run_id')
                or story.digest(old.get('archive_gap'))!=story.digest(original)):
            raise ValueError('校对任务与原始调度、来源或选段不一致')
    return gap


def candidates(state, slug, source, url, cues, raw_digest, inventory, now, *, corrected=False, reference=None):
    gap=receipt(state,slug,source,url)
    expected=gap['correction']['corrected_sha256'] if corrected else gap['transcript_sha256']
    if raw_digest!=gap['transcript_sha256'] or expected!=story.digest(cues):
        from archive_timing import compatible
        if corrected or story.digest(cues)!=raw_digest or not compatible(reference,cues,gap):
            raise ValueError('原始转写或当前字幕与补选任务不一致')
    if (type(inventory.get('updated_at')) not in (int,float)
            or not 0<=now-inventory['updated_at']<10800 or not isinstance(inventory.get('artifacts'),list)):
        raise ValueError('补选库存凭证不可用或已过期')
    blocked=[]
    stock=[]
    for row in state['dispatched']:
        prior=row.get('archive_gap')
        if not prior or row.get('slug') in (slug,gap.get('retry_of')):
            continue
        if row.get('source_url')==url or row.get('experiment_mother_sha256')==source['source_sha256']:
            raise ValueError('同一母片已有其他补选任务')
        stock.extend(prior.get('fingerprints',[]))
    for artifact in inventory['artifacts']:
        for part in artifact['parts']:
            if part['status']!='verified':
                continue
            if 'retry_of' in gap and artifact.get('slug')==gap['retry_of']:
                raise ValueError('原任务已有验收库存')
            stock.append(part.get('fingerprints'))
            if part.get('source_sha256')==source['source_sha256']:
                spans=editorial.intervals(part.get('segments'))
                if not spans:
                    raise ValueError('同一母片的库存缺少区间')
                blocked.extend(spans)
    units=sentence_units(cues)
    starts={u['start'] for u in units}
    ends={u['end'] for u in units}
    result=[]
    prints=[]
    for pick in gap['picks']:
        if (not isinstance(pick,dict) or set(pick)!={'start','end','selection_method','reason','score',
                                                     'gap_origin','gap_index'}
                or not isinstance(pick['reason'],str) or not pick['reason'].strip()
                or type(pick['score']) not in (int,float) or not math.isfinite(pick['score'])):
            raise ValueError('补选只能包含原始候选字段')
        index,method=pick['gap_index'],pick['selection_method']
        if not ((pick['gap_origin']=='event' and index is None and
                 method in ('personal_event_proposal_v1','source_question_answer_v2')) or
                (pick['gap_origin']=='budget' and type(index) is int and index>=0
                 and method=='source_question_answer_v2')):
            raise ValueError('补选类型或来源下标无效')
        lo,hi=_span(cues,pick)
        a,b=pick['start'],pick['end']
        rows=cues[a:b+1]
        text=''.join(row['text'] for row in rows)
        if (a not in starts or b not in ends or not max(20,editorial.MIN_SECONDS)<=hi-lo<=330
                or hi>float(source['duration_sec']) or not _event(text)
                or any(not lo<=r['start']<=r['end']<=hi for r in rows)
                or any(x['end']>y['start'] for x,y in zip(rows,rows[1:]))
                or boundary_error(cues,pick) or editorial.transcript_integrity_error(text)):
            raise ValueError('补选区间没有通过原片整句与事件核验')
        fp=fingerprint(text)
        if (any(min(hi,y)-max(lo,x)>.3 for x,y in blocked)
                or any(transcript_duplicate(fp,other) for other in stock)):
            raise ValueError('补选与已验收库存或另一指定区间重复')
        result.append(dict(pick))
        blocked.append((lo,hi))
        stock.append(fp)
        prints.append(fp)
    if not corrected and 'fingerprints' in gap and gap['fingerprints']!=prints:
        raise ValueError('指定补选文本指纹与原始转写不一致')
    return result


def completed_skip(review, candidates, cues):
    """Only a recorded, complete rejection of every proposed range is terminal."""
    rejected=review.get('rejected')
    return bool(candidates and review.get('requested_profile')==story.TREATMENT
        and review.get('selection_completed') is True and review.get('selected')==[]
        and review.get('transcript_sha256')==story.digest(cues)
        and review.get('unresolved')==[] and review.get('candidates')==candidates
        and isinstance(rejected,list) and len(rejected)==len(candidates)
        and all(isinstance(r,dict) and type(r.get('index')) is int
                and r.get('reason') in ('no_grounded_story','missing_guest_holding_detail',
                    'no_substantive_answer_evidence') for r in rejected)
        and {r['index'] for r in rejected}==set(range(len(candidates))))


def require_selection(review, candidates, cues):
    selected=review.get('selected')
    if (review.get('selection_completed') is not True or review.get('unresolved')!=[]
            or review.get('transcript_sha256')!=story.digest(cues) or not selected):
        raise ValueError('未得到完整独立选题结果')
    for pick in selected:
        text=''.join(row['text'] for row in cues[pick['start']:pick['end']+1])
        if ({k:v for k,v in pick.items() if k!='story_selection'} not in candidates
                or pick['story_selection'].get('transcript_sha256')!=story.digest(text)):
            raise ValueError('选题结果不属于本次指定原话')


def no_story_report(slug,source,url,review,candidates,cues):
    """Report a completed negative decision, never disguise a timeout as one."""
    if (not slug.startswith(('ly-story-gap-','ly-spoken-')) or source.get('passed') is not True
            or not url or source.get('source_url',url)!=url or not source.get('source_sha256')
            or not completed_skip(review,candidates,cues)):
        return None
    context={key:source.get(key) for key in ('passed','source_sha256','duration_sec','resolution')}
    return dict(slug=slug,accepted=0,accepted_finals=[],retryable=False,
        selection_completed=True,failure_stage='editorial-selection',
        source_context=dict(context,source_url=url),
        rejected=[dict(stage='editorial-selection',category='selection',error_type='NoGroundedStory',
                       reason='补选已完成评审，未发现有充分原话依据的独立故事',retryable=False)])
