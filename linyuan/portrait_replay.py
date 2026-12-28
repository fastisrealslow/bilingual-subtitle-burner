"""Verified portrait layout replay from an accepted moving video card."""

import json
import os
from pathlib import Path
import re
import subprocess

import presentation


def move_ass(source, target, old_region, new_region, font, *, line_capacity=None, canvas=None):
    """Translate the producer's original single-line ASS cues without reflow."""
    def anchor(rect):
        return f'{rect["x"] + rect["width"] // 2},{rect["y"] + rect["height"] // 2}'

    source_position = r'\pos(' + anchor(old_region) + ')'
    target_position = r'\pos(' + anchor(new_region) + ')'
    font_scale = canvas['width'] / 720 if canvas else 1
    result = []
    for line in source.read_text(encoding='utf-8-sig').splitlines():
        if canvas and line.startswith(('PlayResX:', 'PlayResY:')):
            key = 'width' if line.startswith('PlayResX:') else 'height'
            line = line.split(':', 1)[0] + f': {canvas[key]}'
        if line.startswith('Style: ZH,'):
            fields = line.split(',')
            fields[1] = font
            fields[2] = str(round(int(fields[2]) * font_scale))
            line = ','.join(fields)
        if line.startswith('Dialogue:'):
            fields = line.split(',', 9)
            match = re.fullmatch(r'\{\\an5(\\pos\(\d+,\d+\))\\fs\d+\}[^{}\\]+', fields[9])
            if not match or match[1] != source_position:
                raise ValueError('旧字幕不是已核验的单行独立字幕，无法原样移动')
            line = line.replace(source_position, target_position, 1)
            if font_scale != 1:
                line = re.sub(r'\\fs(\d+)', lambda size: r'\fs' + str(round(int(size[1]) * font_scale)), line, count=1)
            if line_capacity is not None:
                prefix, plain = line.split('}', 1)
                lines = presentation.wrap_words(plain, line_capacity)
                if not 1 <= len(lines) <= 2 or ''.join(lines) != plain:
                    raise ValueError('单人画内字幕无法在原字号下放入两行')
                line = prefix + '}' + r'\N'.join(lines)
        result.append(line)
    target.write_text('\n'.join(result), encoding='utf-8-sig')


