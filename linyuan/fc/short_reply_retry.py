"""Re-open only a caption rejection in a partially delivered camera replay."""
import json
import re
import zipfile

import editorial_policy as policy
import caption_readability as caption
from spoken_recovery import camera_scope
from publication_fingerprints import transcript_duplicate
import story_gap_dispatch as archive


def evidence(path,row):
    from produce_cn import spoken_reply_breaks
    doc=archive.read_report(path,row)
    batch=doc['batch_report']
    selected=doc['story_selection'].get('selected',[])
    shots=camera_scope(doc['cues'],selected)
    if (batch.get('retryable') or not 0<batch.get('accepted',0)<len(shots)
            or len(batch['accepted_finals'])!=batch['accepted']
            or len(batch.get('rejected',[]))!=len(shots)-batch['accepted']
            or shots!=row['camera_replay']['shots']):
        return
    qualified=[]
    with zipfile.ZipFile(path) as z:
        def load(name):
            if z.namelist().count(name)!=1 or z.getinfo(name).file_size>2_000_000:
                raise ValueError('Missing or ambiguous caption evidence')
            return z.read(name).decode('utf-8-sig')
        for rejection in batch['rejected']:
            i=rejection['part']
            if (rejection.get('category')!='captions' or rejection.get('retryable')
                    or type(i)!=int or not 1<=i<=len(shots)):continue
            proof=json.loads(load(f'_tmp/semantic_{i}-1.editing.json'))
            raw,display=caption.replay_edit_proof(proof)
            visible=policy.ass_dialogue_text(load(f'subtitles_{i}-1.ass'))
            problem=policy.transcript_integrity_error(visible)
            a,b,lo,hi,digest=shots[i-1]
            if (not problem or problem!=rejection['reason'] or policy.transcript_integrity_error(raw)
                    or raw!=''.join(c['text'] for c in doc['cues'][a:b+1])
                    or caption.display_payload_text(display)!=caption.display_payload_text(visible)):
                continue
            # Reproduce the exact visible text using only the original marks.
            clean,_=caption.clean_entries(proof['raw_entries'])
            offsets=spoken_reply_breaks(clean)
            if not offsets or re.search('[，。；：、]',visible):continue
            fixed=''
            cursor=0
            for ch in visible:
                fixed+=ch
                if ch in '！？':continue
                cursor+=1
                if cursor in offsets:fixed+='，'
            if policy.transcript_integrity_error(fixed):continue
            qualified.append((shots[i-1],archive.fingerprint(doc['cues'],selected[i-1])))
    if qualified and len({tuple(s) for s,fp in qualified})==len(qualified):
        return batch['accepted_finals'],qualified


def remaining(group,artifacts,sha,run,read=archive.download):
    live=[r for r in group if not r.get('failed')]
    if len(live)!=1 or type(run)!=int or run<=0:return
    previous=live[0]
    if (previous.get('production_dispatch_run_id')!=run or not previous.get('spoken_discovery_only')
            or previous.get('experiment_mother_sha256')!=sha or not previous.get('camera_replay')
            or previous.get('output_layout')!='landscape' or previous.get('source_version_unresolved')
            or previous.get('no_reprint') or previous.get('reuse_hold_reason')
            or previous.get('publication_quarantined') or previous.get('diagnostic_only')):return
    related=[a for a in artifacts if a['slug'] in {r['slug'] for r in group}
             or any(p.get('source_sha256')==sha for p in a['parts'])]
    if (len(related)!=1 or related[0]['slug']!=previous['slug'] or related[0]['run_id']!=run
            or related[0]['source_url']!=previous['source_url']):return
    parts=related[0]['parts']
    if not parts or any(p.get('status')!='verified' or not p.get('fingerprints')
                        or p.get('source_sha256')!=sha or not policy.intervals(p.get('segments'))
                        for p in parts):return
    result=read(previous,run,evidence)
    if not result:return
    accepted,shots=result
    if sorted(accepted)!=sorted(p['final'] for p in parts):return
    for shot,fp in shots:
        for part in parts:
            if (any(a<shot[3] and b>shot[2] for a,b in policy.intervals(part['segments']))
                    or transcript_duplicate(fp,part['fingerprints'])):return
    return dict(previous_run=run,source_sha256=sha,shots=[s for s,fp in shots],caption_only=True)
