"""Independent artifact-byte acceptance for story and ordinary deliveries."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'linyuan'))
import publishing_experiment as E


def checked_media(row, directory):
    verified = {}
    for field, digest in [('final', (row.get('fingerprints') or {}).get('sha256')),
                          ('cover', (row.get('cover_proof') or {}).get('sha256'))]:
        name = row.get(field)
        if not isinstance(name, str) or Path(name).name != name:
            raise ValueError('Invalid artifact path')
        path = directory / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('Actual delivery bytes do not match proof: ' + field)
        verified[field] = name
    return dict(**verified, sha256=row['fingerprints']['sha256'])


def archived_ordinary(directory, rows):
    report = json.loads((directory / 'compact-report.json').read_text())
    archive = directory / '_publish_ready'
    metadata = (archive / 'meta.json').read_bytes()
    if (report.get('full_validation_passed') is not True or report.get('preview_only') is not False
            or report.get('parts') != len(rows) or report.get('slug') != directory.name
            or report.get('files', {}).get('meta.json') != hashlib.sha256(metadata).hexdigest()
            or metadata != (directory / 'meta.json').read_bytes()):
        raise ValueError('No independently verified ordinary delivery archive')
    if any(row.get('editorial_profile') != E.BASELINE or row.get('slug') != directory.name for row in rows):
        raise ValueError('Only explicitly ordinary delivery can use the ordinary outcome')
    verified = {part['sha256']: part for part in (checked_media(row, archive) for row in rows)}
    if not verified:
        raise ValueError('Ordinary delivery is empty')
    return dict(experiment_complete=False, outcome='ordinary_archived',
                selection_revision=E.SELECTION_REVISION, accepted=[],
                ordinary_count=len(verified), ordinary=list(verified.values()))


def verify(directory, *, allow_archived_ordinary=False):
    directory = Path(directory)
    data = json.loads((directory / 'meta.json').read_text())
    rows = data if isinstance(data, list) else [data]
    accepted = []
    for row in rows:
        if E.actual_profile(row) != E.TREATMENT:
            continue
        accepted.append(dict(**checked_media(row, directory), title=row['title'],
            selection=row['experiment_proof']['selection'], source_sha256=row['source_sha256']))
    if accepted:
        return dict(experiment_complete=True, selection_revision=E.SELECTION_REVISION, accepted=accepted)
    if allow_archived_ordinary:
        return archived_ordinary(directory, rows)
    raise ValueError('No verified experimental delivery; baseline fallback is NOT experiment success')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('directory', type=Path)
    parser.add_argument('--allow-archived-ordinary', action='store_true')
    args = parser.parse_args()
    result = verify(args.directory, allow_archived_ordinary=args.allow_archived_ordinary)
    (args.directory / 'experiment_acceptance.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False))
