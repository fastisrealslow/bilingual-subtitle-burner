"""Approved archive portraits. No new network sources, no claim of an in-clip frame."""
import hashlib
import json
from pathlib import Path
import re
from collections import Counter

KIND = 'verified_archive_portrait'
BASE = Path(__file__).resolve().parent
# Reviewed for visible eyes, full face, no caption, logo, product or other speaker.
# Exact bytes and lineage are pinned. The identity reference is never portrait art.
CARDS = {
    "podium": {
        "artifact": 17882561499,
        "origin": "d0d51ac4f6b58aa1a1ca815405e9c7b531cdd7588606917448d110b9a0424781",
        "second": 18.519,
        "original": "549af31640b06343b8ba35e99c098fe7c28526b027e8e6009536b25dd340112f",
        "crop": [
            85,
            22,
            1269,
            688
        ],
        "asset": "d5ff9f17281866cec81a7c4c62ba62ed52c0790c501e5f035559464a34cb2ddc"
    },
    "market": {
        "artifact": 17288304719,
        "origin": "912ebf343e645a1c6ebab35f5f27adace54aad4bda9643dc35a455c1b7594982",
        "second": 146.194,
        "original": "460df4d45424a5bf547d39047f658f061c7c2c4ad029648546aef4ea1b4e13a5",
        "crop": [
            52,
            52,
            1172,
            682
        ],
        "asset": "98910a24452d8b766fb4bf65f8d3d6dfb3dd0d28ba6099f1e9227d7d977d3663"
    },
    "interview": {
        "artifact": 17909539785,
        "origin": "9fa1721be684ca923a7f3740d95a9e5308c53f6248bb8d9e490d1501da91cc13",
        "second": 2346.632,
        "original": "bc4e9415d54ac557b6f9fcaad796fbd4757b7da34b271ce607519c3d899bf133",
        "crop": [
            200,
            46,
            1272,
            649
        ],
        "asset": "1cfb809536063dc9e9e6b91725ed295ea5df57729ffd8b57975af323682f7e7e"
    }
}


def _sha(value):
    return bool(re.fullmatch('[a-f0-9]{64}', str(value or '')))


def order(text, source, used):
    group = ('interview' if re.search('分红|公司|企业|消费|品牌|经营|产品|管理层|生意', text)
             else 'market' if re.search('投资|行业|市场|股市|股票|估值|行情|机会', text)
             else 'podium')
    return sorted((k for k,v in CARDS.items() if v['origin'] != source),
                  key=lambda k:(used[k], k != group, hashlib.sha256((source+k).encode()).digest()))


def _usage(out):
    used = Counter()
    try:
        inventory = json.loads((BASE/'.automation/source_inventory.json').read_text())
        for rec in inventory['artifacts']:
            for row in rec['parts']:
                if row.get('status')=='verified':
                    used[(row.get('cover_proof') or {}).get('archive_key')] += 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    for path in out.parent.glob('cover*.jpg.proof.json'):
        try:
            if path.name != out.name+'.proof.json':
                used[json.loads(path.read_text()).get('archive_key')] += 100
        except (OSError, ValueError, AttributeError):
            pass
    return used


def _strong(face):
    box=face.get('face_box') or []
    return (face.get('engine')=='opencv_yunet_sface_cpu' and face.get('matched_faces')==1
            and len(box)==4 and min(box[2:])>=180
            and face.get('cosine_score',0)>=max(.55,face.get('threshold',1))
            and face.get('sharpness',0)>=75 and 0<=face.get('face_turn_ratio',1)<=.22
            and 'source_second' not in face and 'source_frame_crop' not in face)


def render(out, reference, source, text, reason, identify):
    """Call only after the original scene search fails. Return None on exhaustion."""
    from PIL import Image
    from presentation import save_scene_cover
    import tempfile
    out=Path(out)
    if not _sha(source) or not reason:
        return None
    for key in order(text,source,_usage(out)):
        card=CARDS[key]
        path=BASE/'portraits'/(key+'.jpg')
        try:
            data=path.read_bytes()
            if hashlib.sha256(data).hexdigest()!=card['asset']:
                continue
            with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
                target=Path(tmp)/out.name
                frame=Path(tmp)/'asset.jpg'
                frame.write_bytes(data)
                _,box,identity=identify([frame],reference,scene_quality=True)
                if not _strong(identity):
                    continue
                with Image.open(frame) as image:
                    if image.size!=(1280,720):
                        continue
                    proof=save_scene_cover(image,target,box,identity)
                # Keep the approved JPEG byte-for-byte. Feed crops use its decoded pixels.
                target.write_bytes(data)
                proof.update(source_kind=KIND,sha256=card['asset'],archive_key=key,
                             archive_origin=card,archive_policy=1,original_scene_error=reason[:500],
                             target_source_sha256=source)
                Path(str(target)+'.proof.json').write_text(json.dumps(proof,ensure_ascii=False))
                for name in (proof['feed_preview'],proof['thumbnail'],target.name,target.name+'.proof.json'):
                    (Path(tmp)/name).replace(out.parent/name)
            print('[封面] 原片无合格全脸无字画面，使用已核验资料人像',key,flush=True)
            return proof
        except Exception as exc:
            print('[封面] 资料人像候选不可用',key,type(exc).__name__,flush=True)
    return None


def bind(meta):
    proof=meta.get('cover_proof') or {}
    if proof.get('source_kind')!=KIND:
        return
    proof['target_video_sha256']=meta['fingerprints']['sha256']
    meta.update(cover_person_image_source=KIND,cover_fallback_reason=proof['original_scene_error'])
    if not valid(meta):
        raise ValueError('资料人像与成片来源或身份不匹配')


def valid(meta):
    """Same predicate for story proof, inventory, slot selection and upload."""
    try:
        p=meta['cover_proof']
        card=CARDS[p['archive_key']]
        source=meta['source_sha256']
        video=meta['fingerprints']['sha256']
        return (meta.get('speaker','林园')=='林园' and meta.get('render_mode')!='audio_card'
                and meta.get('cover_person_image_source')==p['source_kind']==KIND
                and meta.get('cover_person_image_verified') is True
                and meta.get('cover_style','scene')==p['style']=='scene'
                and p['archive_policy']==1 and p['archive_origin']==card
                and card['asset']==p['sha256'] and card['origin']!=source
                and p['original_scene_error'].strip() and p['cover_layout_version']==3
                and p['no_added_text'] is True and p['face_fully_visible'] is True
                and p['feed_safe_face'] is True and p['feed_safe_crop']==[160,0,1120,720]
                and _sha(source) and p['target_source_sha256']==source
                and _sha(video) and p['target_video_sha256']==video==meta.get('sha256',video)
                and _strong(p['source_identity']))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
