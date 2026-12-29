"""Build the same complete runtime archive for production and staging."""
import argparse
import ast
from importlib.metadata import distribution
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    'fc/index.py', 'portrait_library.py', 'stage_context.py', 'title_rewrite.py', 'artifact_range.py', 'audience_copy.py',
    'title_quantity_context.py', 'title_market_impression.py',
    'speaker_attribution.py', 'headline_policy.py', 'editorial_policy.py', 'retired_mothers.py', 'private_delivery.py', 'private_bundle.py',
    'caption_readability.py', 'caption_lines.py', 'caption_lines_legacy.py',
    'caption_boundary_quality.py', 'presentation.py', 'live_motion.py',
    'source_geometry.py', 'source_profile_feasibility.py', 'source_priority.py', 'production_diagnostics.py', 'weibo_media.py', 'weibo_long_admission.py',
    'source_admission_guard.py', 'publishing_experiment.py', 'experiment_runtime.py',
    'documented_company_story.py', 'source_timeline.py', 'upload_recovery.py', 'bili_archive_status.py',
    'publication_fingerprints.py', 'fingerprint_match.py',
    'transcript_review_evidence.py',
    'experiment_observation_dispatch.py', 'fc_cost_policy.py', 'publish_clock.py',
    'upload_transport.py', 'activity_topics.py', 'ci_upload.py',
    'inventory_targets.py', 'week_reserve.py', 'clip_index.py', 'navigation_plan.py', 'dialogue_policy.py',
    'fc/media_repair.py', 'fc/stage_revision.py', 'fc/title_revision.py',
    'fc/tracking_revision.py','tracking_revision_contract.py','replace_reported_tracking.py',
    'fc/reviewed_updates.py', 'fc/reviewed_third_video.py',
)


def build(destination, include_reviewed_videos=False):
    # Story proof checks import posseg lazily. The FC layer only guarantees
    # biliup/requests; ship the pinned pure-Python tokenizer and actual models,
    # not the builder's site-packages or optional Paddle/TF-IDF models.
    dependency=distribution('jieba')
    if dependency.version!='0.42.1':
        raise ValueError('FC requires exactly jieba==0.42.1')
    tokenizer=Path(dependency.locate_file('jieba'))
    tokenizer_files=[tokenizer/name for name in ('__init__.py','_compat.py','dict.txt')]
    tokenizer_files+=sorted((tokenizer/'finalseg').glob('*.py'))
    tokenizer_files+=sorted((tokenizer/'posseg').glob('*.py'))
    if not all(p.is_file() for p in tokenizer_files):
        raise ValueError('FC tokenizer files are incomplete')
    sources = [ROOT / name for name in SOURCES]
    names = {p.stem for p in sources}
    # Check lazy imports too: these used to fail only when FC validated a title.
    for path in sources:
        for node in ast.walk(ast.parse(path.read_text())):
            imports = ([node.module] if isinstance(node, ast.ImportFrom) and node.module
                       else [a.name for a in node.names] if isinstance(node, ast.Import) else [])
            for module in imports:
                name = module.split('.')[0]
                if name not in names and any((base / (name+'.py')).is_file()
                                            for base in (ROOT, ROOT/'fc')):
                    raise ValueError(f'{path.name} requires missing runtime module {name}')
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sources:
            archive.write(path, path.name)
        for path in tokenizer_files:
            archive.write(path,'jieba/'+str(path.relative_to(tokenizer)))
        archive.write(ROOT/'fc/jieba-LICENSE.txt','jieba/LICENSE')
        archive.write(ROOT/'source_restrictions.json','source_restrictions.json')
        archive.write(ROOT/'source_timeline_evidence.json','source_timeline_evidence.json')
        for path in sorted((ROOT/'fc/reviewed_0910').rglob('*')):
            if path.is_file() and (include_reviewed_videos or path.suffix.lower() != '.mp4'):
                archive.write(path, path.relative_to(ROOT/'fc'))
    with zipfile.ZipFile(destination) as archive:
        if archive.testzip():
            raise ValueError('FC archive CRC check failed')
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination')
    parser.add_argument('--include-reviewed-videos', action='store_true',
                        help='Include original media only for explicit historical archive replacements')
    args = parser.parse_args()
    print(build(args.destination, include_reviewed_videos=args.include_reviewed_videos))
