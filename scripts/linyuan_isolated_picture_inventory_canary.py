"""Run fixed-input media checks in a temporary workspace without publishing."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'linyuan'))
from source_supply import validate_part
from publishing_experiment import actual_profile

ORDINARY = (
    (43550462198, 'ly-1114-e304ee', '1a03142801dc4f4b3e899510d9c8686efc66436506028a4892da9f177ed821c0'),
    (47358024766, 'ly-1204-f96b04', '1a03142801dc4f4b3e899510d9c8686efc66436506028a4892da9f177ed821c0'),
    (46798166325, 'ly-1202-e2ee26', '44e3a3d92a05f8d0ce0925d7912c136c001ae4902b375b568623108b91af4799'),
)


def ordinary_part(sample, work):
    run, slug, digest = sample
    folder = work / slug
    started = time.monotonic()
    subprocess.run(['gh', 'run', 'download', str(run), '--repo', os.environ['GITHUB_REPOSITORY'],
                    '--name', 'deliver-' + slug, '--dir', str(folder)], check=True, timeout=140)
    data = json.loads((folder / 'meta.json').read_text())
    rows = data if isinstance(data, list) else [data]
    matches = [row for row in rows if (row.get('fingerprints') or {}).get('sha256') == digest]
    if len(matches) != 1 or actual_profile(matches[0]) != 'baseline':
        raise RuntimeError(f'{run}: original baseline identity does not match')
    meta = matches[0]
    if error := validate_part(meta, folder):
        raise RuntimeError(f'{run}: {error}')
    return dict(run=run, sha256=digest, source_sha256=meta['source_sha256'],
                profile='baseline', verified=True, seconds=round(time.monotonic()-started, 2))


def preflight(work):
    started = time.monotonic()
    observations = []
    for bvid in ('BV1h7VH67E8U', 'BV1knxbeGEVC'):
        path = work / (bvid + '.mp4')
        report = work / (bvid + '.json')
        source = 'https://www.bilibili.com/video/' + bvid
        result = subprocess.run([sys.executable, str(ROOT / 'linyuan/ci_fetch_bilibili.py'),
                                 '--url', source, '--out', str(path), '--budget-seconds', '65',
                                 '--failure-report', str(report)], timeout=90)
        if result.returncode == 0:
            # A new playable version must go through normal processing.
            observations.append(dict(bvid=bvid, result='source_changed_or_quality_available'))
            continue
        record = json.loads(report.read_text()) if report.exists() else {}
        if (record.get('failure_stage') == 'source-quality' and record.get('retryable') is False
                and '最高可用流短边' in record.get('reason', '') and '< 480' in record['reason']):
            return dict(bvid=bvid, reason=record['reason'], prevented_asr=True,
                        attempts=observations, seconds=round(time.monotonic()-started, 2))
        observations.append(dict(bvid=bvid, result=record.get('failure_stage', 'no_verified_verdict')))
    raise RuntimeError('No fresh deterministic media rejection: ' + json.dumps(observations))


def main():
    output = Path(sys.argv[2])
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        if sys.argv[1] == 'preflight':
            report = preflight(work)
        else:
            records = [ordinary_part(sample, work) for sample in ORDINARY]
            if records[0]['source_sha256'] != records[1]['source_sha256']:
                raise RuntimeError('Duplicate artifacts do not share exact source bytes')
            stored = {r['sha256']: r for r in records}
            if len(stored) != 2:
                raise RuntimeError('Expected exactly two distinct ordinary entries')
            report = dict(samples=records, ordinary_inventory=list(stored.values()),
                          duplicates=len(records)-len(stored), field_story_count=0)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