def footer_background(original, footer, captions, duration):
    """Check that the old ASS sits on a flat card layer before restoring it."""
    import cv2
    import numpy as np

    y, height = footer['y'], footer['height']
    sample_row = y - 8
    previous = .45
    times = []
    for row in [*captions, {'start_sec': duration - .45, 'end_sec': duration}]:
        if row['start_sec'] - previous >= .12:
            times.append((previous + row['start_sec']) / 2)
        previous = max(previous, row['end_sec'])
    if len(times) < 2:
        raise ValueError('旧片缺少可核验字幕底色的停顿')
    cap = cv2.VideoCapture(str(original))
    try:
        for time in times[::max(1, len(times) // 6)]:
            cap.set(cv2.CAP_PROP_POS_MSEC, time * 1000)
            ok, frame = cap.read()
            if not ok:
                raise ValueError('无法验证旧字幕下方的实际底色')
            diff = np.abs(frame[y:y + height].astype('int16') - frame[sample_row].astype('int16'))
            if diff.max() > 12:
                raise ValueError('旧字幕区包含底色和字幕之外的内容')
    finally:
        cap.release()
    return sample_row


def fixed_window(boxes, live, output):
    """One crop for the full clip. Preserve all height, never chase a moving speaker."""
    import math
    from statistics import median
    height = live['height']
    width = 2 * round(height * output['width'] / output['height'] / 2)
    if not boxes or width > live['width']:
        raise ValueError('没有足够的单人画面')
    # complete_face requires at least eight pixels of clearance on each side.
    low = max(0, 2 * math.ceil(max(x+w+8-width for x,_,w,_ in boxes)/2))
    high = min(live['width']-width, 2 * math.floor(min(x-8 for x,_,_,_ in boxes)/2))
    if low > high:
        raise ValueError('全片无固定取景能保留完整人脸')
    center = median(x+w/2 for x,_,w,_ in boxes)
    return (int(max(low, min(high, 2*round((center-width/2)/2)))), 0, width, height)


def crop_scales(crop, live, output):
    x, y, width, height = crop
    scale_x, scale_y = output['width'] / max(1, width), output['height'] / max(1, height)
    if (any(n % 2 or n < 0 for n in crop)
            or x + width > live['width'] or y + height > live['height']
            or max(scale_x, scale_y) > 2 or abs(scale_x - scale_y) > .015):
        raise ValueError('放大须在原真人区内等比取景，归档画面二次放大不超过两倍')
    return scale_x, scale_y


def archive_fit(boxes, live, output, caption_top):
    """Keep the widest required subject span and a single scale for the entire take."""
    if not boxes:
        raise ValueError('缺少整段人物定位')
    minimum = (caption_top-output['y'] if caption_top is not None else output['height'])
    for height in range(output['height'],max(632,minimum)-1,-4):
        active=dict(output,height=height)
        try:
            crop=fixed_window(boxes,live,active)
            sx,sy=crop_scales(crop,live,active)
        except ValueError:
            continue
        if caption_top is None or output['y']+max(y+h for _,y,_,h in boxes)*sy+4 < caption_top:
            return crop,active,sx,sy
    raise ValueError('全片无同时保留完整人脸和画内字幕余量的固定取景')


def archive_scale_filter(region, enlargement):
    width,height=region['width'],region['height']
    active=(enlargement or {}).get('active_height',height)
    scale=f'scale={width}:{active}:flags=lanczos,setsar=1'
    if active==height:
        return scale
    if active%2 or not 632<=active<height:
        raise ValueError('真人画面下沿延展超过上限')
    # Only extend the bottom row of the verified, caption-free moving picture.
    # Do not reflect faces, stretch the subject or import any of the old subtitle band.
    pad=height-active
    return (scale+f',pad={width}:{height}:0:0,fillborders=bottom={pad}:mode=smear,'
            f'split[sharp][edge];[edge]crop={width}:{pad}:0:{active},gblur=sigma=18[soft];'
            f'[sharp][soft]overlay=0:{active}:shortest=1')


def projected_portraits(tracking,total,dimensions):
    """Locate only already verified fixed photographs on a freshly encoded plate."""
    if not (tracking and tracking.get('passed') and total>0
            and tracking.get('encoded_frames')==tracking.get('decoded_frames')==tracking.get('frames')==total):
        return []
    framing=tracking.get('framing') or {}
    panel=framing.get('fixed_panel') or {}
    fixed=framing.get('static_portrait') or {}
    if not (panel.get('verified_frames')==fixed.get('reverified_frames')==total
            and dimensions==(680,752) and panel.get('output_size')==list(dimensions)
            and panel.get('detection_area')):return []
    x,y,w,h=panel['crop']
    u,v,_,_=panel['detection_area']
    rw,rh=panel['active_size']
    offset=(dimensions[0]-rw)//2
    projected=[]
    for a,b,c,d in fixed.get('boxes',[]):
        if min(c,d)<20 or max(c,d)>72:continue
        projected.append((offset+round((a+u-x)*rw/w),round((b+v-y)*rh/h),round(c*rw/w),round(d*rh/h)))
    return projected


def photograph_only(image,people,expected,patches,used):
    """Check stationary secondary detections against both source location and plate pixels."""
    import cv2
    from guest_panel import portrait_core
    if not expected or len(people)>1+len(expected):return False
    seen=set()
    for face in people:
        if min(face[2:4])>=96:continue
        if min(face[2:4])<48:continue
        box=next((b for b in expected if max(abs(f-t) for f,t in zip(face[:4],b))<=9),None)
        if not box or box in seen:return False
        seen.add(box)
        used.add(box)
        x,y,w,h=box
        if x<0 or y<0 or x+w>image.shape[1] or y+h>image.shape[0]:return False
        patch=portrait_core(image,box)
        if patch.std()<8:return False
        if box not in patches or patches[box] is None:return False
        if cv2.absdiff(patch,patches[box]).mean()>9:return False
    return True


def validate_enlargement(original, live, crop, output, *, caption_top=None,tracking=None):
    """Accept only a bounded uniform scale with headroom in the saved scene."""
    import cv2
    import math
    from live_tracking import complete_face
    from produce_cn import _local_face_models

    if crop is not None:
        scale_x, scale_y = crop_scales(crop, live, output)
    sampled = []
    cap = cv2.VideoCapture(str(original))
    detector = cv2.FaceDetectorYN.create(str(_local_face_models()[0]), '',
        (live['width'], live['height']), score_threshold=.75, nms_threshold=.3)
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not total or not fps:
            raise ValueError('无法读取真人区取景复检时间轴')
        expected=projected_portraits(tracking,total,(live['width'],live['height']))
        patches={};used=set()
        samples = max(12, math.ceil(total / fps * 2))
        for i in range(samples):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + .5) / samples))
            ok, frame = cap.read()
            if not ok:
                raise ValueError('放大真人区取景复检抽帧不足')
            left, top = live['x'], live['y']
            image = frame[top:top + live['height'], left:left + live['width']]
            if expected:
                from guest_panel import portrait_core
                for box in expected:
                    x0,y0,w0,h0=box
                    if x0<0 or y0<0 or x0+w0>image.shape[1] or y0+h0>image.shape[0]:continue
                    patch=portrait_core(image,box)
                    if i==0:patches[box]=patch.copy() if patch.std()>=8 else None
                    elif patches[box] is not None and cv2.absdiff(patches[box],patch).mean()>9:
                        if box in used:raise ValueError('固定背景照片在成片中发生移动')
                        patches[box]=None
            _, found = detector.detect(image)
            # Use the existing production minimum for a same-screen face.
            faces = [] if found is None else [f for f in found if min(f[2:4]) >= 96]
            if (crop is None or (output['width'],output['height'])==(680,752)) and (
                    len(faces)!=1 or (sum(min(f[2:4])>=48 for f in found)!=1
                    and not (crop is not None and photograph_only(image,
                        [f for f in found if min(f[2:4])>=48],expected,patches,used)))):
                raise ValueError(f'第 {i + 1} 帧无法确认单一完整人物，保留原版')
            sampled.append([tuple(map(float, f[:4])) for f in faces])
    finally:
        cap.release()
    automatic = crop is None
    if automatic:
        crop,active,scale_x,scale_y=archive_fit([faces[0] for faces in sampled],live,output,caption_top)
    x, y, width, height = crop
    footer=None
    for i, faces in enumerate(sampled):
        if not faces or any(not complete_face((fx - x, fy - y, w, h), width, height)
                            for fx, fy, w, h in (f[:4] for f in faces)):
            raise ValueError(f'放大真人区在第 {i + 1} 个抽检帧缺少完整人脸及头顶余量')
        if caption_top is not None and any(
                output['y'] + (f[1] - y + f[3]) * scale_y >= caption_top for f in faces):
            fit=(((tracking or {}).get('framing') or {}).get('caption_fit') or {})
            if (not tracking or fit.get('background')!='plain' or automatic or len(faces)!=1
                    or tuple(crop)!=(0,0,680,752) or (live['x'],live['y'])!=(0,0)
                    or scale_x!=1 or scale_y!=1):
                raise ValueError(f'画内字幕在第 {i + 1} 个抽检帧可能遮住人物面部')
            # The detector may extend its estimated rectangle into a solid
            # pad. Re-read every pixel under the subtitles before concluding
            # that the video and the caption area are physically separate.
            if not footer:
                from guest_panel import verify_empty_footer
                footer=verify_empty_footer(original,tracking,output,caption_top)
                fit['verified_footer']=footer
            if any(fy+.95*fh>=footer['solid_from'] for _,fy,_,fh in faces):
                raise ValueError('人脸下缘与实测留白距离异常')
    proof = dict(sampled_frames=samples, archive_scale=round(max(scale_x, scale_y), 3))
    if automatic:
        proof.update(crop_in_original_window=list(crop), framing_mode='fixed_guest',
                     active_height=active['height'], bottom_extension=output['height']-active['height'])
    return proof


