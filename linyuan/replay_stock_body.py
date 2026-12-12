"""Update accepted draft layouts while preserving picture content, copy and cover."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from artifact_range import delivery_files
from compact_delivery import compact
import landscape
import portrait_replay
import produce_cn as producer
from source_supply import validate_part


def current(raw, sha):
    return any(part.get('bvid') and (part.get('fingerprints') or {}).get('sha256') == sha
               for r in raw['published'].values() for part in r.get('parts', []))


def reframe(row, work):
    if row.get('render_mode') != 'live_video_card':
        return None, '原生画面直出；可用原始制作轨道才可重排已烧录的字幕'
    layout = row['layout_proof']
    if layout.get('subtitle_position') == 'in_picture':
        return None, '已经是生产版画内字幕'
    if (row.get('interview_context') or {}).get('illustration_cards'):
        return None, '原图表布局依赖独立字幕区'
    if layout['canvas']['width'] > layout['canvas']['height']:
        revised=landscape.reframe(row,work/'media',work/'scratch',speaker=row['speaker'])
    else:
        revised=portrait_replay.reframe(row,work/'media',work/'scratch',release=True)
    return revised,None


def replay(directory, request, receipts):
    directory=Path(directory)
    targets={p['sha256'] for p in request['parts']}
    raw=json.loads((directory/'meta.json').read_bytes())
    rows=raw if isinstance(raw,list) else [raw]
    report=[]
    os.environ['LINYUAN_LAYOUT_RELEASE']='1'
    os.environ['LINYUAN_LANDSCAPE_STYLE']='quiet'
    for i,row in enumerate(rows):
        old=row['fingerprints']['sha256']
        if old not in targets:
            continue
        if row.get('slug')!=request['slug']:
            raise ValueError('原交付稿件身份不一致')
        outcome=dict(video_sha256=old,title=row['title'])
        if current(receipts,old):
            report.append({**outcome,'status':'already_published'})
            continue
        try:
            with tempfile.TemporaryDirectory(prefix='stock-body-') as tmp:
                work=Path(tmp)
                media=work/'media'
                media.mkdir()
                for name in delivery_files(row):
                    path=directory/name
                    if path.is_symlink() or not path.is_file():
                        raise ValueError('原始交付文件缺失或不安全')
                    shutil.copyfile(path,media/name)
                if producer._file_sha256(media/row['final'])!=old:
                    raise ValueError('正片指纹与原始交付不一致')
                proof=row['cover_proof']
                digest=producer._file_sha256(media/row['cover'])
                if digest!=proof['sha256']:
                    raise ValueError('原封面指纹与验收凭证不一致')
                revised,note=reframe(copy.deepcopy(row),work)
                if revised is None:
                    report.append({**outcome,'status':'retained','reason':note})
                    continue
                new=revised['fingerprints']['sha256']
                if new==old or revised['layout_proof'].get('subtitle_position')!='in_picture':
                    raise ValueError('正片没有生成新的生产版画内字幕')
                for key in ('source_sha256','segments','title','cover_title','subtitle_text_sha256','cover','source_platform'):
                    if revised.get(key)!=row.get(key):
                        raise ValueError('正片重排改变了原交付 '+key)
                if producer._file_sha256(media/revised['cover'])!=digest:
                    raise ValueError('封面文件发生变化')
                cover=revised['cover_proof']
                previous=cover.get('stock_cover_replay') or {}
                if previous.get('policy')!=2026121201 or previous.get('video_sha256')!=old:
                    raise ValueError('缺少与原正片绑定的新版封面凭证')
                cover['stock_cover_replay']={**previous,'video_sha256':new,'previous_video_sha256':old}
                revised['stock_body_replay']=dict(original_artifact_id=request['artifact_id'],
                    original_run_id=request['run_id'],original_video_sha256=old,output_video_sha256=new,
                    cover_sha256=digest,source_sha256=row['source_sha256'])
                error=validate_part(copy.deepcopy(revised),media)
                if error:
                    raise ValueError(error)
                for name in delivery_files(revised):
                    shutil.copyfile(media/name,directory/name)
                rows[i]=revised
                report.append({**outcome,'status':'updated','output_video_sha256':new})
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            report.append({**outcome,'status':'retained','reason':str(exc)})
    (directory/'stock-body-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    changed=any(r['status']=='updated' for r in report)
    if changed:
        (directory/'meta.json').write_text(json.dumps(raw if isinstance(raw,list) else rows[0],ensure_ascii=False,indent=2)+'\n')
        pack=compact(directory,request['slug'])
        if not pack['full_validation_passed']:
            raise ValueError('独立完整交付验收未通过')
    print(json.dumps({'slug':request['slug'],'results':report,'replaced':changed},ensure_ascii=False))


if __name__=='__main__':
    a=argparse.ArgumentParser()
    for key in ('directory','request','receipts'):
        a.add_argument('--'+key,type=Path,required=True)
    x=a.parse_args()
    replay(x.directory,json.loads(x.request.read_bytes()),json.loads(x.receipts.read_bytes()))
