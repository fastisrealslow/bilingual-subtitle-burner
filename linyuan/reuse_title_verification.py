"""Reuse recent real CPU evidence only when title inputs, code and checks match."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from text_runtime import DEFAULT_MODEL, THINK, normalize_digest, resolve_model

TITLE_FILES = (
    'linyuan/reuse_title_verification.py', 'linyuan/text_runtime.py', 'scripts/prepare_linyuan_text.py',
    'scripts/qwen4_bootstrap.py', 'scripts/linyuan_copy_retry.py',
    'linyuan/produce_cn.py', 'linyuan/title_rewrite.py', 'linyuan/title_quantity_context.py',
    'linyuan/speaker_attribution.py',
    'linyuan/caption_readability.py', 'linyuan/headline_policy.py',
    'linyuan/editorial_policy.py', 'linyuan/presentation.py', 'requirements.txt',
    'tests/fixtures/linyuan_0913_title.json',
    'tests/fixtures/linyuan_0913_landscape_title.json',
)
WORKFLOW = '.github/workflows/linyuan-title-claim-check.yml'


def validate_candidate_pool(row):
    """Draft three, but verify the distinct survivors actually sent to review."""
    from title_rewrite import compact
    candidates=row.get('title_candidates')
    if (not isinstance(candidates,list) or not 1<=len(candidates)<=3
            or any(not isinstance(t,str) or not compact(t) for t in candidates)
            or len({compact(t) for t in candidates})!=len(candidates)):
        raise ValueError('CPU candidate pool must contain 1–3 distinct nonempty titles')
    review=(row.get('title_rewrite') or {}).get('review') or {}
    index=review.get('index')
    selection=row.get('editorial_selection') or {}
    audited=selection.get('candidates') or []
    if (type(index) is not int or not 0<=index<len(candidates)
            or candidates[index]!=row.get('title')
            or selection.get('selected_index')!=index
            or selection.get('reviewed_count')!=len(candidates)
            or len(audited)!=len(candidates)
            or any(not isinstance(c,dict) or c.get('title')!=t
                   or type(c.get('accepted')) is not bool for c,t in zip(audited,candidates))
            or audited[index].get('accepted') is not True
            or selection.get('accepted_count')!=sum(c['accepted'] for c in audited)):
        raise ValueError('Selected title is not bound to the actual CPU-reviewed candidate pool')


def validate_guest_fixture(row,root=Path('.')):
    """Independent hand-checked speaker boundaries for these regression cases."""
    ranges={'linyuan_0913_title.json':[(1,4),(8,13),(17,20),(28,31)],
            'linyuan_0913_landscape_title.json':[(8,18),(27,31),(46,49)]}
    name=row['fixture']
    cues=json.loads((root/'tests/fixtures'/name).read_text())['cues']
    from title_rewrite import compact,relation_error
    guest=[''.join(compact(cues[i]['text']) for i in range(a,b+1)) for a,b in ranges[name]]
    evidence=(row.get('title_rewrite') or {}).get('evidence') or []
    if not evidence or any(not any(compact(q) in block for block in guest) for q in evidence):
        raise ValueError('Known host/unknown lines were used as guest evidence')
    issue=relation_error(row.get('title',''),row.get('cover_title',''),''.join(guest))
    if issue:raise ValueError('Known guest negation was reversed: '+issue)


def canonical_workflow(text):
    """Ignore the reuse wrapper and job wall clock, never CPU test assertions."""
    text=text.replace("concurrency:\n  group: title-claim-check-${{ inputs.local_text_model || 'qwen3:8b' }}\n  cancel-in-progress: true\n",'')
    lines=[]; inside=False
    for line in text.splitlines():
        if line.strip()=='# TITLE_REUSE_BEGIN':
            if inside:raise ValueError('Nested reuse block')
            inside=True
        elif line.strip()=='# TITLE_REUSE_END':
            if not inside:raise ValueError('Unmatched reuse block')
            inside=False
        elif not inside and '# TITLE_REUSE_GUARD' not in line:
            # An increased job wall clock preserves the same completed CPU
            # computation. Only the old 40 and new 90 minute ceilings qualify;
            # per-request budgets, prompts and assertions still match exactly.
            if line in ('    timeout-minutes: 40','    timeout-minutes: 90'):
                line='    timeout-minutes: <cpu-verification-wall-clock>'
            lines.append(line)
    if inside:raise ValueError('Unclosed reuse block')
    return '\n'.join(lines).strip()


def validate_results(rows, root=Path('.')):
    from title_rewrite import error, compact
    expected=['linyuan_0913_title.json','linyuan_0913_landscape_title.json']
    if not isinstance(rows,list) or [r.get('fixture') for r in rows]!=expected:
        raise ValueError('Both exact real subtitle cases are required')
    for row in rows:
        fixture=json.loads((root/'tests/fixtures'/row['fixture']).read_text())
        source=''.join(c['text'] for c in fixture['cues'])
        proof=row.get('title_rewrite') or {}
        if (row.get('passed') is not True or proof.get('review',{}).get('method')!='cpu_text_review'
                or proof.get('source_sha256')!=hashlib.sha256(compact(source).encode()).hexdigest()
                or error(row.get('title'),proof,source)):
            raise ValueError('CPU result lacks source-bound, validated title evidence')
        validate_candidate_pool(row)
        if row['fixture']==expected[1] and any(re.search(
                r'新品.{0,12}(未达预期|不及预期|遇冷|反馈差)',row.get(k,''))
                for k in ('title','cover_title')):
            raise ValueError('Known host hypothesis was falsely approved')
        validate_guest_fixture(row,root)


def model_evidence(directory, expected):
    records=[]
    for path in Path(directory).rglob('*.json'):
        if '.llm_cache' not in path.parts:continue
        data=json.loads(path.read_text())
        if data.get('backend')!='local' or data.get('model')!=expected:
            raise ValueError('Actual CPU model differs from requested model')
        if not isinstance(data.get('content'),str) or not data['content']:
            raise ValueError('Missing actual model response')
        records.append(path)
    if not records:raise ValueError('No actual CPU response artifacts')
    return records


def verify_runtime(directory, model, digest):
    """Require exact weights and mode in both the case report and raw replies."""
    digest=normalize_digest(digest)
    if not digest:
        raise ValueError('Missing actual model digest')
    rows=json.loads((Path(directory)/'title-claim-verification.json').read_text())
    evidence=model_evidence(directory,model)
    for row in rows:
        identity=row.get('copy_identity')
        if row.get('passed') is True and (not isinstance(identity,dict) or identity.get('text_backend')!='local'
                or identity.get('text_model')!=model or identity.get('model_digest')!=digest):
            raise ValueError('Title copy used a different CPU model or digest')
    identities=[row.get('runtime') or {} for row in rows]
    identities.extend(json.loads(path.read_text()) for path in evidence)
    if not rows or any(r.get('model')!=model or r.get('model_digest')!=digest
                       or r.get('think') is not THINK for r in identities):
        raise ValueError('Actual CPU model, digest or thinking mode differs')
    return evidence


def merge_reports(directory, destination, root=Path('.'), model=DEFAULT_MODEL):
    """Join independently verified cases; never accept a missing/failed case."""
    rows={}
    for path in Path(directory).rglob('title-claim-verification.json'):
        for row in json.loads(path.read_text()):
            name=row.get('fixture')
            if name in rows and rows[name]!=row:
                raise ValueError('Conflicting CPU results for the same fixture')
            rows[name]=row
    expected=['linyuan_0913_title.json','linyuan_0913_landscape_title.json']
    if set(rows)!=set(expected):raise ValueError('Both exact real subtitle cases are required')
    ordered=[rows[name] for name in expected]
    validate_results(ordered,root)
    digest=(ordered[0].get('runtime') or {}).get('model_digest')
    evidence=[]
    for report in Path(directory).rglob('title-claim-verification.json'):
        evidence.extend(verify_runtime(report.parent,model,digest))
    if set(evidence)!=set(model_evidence(directory,model)):
        raise ValueError('CPU evidence not bound to a verified report')
    target=Path(destination);cache=target/'linyuan/.llm_cache';cache.mkdir(parents=True,exist_ok=True)
    for path in evidence:
        out=cache/path.name
        if out.exists() and out.read_bytes()!=path.read_bytes():
            raise ValueError('Conflicting raw model responses')
        shutil.copy2(path,out)
    (target/'title-claim-verification.json').write_text(json.dumps(ordered,ensure_ascii=False,indent=2))
    return ordered


def gh(*args):
    return subprocess.check_output(['gh',*args],text=True,timeout=60)


def copy_response_checkpoints(directory,destination,model):
    """Restore keyed computation only, never report approvals or title answers."""
    evidence=model_evidence(directory,model)
    if len(evidence)>5000:raise ValueError('Too many raw response checkpoints')
    destination=Path(destination)
    payloads=[];total=0
    for path in evidence:
        if not re.fullmatch('[a-f0-9]{64}\\.json',path.name):
            raise ValueError('Raw response must retain its exact request cache key')
        data=path.read_bytes();total+=len(data)
        if len(data)>2_000_000 or total>20_000_000:raise ValueError('Raw response checkpoint exceeds budget')
        target=destination/path.name
        if target.exists() and target.read_bytes()!=data:
            raise ValueError('Conflicting raw response for an exact request key')
        payloads.append((path,target))
    destination.mkdir(parents=True,exist_ok=True)
    for path,target in payloads:shutil.copy2(path,target)
    return len(payloads)


def main():
    import base64
    model=resolve_model(os.environ.get('RUN_TEXT_MODEL'))
    digest=normalize_digest(os.environ.get('LOCAL_LLM_DIGEST'))
    if not digest:
        print('No weight identity available for title proof reuse')
        return
    repo=os.environ['GITHUB_REPOSITORY'];current=os.environ['GITHUB_RUN_ID']
    def api(path):return json.loads(gh('api',f'repos/{repo}/'+path))
    local={line.split('\t',1)[1]:line.split()[2] for line in
           subprocess.check_output(['git','ls-tree','-r','HEAD'],text=True).splitlines()}
    artifacts=api('actions/artifacts?name=title-claim-verification&per_page=12')['artifacts']
    checked=set()
    for artifact in sorted(artifacts,key=lambda a:a['id'],reverse=True):
        record=artifact.get('workflow_run') or {};run_id=record.get('id');head=record.get('head_sha')
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(artifact['created_at'].replace('Z','+00:00'))).total_seconds()
        if artifact.get('expired') or str(run_id)==current or not head or age<0 or age>7*86400 or head in checked:continue
        checked.add(head)
        try:
            prior={r['path']:r['sha'] for r in api(f'git/trees/{head}?recursive=1')['tree'] if r['type']=='blob'}
            # Six hours remains the approval limit. For up to a week recover
            # exact-input CPU checkpoints only and repeat all current checks.
            identical=age<=6*3600 and not any(not local.get(p) or local[p]!=prior.get(p) for p in TITLE_FILES)
            if local[WORKFLOW]!=prior.get(WORKFLOW):
                blob=api('git/blobs/'+prior[WORKFLOW])
                old=base64.b64decode(blob['content']).decode()
                if canonical_workflow(old)!=canonical_workflow(Path(WORKFLOW).read_text()):
                    identical=False
            run=api(f'actions/runs/{run_id}')
            if (run.get('head_branch')!='main' or run.get('head_sha')!=head
                    or (run.get('head_repository') or {}).get('full_name')!=repo
                    or run.get('path')!='.github/workflows/fc-production-deploy.yml'):continue
            jobs=api(f'actions/runs/{run_id}/jobs?per_page=100')['jobs']
            passed=any(j['name'] in ('editorial-check / check','editorial-check') and j['conclusion']=='success' for j in jobs)
            resume=(str(run_id)==os.environ.get('TITLE_RESUME_RUN_ID') and
                    any(j['name']=='editorial-check / check' and j['conclusion'] in ('cancelled','failure') for j in jobs))
            if not passed and not resume:continue
            with tempfile.TemporaryDirectory() as directory:
                gh('run','download',str(run_id),'--repo',repo,'--name','title-claim-verification','--dir',directory)
                paths=list(Path(directory).rglob('title-claim-verification.json'))
                if len(paths)!=1:continue
                rows=json.loads(paths[0].read_text())
                if passed:validate_results(rows)
                evidence=verify_runtime(paths[0].parent,model,digest)
                destination=Path('linyuan/.llm_cache');destination.mkdir(parents=True,exist_ok=True)
                if not identical:
                    copy_response_checkpoints(paths[0].parent,destination,model)
                else:
                    for path in evidence:shutil.copy2(path,destination/path.name)
            if resume or not identical:
                # Raw responses are exact-input computation checkpoints, not
                # approvals. Both cases still execute all current validations;
                # any unfinished request must run on the actual CPU model.
                provenance=dict(resumed_from_run=run_id,tested_head=head,approved=False,
                    model=model,model_digest=digest,think=THINK,responses=len(evidence),
                    current_checks_required=True,code_identical=identical)
                Path('title-proof-reuse.json').write_text(json.dumps(provenance,indent=2))
                with open(os.environ['GITHUB_OUTPUT'],'a') as output:output.write('resumed=true\n')
                with open(os.environ['GITHUB_ENV'],'a') as output:output.write('TITLE_VERIFICATION_RESUMED=true\n')
                print(json.dumps(provenance),flush=True)
                return
            Path('title-claim-verification.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
            provenance=dict(reused_from_run=run_id,tested_head=head,real_cpu_cases=2,
                            model=model,model_digest=digest,think=THINK,
                            title_files={p:local[p] for p in TITLE_FILES})
            Path('title-proof-reuse.json').write_text(json.dumps(provenance,indent=2))
            with open(os.environ['GITHUB_OUTPUT'],'a') as output:output.write('reused=true\n')
            print(json.dumps(provenance),flush=True)
            return
        except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
            print('Prior CPU evidence not reusable: '+type(exc).__name__,flush=True)
    print('No identical verified CPU evidence; execute the full real check',flush=True)


if __name__=='__main__':main()
