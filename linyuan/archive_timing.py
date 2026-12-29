"""Verify narrow character alignment fixes outside the requested interview ranges."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile


def reference_path(work):
    return Path(work)/'gap_reference_cues.json'


def save_reference(work, state, repo, *, fetch=subprocess.check_output):
    """Cache only the cues already bound to this dispatch, never its approval."""
    import publishing_experiment as story
    work=Path(work)
    slug=work.parent.name
    row,=[e for e in state['dispatched'] if e['slug']==slug]
    gap=row['archive_gap']
    if 'correction' in gap:return
    parent=row['experiment_parent_slug']
    run=row['recovery_origin_run_id']
    if not re.fullmatch('[a-zA-Z0-9_-]+',parent) or type(run) is not int or run<=0:
        raise ValueError('Invalid archive reference')
    arts=json.loads(fetch(['gh','api',f'repos/{repo}/actions/runs/{run}/artifacts?per_page=100'],
                          timeout=25))['artifacts']
    a,=[r for r in arts if r.get('name')=='editorial-'+parent and not r.get('expired')
        and 0<r['size_in_bytes']<8_000_000 and type(r['id']) is int]
    with tempfile.TemporaryDirectory() as td:
        path=Path(td)/'archive.zip'
        path.write_bytes(fetch(['gh','api',f"repos/{repo}/actions/artifacts/{a['id']}/zip"],timeout=75))
        with zipfile.ZipFile(path) as z:
            def get(name):
                if z.namelist().count(name)!=1 or z.getinfo(name).file_size>12_000_000:
                    raise ValueError('Incomplete archive')
                return json.loads(z.read(name))
            batch=get('batch_report.json')
            ctx=batch['source_context']
            cues=get('_tmp/cues_raw.json')
            if (ctx['passed'] is not True or batch['slug']!=parent or
                    ctx['source_url']!=row['source_url'] or ctx['source_sha256']!=row['experiment_mother_sha256']
                    or story.digest(cues)!=gap['transcript_sha256']):
                raise ValueError('Archive identity mismatch')
            reference_path(work).write_text(json.dumps(cues,ensure_ascii=False))


def compatible(path, cues, gap):
    """Only a clipped overlap end (at most 120 ms) can differ.

    Preserve every sentence, all cue boundaries, all text and every character
    in or adjacent to the proposed selections. No edits to the current ASR.
    """
    import publishing_experiment as story
    try:
        if not path or not gap['picks'] or gap.get('correction'):return False
        raw=json.loads(Path(path).read_text())
        if len(raw)!=len(cues) or story.digest(raw)!=gap['transcript_sha256']:return False
        changed=False
        for i,(old,new) in enumerate(zip(raw,cues)):
            if story.digest(old)==story.digest(new):continue
            if any(p['start']-1<=i<=p['end']+1 for p in gap['picks']):return False
            chars=old['caption_chars']
            if (not chars or len(chars)!=len(new['caption_chars'])
                    or ''.join(t[0] for t in chars)!=old['text']):return False
            expected=[list(c) for c in chars]
            for j,(before,after) in enumerate(zip(chars,new['caption_chars'])):
                if before==after:continue
                if j+1>=len(chars):return False
                at=chars[j+1][1]
                if not (old['start']<=before[1]<at<before[2]<=old['end']
                        and before[2]-at<=.120001 and at<chars[j+1][2]):
                    return False
                expected[j][2]=at
                changed=True
            if story.digest(dict(old,caption_chars=expected))!=story.digest(new):return False
        return changed
    except (AttributeError,KeyError,IndexError,TypeError,ValueError,OSError):
        return False