def audio_alignment(original, source, anchor, duration):
    import numpy as np

    def pcm(path, start, length):
        audio = subprocess.check_output(['ffmpeg', '-v', 'error', '-ss', str(start), '-i', str(path),
            '-t', str(length), '-map', '0:a:0', '-ac', '1', '-ar', '8000', '-f', 's16le', '-'], timeout=40)
        return np.frombuffer(audio, dtype=np.int16).astype(float)

    alignment = []
    for frac in (.18, .43, .70):
        time = duration * frac
        before = pcm(original, time, 1)
        after = pcm(source, anchor + time - .22, 1.44)
        if len(before) != 8000 or len(after) < len(before):
            raise ValueError('素材缺少可用于对齐的完整原声片段')
        power = np.cumsum(np.insert(after ** 2, 0, 0))
        denom = np.sqrt(np.maximum(1., power[len(before):] - power[:-len(before)])) * np.linalg.norm(before)
        if not denom.size or min(denom) == 0:
            raise ValueError('无法核对画面的原声时间轴')
        similarity = np.correlate(after, before, mode='valid') / denom
        best = int(np.argmax(similarity))
        alignment.append((best / 8000 - .22, float(similarity[best])))
    shifts = [t for t, _ in alignment]
    if max(shifts) - min(shifts) > .04 or min(score for _, score in alignment) < .55:
        raise ValueError('画面与原投稿的原声匹配不足')
    return shifts, alignment


class ArchiveFramingError(ValueError):
    """Retry only this failure from an exact original, without weakening gates."""


