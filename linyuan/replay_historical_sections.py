"""Read saved editorial ZIPs only. Emit candidates, never media or approvals."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import zipfile

import historical_sections as sections
import source_selection as selection
from publication_fingerprints import transcript_duplicate
from publication_history import read


def evidence(path):
    with zipfile.ZipFile(path) as archive:
        def load(name):
            info = archive.getinfo(name+'.json')
            if info.file_size > 32*1024*1024:
                raise ValueError('oversized evidence')
            return json.loads(archive.read(info))
        batch = load('batch_report')
        source = load('_tmp/source_quality')
        cues = load('_tmp/cues_raw')
        context = batch['source_context']
        if (not source.get('passed') or source['duration_sec'] < 900
                or context['source_sha256'] != source['source_sha256']
                or not cues or cues[-1]['end'] > source['duration_sec']+1):
            raise ValueError('unverified source')
        return batch['slug'], context['source_url'], source['source_sha256'], cues, load('_tmp/source_question_answers')


def replay(paths, state, inventory, now):
    counts = Counter()
    rows, fingerprints, seen = [], [], set()
    for path in paths:
        counts['archives'] += 1
        try:
            slug, url, digest, cues, attempted = evidence(path)
        except (ValueError, KeyError, zipfile.BadZipFile):
            counts['unusable'] += 1
            continue
        if digest in seen:
            counts['same_file'] += 1
            continue
        seen.add(digest)
        old = selection.select(cues, whole_source=True, limit=None, prefer_complete=True)
        extra = sections.discover(cues, digest, url, state, inventory, old, now)
        for pick in extra:
            a, b = pick['start'], pick['end']
            if any(0 <= p['start'] <= p['end'] < len(cues)
                   and min(cues[p['end']]['end'], cues[b]['end']) -
                       max(cues[p['start']]['start'], cues[a]['start']) > .3
                   for p in attempted):
                counts['previous_attempt_overlap'] += 1
                continue
            text = ''.join(c['text'] for c in cues[a:b+1])
            fp = sections.fingerprint(text)
            if any(transcript_duplicate(fp, other) or transcript_duplicate(other, fp)
                   for other in fingerprints):
                counts['cross_source_duplicate'] += 1
                continue
            fingerprints.append(fp)
            rows.append(dict(slug=slug, artifact_id=path.stem, source_sha256=digest,
                start=cues[a]['start'], end=cues[b]['end'],
                duration=round(cues[b]['end']-cues[a]['start'], 3),
                first_sentence=selection.sentence_units(cues[a:b+1])[0]['text']))
    return dict(counts=dict(counts, sources=len(seen), candidates=len(rows),
                yielding_sources=len({r['source_sha256'] for r in rows})),
                diagnostic_only=True, as_of=now, candidates=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--ledger', type=Path, default=Path(__file__).parent/'.automation')
    parser.add_argument('--as-of', type=int, required=True)
    args = parser.parse_args()
    state = read(args.ledger/'fc_state.json')
    inventory = json.loads((args.ledger/'source_inventory.json').read_text())
    now = datetime.fromtimestamp(args.as_of, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    print(json.dumps(replay(sorted(args.directory.glob('*.zip'), reverse=True),
                            state, inventory, now), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
