"""Run the native seed-pool engine in a separate review catalogue.

Never dispatches production, changes main inventory, or downloads videos.
Metadata and explicitly permitted local media use the same person configuration.
"""
import argparse
import json
from pathlib import Path
import sqlite3

from source_profile import ROOT, load_source_profile, require_review_workspace
from seed_growth import discovery_queries
from seed_pool_growth import run
from batch_delivery import write_json


def initialize(base, profile):
    base = Path(base)
    if base.is_symlink() or base.resolve() == ROOT.parent or ROOT.parent in base.resolve().parents:
        raise ValueError('review workspace must be outside the production checkout')
    if base.exists() and any(base.iterdir()):
        base=require_review_workspace(base, profile)
        return initialize_archive(base)
    base.mkdir(parents=True, exist_ok=True)
    for name,key in [('douyin','urls'),('haokan','vids'),('netease','vcodes'),
                     ('yicai','ids'),('weibo','urls'),('bilibili','seeds')]:
        write_json(base / (name+'_seeds.json'), {key:[]})
    write_json(base / 'up_videos.json', [])
    write_json(base / 'monitor_v2_config.json',
               [{'type':'bilibili_collection','seeds_file':'bilibili_seeds.json'}])
    with sqlite3.connect(base / 'monitor_v2.db') as cx:
        cx.execute('CREATE TABLE items (id TEXT, source TEXT, title TEXT, author TEXT, '
                   'publish_time TEXT, extra TEXT)')
    write_json(base / '.source-profile-review.json',
               {'schema':1,'profile':profile.id,'production_enabled':False})
    return initialize_archive(require_review_workspace(base, profile))


def initialize_archive(base):
    path=base/'public_video_seeds.json'
    config_path=base/'monitor_v2_config.json'
    configs=json.loads(config_path.read_text())
    if not path.exists():
        write_json(path,{'seeds':[]})
    if not any(c.get('type')=='publisher_catalog' for c in configs):
        configs.append({'type':'publisher_catalog','archive_file':'public_video_seeds.json'})
        write_json(config_path,configs)
    return base


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile', required=True)
    p.add_argument('--workspace',type=Path,required=True)
    p.add_argument('--limit',type=int,default=4)
    p.add_argument('--target',type=int,default=10000,help='Unique verified parent-video target, not index leads')
    p.add_argument('--index-file',type=Path,help='Import public search references only, offline; never admit them as native seeds')
    p.add_argument('--stage-bili-index',action='store_true',help='Stage offline leads for later permitted exact checks; no provider request')
    p.add_argument('--live',action='store_true',help='Execute bounded native Bilibili metadata requests; Weibo requires a separately permitted session')
    p.add_argument('--local-video',type=Path,help='Explicitly permitted local source file')
    p.add_argument('--evidence',type=Path,help='Profile/SHA/acquisition/permission evidence JSON')
    p.add_argument('--episodes',type=int,default=4)
    p.add_argument('--execute',action='store_true',help='Private native bilingual rendering (authorized runtime only)')
    a=p.parse_args()
    if bool(a.local_video)!=bool(a.evidence) or (a.execute and not a.local_video) or (a.live and a.local_video):
        p.error('local video and evidence must be paired; no simultaneous provider or render without source')
    if not 1<=a.target<=20000:
        p.error('review target 1..20000')
    if (a.index_file or a.stage_bili_index) and (a.local_video or a.live):
        p.error('index import is a separate offline operation')
    if not 1<=a.limit<=16:
        p.error('review limit 1..16')
    profile=load_source_profile(a.profile)
    base=initialize(a.workspace,profile)
    if a.local_video:
        from source_profile_media import run_media_review
        if a.evidence.is_symlink() or not a.evidence.is_file() or a.evidence.stat().st_size>65536:
            p.error('invalid local source evidence file')
        receipt=run_media_review(base,a.local_video,json.loads(a.evidence.read_text()),profile,a.episodes,execute=a.execute)
        print(json.dumps(receipt,ensure_ascii=False))
        return
    from source_profile_index import import_index,index_summary,stage_bilibili
    from seed_campaign import census
    if a.index_file or a.stage_bili_index:
        if a.index_file and (a.index_file.is_symlink() or not a.index_file.is_file() or a.index_file.stat().st_size>20000000):
            p.error('invalid index file')
        report=import_index(base,profile,json.loads(a.index_file.read_text())) if a.index_file else index_summary(base,profile)
        if a.stage_bili_index:
            report.update(stage_bilibili(base,profile))
        verified=census(base,profile=profile)
        result={'profile':profile.id,'target':a.target,'verified_seed_census':verified,
                'remaining_to_target':max(0,a.target-verified['total']),
                'accepted_mp4_count':0,'rights_approved_count':0,'production_dispatch':False,**report}
        write_json(base/'index_import_report.json',result)
        print(json.dumps(result,ensure_ascii=False))
        return
    if not a.live:
        print(json.dumps({'profile':profile.id,'preview_queries':list(discovery_queries(
            None,True,state={},profile=profile)), 'media_verified':False,
            'production_dispatch':False},ensure_ascii=False))
        return
    report=run(base,target=a.target,limit=a.limit,profile=profile)
    report.update(index_summary(base,profile))
    report['remaining_to_target']=max(0,a.target-report['after']['total'])
    write_json(base/'seed_growth_report.json',report)
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':
    main()