def track_original(mother, original, meta, work, region, caption_top):
    import live_tracking
    import produce_cn as producer

    if producer._file_sha256(mother) != meta['source_sha256'] or len(meta['segments']) != 1:
        raise ValueError('原片指纹不一致或选段不连续')
    segment = meta['segments'][0]
    start = segment['start']
    duration = segment['end']-start
    if abs(duration-meta['duration_sec']) > .1:
        raise ValueError('选段时长与交付不一致')
    shifts, alignment = audio_alignment(original, mother, start, duration)
    if any(abs(t) > .04 for t in shifts):
        raise ValueError('原片与成片声音时间偏移超过一帧')
    dest = work/'tracked.mp4'
    marks = producer.selected_segment_exclusions(mother, start, duration, work/'source-corners')
    tracking = live_tracking.render_tracked(mother, start, duration, dest,
        producer._download_speaker_reference(meta['speaker'],work), producer._local_face_models(),
        producer.LOCAL_FACE_COSINE_THRESHOLD, exclusions=marks, guest_only=True,
        overlay_probe=lambda frame,n: producer.selected_frame_logos(frame,work/'source-corners',n,shot_local=True),
        output_size=(region['width'],region['height']))
    if not tracking['passed'] or tracking['other_face_frames']:
        raise ValueError('原片未能保持林园单人画面')
    rect = {**region,'x':0,'y':0}
    producer.verify_live_region_after_render(dest, live_region=rect)
    producer.verify_prepared_live_motion(dest, work/'source-motion.json')
    producer.verify_review_tiled_source_marks(dest, 0, duration, work/'source-marks.json')
    checked = validate_enlargement(dest, rect, (0,0,rect['width'],rect['height']), region, caption_top=caption_top)
    checked.update(framing_mode='tracked_guest',source_sha256=meta['source_sha256'],
                   same_audio_alignment=alignment,source_start_sec=start,matched_frames=tracking['matched_frames'])
    return dest, checked, tracking['framing']


def aligned_paired_source(original, meta, source_dir, crop, work):
    """Bind the source cameras to the accepted audio and retain both panes."""
    import cv2
    import numpy as np
    import produce_cn as producer
    from live_tracking import complete_face

    source_dir = Path(source_dir)
    source = source_dir / 'source.mp4'
    quality = json.loads((source_dir / 'quality.json').read_text())
    info = json.loads((source_dir / 'source_info.json').read_text())
    if quality.get('passed') is not True or producer._file_sha256(source) != quality.get('source_sha256'):
        raise ValueError('双人原素材缺少通过的画质及来源核验')
    (segment,) = meta['segments']
    if [segment['start'], segment['end']] != info['historical_range']:
        raise ValueError('双人素材与原投稿选段不一致')
    width, height = producer.video_size(source)
    x, y, w, h = crop
    if x != 0 or w != width or y < 0 or h <= 0 or y + h > height or any(n % 2 for n in crop):
        raise ValueError('双人布局必须完整保留原画宽度，只去掉上下边带')
    anchor = segment['start'] - info['origin']
    duration = meta['duration_sec']

    shifts, alignment = audio_alignment(original, source, anchor, duration)
    start = anchor + float(np.median(shifts))
    producer.verify_review_tiled_source_marks(source, start, start + duration, work / 'paired-source-marks.json')

    cap = cv2.VideoCapture(str(source))
    detector = cv2.FaceDetectorYN.create(str(producer._local_face_models()[0]), '',
        (width, height), score_threshold=.75, nms_threshold=.3)
    samples = max(12, round(duration / 3))
    faces_kept = both = 0
    try:
        for i in range(samples):
            cap.set(cv2.CAP_PROP_POS_MSEC, (start + duration * (i + .5) / samples) * 1000)
            ok, frame = cap.read()
            if not ok:
                raise ValueError('双人原素材复检抽帧不足')
            _, found = detector.detect(frame)
            faces = [] if found is None else [f for f in found if min(f[2:4]) >= 48]
            if any(not complete_face((fx, fy - y, fw, fh), w, h)
                   for fx, fy, fw, fh in (f[:4] for f in faces)):
                raise ValueError(f'双人画面第 {i + 1} 个抽检帧的人脸超出洁净画窗')
            both += len(faces) >= 2
            faces_kept += len(faces)
    finally:
        cap.release()
    if both < samples / 2:
        raise ValueError('双人原画未能确认两侧画窗都有完整人脸')
    return source, start, dict(source_sha256=quality['source_sha256'], crop_xywh=list(crop),
        source_start_sec=start, same_audio_alignment=alignment, sampled_frames=samples,
        frames_with_both_faces=both, complete_faces_checked=faces_kept)


def single_person_turns(plan_path, input_sha256, region, paired_crop, duration, *, framing_preview=False):
    from math import isfinite

    plan = json.loads(Path(plan_path).read_text())
    if plan.get('input_sha256') != input_sha256:
        raise ValueError('单人取景计划与已验收原片指纹不一致')
    _, y, width, height = paired_crop
    panes = plan['panes']
    host_turns = plan['host_turns']
    if framing_preview and host_turns:
        raise ValueError('放大构图预览只支持全程固定主讲人的镜头')
    # The larger visual trial is tagged for review only. Standard replays
    # continue to enforce the source magnification ceiling of two.
    scale_limit = 2.52 if framing_preview else 2
    reviewed_panes = [(panes['guest'], width // 2)]
    if host_turns:
        reviewed_panes.append((panes['host'], 0))
    for crop, left in reviewed_panes:
        x, top, w, h = crop
        if (w <= 0 or h <= 0 or any(v % 2 for v in crop) or x < left or x + w > left + width // 2
                or top < y or top + h > y + height or max(region['width'] / w, region['height'] / h) > scale_limit
                or abs(region['width'] / w - region['height'] / h) > .015):
            raise ValueError(f'单人画窗必须等比、在各自源画窗内，且放大不超过 {scale_limit:g} 倍')
    if not host_turns:
        return panes, host_turns, None  # The standard identity check covers the entire clip.
    guests = []
    previous = 0
    for start, end in host_turns:
        if not (isfinite(start) and isfinite(end) and previous <= start < end <= duration):
            raise ValueError('主持人发言时间重复或超出原片')
        if start - previous >= 1:
            guests.append((previous + .3, start - .3))
        previous = end
    if duration - previous >= 1:
        guests.append((previous + .3, duration - .3))
    length = sum(end - start for start, end in guests)
    if length < 6:
        raise ValueError('发言者切镜缺少可核验主持人轮次或林园画面')
    target_times = []
    for i in range(6):
        remaining = length * (i + .5) / 6
        for start, end in guests:
            if remaining < end - start:
                target_times.append(start + remaining)
                break
            remaining -= end - start
    return panes, host_turns, target_times


def paired_picture_rows(source, start, duration):
    """Locate a persistent, full-width picture between template text bands."""
    import cv2
    import numpy as np

    cap = cv2.VideoCapture(str(source))
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    samples = []
    try:
        for i in range(7):
            cap.set(cv2.CAP_PROP_POS_MSEC, 1000 * (start + duration * (i + .5) / 7))
            ok, frame = cap.read()
            if not ok:
                raise ValueError('自动定位双人画窗时无法读取源画面')
            margin = max(2, width // 40)
            gray = cv2.cvtColor(frame[:, margin:-margin], cv2.COLOR_BGR2GRAY)
            samples.append(gray.std(axis=1))
    finally:
        cap.release()
    rows = np.flatnonzero(np.quantile(samples, .25, axis=0) > 18)
    runs = np.split(rows, np.flatnonzero(np.diff(rows) != 1) + 1)
    picture = max(runs, key=len)
    if not width or width % 4 or len(picture) < width * .65 or len(picture) > height * .85:
        raise ValueError('没有定位到独立的左右双人原画区')
    top = int(picture[0]) // 2 * 2
    bottom = min(height // 2 * 2, (int(picture[-1]) // 2 + 2) * 2)
    return (0, top, width, bottom - top)


def automatic_guest_pane(source, start, duration, crop, region, reference):
    """Confirm which pane contains the reference guest, then crop inside it."""
    import cv2
    from live_tracking import complete_face, reference_faces
    import produce_cn as producer

    _, top, width, height = crop
    cap = cv2.VideoCapture(str(source))
    frames = []
    try:
        for i in range(12):
            cap.set(cv2.CAP_PROP_POS_MSEC, 1000 * (start + duration * (i + .5) / 12))
            ok, frame = cap.read()
            if not ok:
                raise ValueError('自动取景身份复检抽帧不足')
            frames.append(frame[top:top+height, :width])
    finally:
        cap.release()
    faces = reference_faces(frames, reference, producer._local_face_models(),
                            producer.LOCAL_FACE_COSINE_THRESHOLD)
    panes = {int(x + w / 2 >= width / 2) for x, _, w, _ in faces}
    if len(faces) < 10 or len(panes) != 1:
        raise ValueError('自动取景未能在同一侧稳定识别主讲人')
    side = panes.pop()
    pane_width = width // 2
    aspect = region['width'] / region['height']
    out_w = min(pane_width - 4, int((height - 12) * aspect) // 2 * 2)
    out_h = 2 * round(out_w / aspect / 2)
    x = side * pane_width + (pane_width - out_w) // 4 * 2
    y = top + height - out_h - 6
    if out_w <= 0 or out_h <= 0 or any(not complete_face((fx-x, fy-(y-top), w, h), out_w, out_h)
                                      for fx, fy, w, h in faces):
        raise ValueError('自动取景没有足够的头顶、左右及下颌余量')
    return [x, y, out_w, out_h], {'matched_samples': len(faces), 'samples': len(frames),
        'selected_pane': 'right' if side else 'left'}


def reframe(meta, directory, work, *, enlarged_crop=None, paired_source=None, paired_crop=None,
            turn_plan=None, compact_portrait=False, full_width_preview=False, auto_fixed_guest=False,
            output_window=None, stock_release=False, mother=None):
    import landscape
    import produce_cn as producer
    from caption_readability import display_payload_text, replay_edit_proof
    from editorial_policy import subtitle_files_text, text_digest

    if mother is not None and not stock_release:
        raise ValueError('原片重建只用于自动化库存复检')
    if stock_release:
        if (os.environ.get('LINYUAN_LAYOUT_RELEASE') != '1'
                or os.environ.get('LINYUAN_LAYOUT_REVIEW') == '1'
                or any(v is not None for v in (enlarged_crop, paired_source, paired_crop, turn_plan, output_window))
                or compact_portrait or full_width_preview or auto_fixed_guest
                or meta.get('layout_review_only') or meta.get('portrait_reframe')
                or meta.get('corner_review', {}).get('passed') is not True):
            raise ValueError('库存升级仅接受已核验的原始真人画窗和自动取景')
    elif os.environ.get('LINYUAN_LAYOUT_REVIEW') != '1':
        raise ValueError('竖版字幕重排只用于离线审阅')
    old_layout = meta['layout_proof']
    original = directory / meta['final']
    original_sha = producer._file_sha256(original)
    live = producer.LIVE_REGION
    footer = old_layout['subtitle_region']
    if (meta.get('render_mode') != 'live_video_card'
            or meta.get('audio_card_template') != 'live_editorial_v4_readable'
            or old_layout['canvas'] != {'width': 720, 'height': 1280}
            or old_layout.get('live_region', live) != live
            or footer != presentation.live_card_layout()['subtitle_region']
            or old_layout.get('live_card_theme') != 'contrast'
            or meta.get('interview_context')
            or meta.get('fingerprints', {}).get('sha256') != original_sha
            or meta.get('corner_review', {}).get('media_sha256') != original_sha):
        raise ValueError('缺少已核验的旧竖版画幅及独立字幕区域')
    single_guest = turn_plan is not None or auto_fixed_guest
    if single_guest and paired_source is None:
        raise ValueError('发言者切镜必须从已核验的双人原画提取')
    if (compact_portrait or full_width_preview) and not single_guest:
        raise ValueError('较宽的竖屏画窗只用于已经指定洁净人物画窗的审阅')
    if compact_portrait and full_width_preview:
        raise ValueError('较宽画窗预览须选择一个画布尺寸')
    if output_window is not None and (enlarged_crop is None or paired_source is not None):
        raise ValueError('指定输出画窗只用于已核验竖版的画面重排')
    if auto_fixed_guest and paired_crop is None:
        info = json.loads((Path(paired_source) / 'source_info.json').read_text())
        paired_crop = paired_picture_rows(Path(paired_source) / 'source.mp4',
            meta['segments'][0]['start'] - info['origin'], meta['duration_sec'])
    if single_guest:
        region = dict(x=124, y=256, width=472, height=752)
    elif paired_source is not None:
        width = presentation.PORTRAIT_LARGE_LIVE_REGION['width']
        if not paired_crop or min(paired_crop[2:]) <= 0 or width > 2 * paired_crop[2]:
            raise ValueError('双人洁净画窗尺寸不足')
        height = 2 * round(width * paired_crop[3] / paired_crop[2] / 2)
        if height < 240 or height > presentation.PORTRAIT_LARGE_LIVE_REGION['height']:
            raise ValueError('双人洁净画窗不符合等比例竖屏布局')
        region = {**presentation.PORTRAIT_LARGE_LIVE_REGION, 'height': height}
    else:
        region = live if enlarged_crop is None and not stock_release else presentation.PORTRAIT_LARGE_LIVE_REGION
    if compact_portrait:
        region = dict(x=52, y=184, width=472, height=704)
    elif full_width_preview:
        region = dict(x=64, y=228, width=592, height=884)
    elif output_window is not None:
        x, y, width, height = output_window
        if (min(x, y) < 0 or min(width, height) < 240 or any(v % 2 for v in output_window)
                or x + width > 720 or y + height > 1280):
            raise ValueError('指定画窗必须完整位于 720×1280 竖版内，并使用偶数坐标与尺寸')
        region = dict(x=x, y=y, width=width, height=height)
    spec = presentation.portrait_review_layout(old_layout['live_card_theme'], region)
    if single_guest:
        spec.update(subtitle_max_lines=2, line_capacity=9)
        spec['subtitle_region'].update(y=820, height=152)
    if compact_portrait:
        spec.update(canvas=dict(width=576, height=1024), subtitle_font_px=35, line_capacity=11)
        spec['subtitle_region'].update(y=770, height=112)
    elif full_width_preview:
        spec['line_capacity'] = 11
        spec['subtitle_region'].update(y=962, height=140)
    captions = landscape.read_captions(directory, meta['subtitle_files'])
    text = subtitle_files_text(directory, meta['subtitle_files'])
    if text_digest(text) != meta['subtitle_text_sha256']:
        raise ValueError('旧字幕文件与成片字幕指纹不一致')
    (proof_name,) = meta['subtitle_edit_proofs']
    _, display = replay_edit_proof(json.loads((directory / proof_name).read_text()))
    if display_payload_text(display) != display_payload_text(text):
        raise ValueError('旧字幕与原始转写编辑证明不一致')
    duration = meta['duration_sec']
    target_times = None
    host_turns = []
    if turn_plan is not None:
        panes, host_turns, target_times = single_person_turns(turn_plan, original_sha, region, paired_crop, duration,
                                                             framing_preview=full_width_preview)
        if compact_portrait and host_turns:
            raise ValueError('窄边距竖版只用于全程固定主讲人的镜头')
    font = os.environ.get('ZH_FONT', 'Noto Sans CJK SC')
    matched = subprocess.check_output(['fc-match', '-f', '%{family}', font], text=True)
    if font.casefold() not in matched.casefold():
        raise ValueError('竖版字幕字体不可用：' + font)
    source_ass = directory / meta['subtitle_files'][0]
    subtitle = directory / ('portrait-' + source_ass.name)
    move_ass(source_ass, subtitle, footer, spec['subtitle_region'], font,
             line_capacity=spec['line_capacity'] if single_guest else None,
             canvas=spec['canvas'] if compact_portrait else None)
    if landscape.read_captions(directory, [subtitle.name]) != captions:
        raise ValueError('竖屏重排改变了原字幕内容或时间点')

    work.mkdir(parents=True, exist_ok=True)
    plate = work / 'portrait-caption-free.mp4'
    target = work / 'portrait.mp4'
    inputs = ['-i', str(original)]
    enlargement = None
    title_proof = meta.get('video_title_proof')
    if enlarged_crop is None and paired_source is None and not stock_release:
        # Restore only the generated flat footer, following the original fades.
        sample_row = footer_background(original, footer, captions, duration)
        picture = (f'[0:v]split[full][sample];[sample]crop=iw:2:0:{sample_row},'
                   f'scale=iw:{footer["height"]}:flags=neighbor[background];'
                   f'[full][background]overlay=0:{footer["y"]}[v]')
    else:
        if mother is not None:
            tracked, enlargement, framing = track_original(mother, original, meta, work, region,
                                                             spec['subtitle_region']['y'])
            meta = {**meta, 'framing_proofs':[framing]}
            inputs += ['-i',str(tracked)]
            video_stream, card_stream = '[1:v]', '[2:v]'
            frames = int(producer.probe(original,'stream=nb_frames'))
            clock = f'setpts=PTS-STARTPTS,fps=30,tpad=stop_mode=clone:stop=2,trim=end_frame={frames},'
            crop = 'null'
        elif paired_source is None:
            try:
                enlargement = validate_enlargement(original, live, enlarged_crop, region,
                                                    caption_top=spec['subtitle_region']['y'])
            except ValueError as exc:
                if not stock_release:
                    raise
                raise ArchiveFramingError(str(exc)) from exc
            if stock_release:
                enlarged_crop = enlargement['crop_in_original_window']
            x, y, width, height = enlarged_crop
            crop = f'crop={width}:{height}:{live["x"] + x}:{live["y"] + y}'
            enlargement['crop_in_original_window'] = list(enlarged_crop)
            video_stream, card_stream = '[0:v]', '[1:v]'
            clock = ''
        else:
            source, start, enlargement = aligned_paired_source(original, meta, paired_source, paired_crop, work)
            if auto_fixed_guest:
                guest_crop, detection = automatic_guest_pane(source, start, duration, paired_crop, region,
                    producer._download_speaker_reference(meta['speaker'], work))
                gw, gh = guest_crop[2:]
                scales = (region['width'] / gw, region['height'] / gh)
                limit = 2.52 if full_width_preview else 2
                if max(scales) > limit or abs(scales[0] - scales[1]) > .015:
                    raise ValueError('自动取景尺寸超出此预览的等比放大范围')
                panes = {'guest': guest_crop}
                enlargement['automatic_guest_detection'] = detection
            x, y, width, height = paired_crop
            crop = f'crop={width}:{height}:{x}:{y}'
            frames = int(producer.probe(original, 'stream=nb_frames'))
            inputs += ['-ss', str(start), '-i', str(source)]
            video_stream, card_stream = '[1:v]', '[2:v]'
            clock = f'setpts=PTS-STARTPTS,fps=30,trim=end_frame={frames},'
        card = work / 'portrait-card.png'
        portrait = producer.extract_audio_card_portrait(
            producer._download_speaker_reference(meta['speaker'], work), work / 'portrait-reference.png')
        producer.make_audio_card(card, meta['speaker'], meta['cover_title'],
            portrait_path=portrait, require_portrait=True, live_video=True,
            live_theme=old_layout['live_card_theme'], live_region=region, **spec['canvas'])
        meta = {**meta, 'brand_watermark': {**(meta.get('brand_watermark') or {}),
                                            'width_ratio': producer.BRAND_WATERMARK_WIDTH_RATIO}}
        title_proof = json.loads(card.with_suffix('.png.title-proof.json').read_text())
        inputs += ['-loop', '1', '-framerate', '30', '-i', str(card)]
        scale = archive_scale_filter(region,enlargement)
        if not single_guest:
            picture = f'{video_stream}{clock}{crop},{scale}[live];'
        elif not host_turns:
            xg, yg, wg, hg = panes['guest']
            picture = f'{video_stream}{clock}crop={wg}:{hg}:{xg}:{yg},{scale}[live];'
            enlargement.update(framing_mode='fixed_guest', panes={'guest': panes['guest']}, host_turns=[])
            if full_width_preview:
                enlargement['framing_preview_source_scale'] = max(region['width'] / wg, region['height'] / hg)
        else:
            xh, yh, wh, hh = panes['host']
            xg, yg, wg, hg = panes['guest']
            show_host = '+'.join(f'gte(t,{start:.6f})*lt(t,{end:.6f})' for start, end in host_turns)
            picture = (f'{video_stream}{clock}split[question][answer];'
                       f'[question]crop={wh}:{hh}:{xh}:{yh},{scale}[host];'
                       f'[answer]crop={wg}:{hg}:{xg}:{yg},{scale}[guest];'
                       f"[guest][host]overlay=enable='{show_host}':shortest=1[live];")
            enlargement.update(panes=panes, host_turns=host_turns, guest_identity_sample_times=target_times)
        picture += f'{card_stream}[live]overlay={region["x"]}:{region["y"]}:shortest=1[v]'
    timeout = max(180, int(duration * 5))
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', *inputs,
                    '-filter_complex_threads', '2', '-filter_complex', picture,
                    '-map', '[v]', '-map', '0:a:0', '-c:a', 'copy', '-c:v', 'libx264',
                    '-preset', 'veryfast', '-crf', '0', '-pix_fmt', 'yuv420p', str(plate)],
                   check=True, timeout=timeout)
    producer.burn_review_captions(plate, subtitle, target, timeout)
    if producer.probe(target, 'stream=nb_frames') != producer.probe(original, 'stream=nb_frames'):
        raise ValueError('竖屏重排改变了原成片帧数')
    timeline = presentation.verify_caption_av_timeline(target, captions, duration)
    checks = presentation.verify_render(target, spec)
    checks.update(producer.verify_live_region_after_render(target, live_region=region,
                                                          caption_free_plate=plate))
    producer.verify_review_tiled_source_marks(plate, 0, duration, work / 'tiled-review.json')
    identity = producer.verify_final_live_identity(target, work, meta['speaker'], None,
                                                   live_region=region, target_times=target_times)
    audio_hashes = [subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path),
        '-map', '0:a:0', '-c', 'copy', '-f', 'hash', '-hash', 'sha256', '-'], text=True)
        for path in (original, target)]
    if audio_hashes[0] != audio_hashes[1]:
        raise ValueError('竖版重排改变了原成片音轨')
    fingerprints = producer.build_content_fingerprints(target, text)
    for key in ('transcript_ngrams', 'transcript_simhash'):
        if key in meta['fingerprints']:
            fingerprints[key] = meta['fingerprints'][key]
    preview, sheet = producer.make_review_assets(target, directory, '-portrait', duration)
    target.replace(original)
    return {**meta, **checks, **({} if stock_release else {'layout_review_only': True}), 'layout_proof': spec,
            'resolution': {**spec['canvas'], 'short_edge': spec['canvas']['width']},
            'fingerprints': fingerprints, 'subtitle_files': [subtitle.name], 'video_title_proof': title_proof,
            'subtitle_timing_verified': True, 'subtitle_timing_proof': timeline,
            'final_live_identity': identity, 'preview_30s': preview, 'contact_sheet_6': sheet,
            'portrait_reframe': dict(input_sha256=original_sha, source_window=live,
                output_window=region, enlargement=enlargement, subtitle_text_and_timing_preserved=True,
                audio_stream_verified_unchanged=True, original_asr_edit_proof_replayed=True)}
