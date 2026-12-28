"""CPU source-face tracking; every output frame comes from the same source time."""
import json
import hashlib
from pathlib import Path
import subprocess
import math
from collections import deque


def identity_sample_manifest(frames, same):
    import re
    result = []
    for i in same:
        if type(i) is not int or not 1 <= i <= len(frames):
            continue
        frame = Path(frames[i-1])
        if not re.fullmatch(r'identity(?:_scan|_sustained)?_[1-9][0-9]?\.jpg',frame.name):
            continue
        if frame.is_file() and not frame.is_symlink():
            result.append(dict(index=i, file=frame.name,
                               sha256=hashlib.sha256(frame.read_bytes()).hexdigest()))
    return result


def source_reference_samples(work,source_report):
    """Reuse source-gate matches for every layout, never unlabelled frames."""
    if source_report.get('passed') is not True:return []
    found=[]
    identity=source_report.get('visual_identity') or {}
    indices=identity.get('same_person_frames',[])
    if 'reference_samples' in identity:
        import re
        items=identity['reference_samples']
        if not isinstance(items,list):return []
        for row in items:
            if not isinstance(row,dict):continue
            i=row.get('index')
            name=row.get('file')
            if type(i) is not int or not 1<=i<=18 or i not in indices:continue
            if not isinstance(name,str) or not re.fullmatch(
                    r'identity(?:_scan|_sustained)?_[1-9][0-9]?\.jpg',name):continue
            path=Path(work)/name
            if (path not in found and not path.is_symlink() and path.is_file()
                    and hashlib.sha256(path.read_bytes()).hexdigest()==row.get('sha256')):
                found.append(path)
        return found
    # Only legacy reports lack a manifest. Never treat the sustained or
    # dense scan frame number as an index into the first six images.
    prefix='identity'
    if identity.get('sustained_appearance'):
        prefix='identity_sustained'
    elif len(identity.get('verified_window_frames') or [])==3:
        prefix='identity_scan'
    for i in indices:
        if type(i) is not int or not 1<=i<=(18 if prefix=='identity_scan' else 6):continue
        path=Path(work)/f'{prefix}_{i}.jpg'
        if path.is_file() and not path.is_symlink() and path not in found:found.append(path)
    return found


def verified_identity_gallery(identity,paths,load_features,similarity,threshold):
    """Every additional pose must match the original reference directly.

    Never grow the gallery transitively from newly accepted video frames.
    That would let a long shot gradually drift to a different participant.
    """
    identities=[identity];evidence=[]
    for path in paths:
        scores=[]
        for feature in load_features(path):
            score=float(similarity(identity,feature))
            if score>=threshold:
                identities.append(feature);scores.append(score)
        evidence.append(dict(file=Path(path).name,
            sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
            accepted_primary_scores=scores))
    return identities,evidence


def frame_interval(start,duration,fps,total_frames):
    """Use one frame grid for seek and length; never request frames past EOF."""
    if not all(math.isfinite(v) for v in (start,duration,fps)) or start<0 or duration<=0 or not 0<fps<=120:
        raise ValueError('动态取景时间或帧率无效')
    first=round(start*fps)
    count=round(duration*fps)
    if total_frames>0 and first+count>total_frames:
        shortage=first+count-total_frames
        if shortage>2:raise ValueError(f'源视频比选段短{shortage/fps:.3f}秒，须重新核对音视频边界')
        count=total_frames-first  # At most two frame rounding; no padding frames.
    if count<=0:raise ValueError('选段位于源视频帧范围之外')
    return first,count


def avoid_overlays(box, face, width, height, exclusions):
    """Translate the same-size crop around measured marks, preserving the face."""
    x,y,w,h=box
    # Normalized integer pixel bounds can round-trip as 156.00000000000003.
    # Remove only floating-point noise, not actual overlap or face margins.
    marks=[tuple(round(v*scale,6) for v,scale in zip(rect,(width,height,width,height)))
           for rect in exclusions]
    def overlaps(px,py):
        return any(px<c and px+w>a and py<d and py+h>b for a,b,c,d in marks)
    fx,fy,fw,fh=map(float,face[:4])
    # Feasible face margins are boundaries too. Only trying the original
    # centre and logo edges missed clean windows between them (#d1715b).
    xmin=max(0,fx+fw+8-w);xmax=min(width-w,fx-8)
    ymin=max(0,fy+fh+2-h);ymax=min(height-h,fy-max(8,fh*.22))
    if xmin>xmax or ymin>ymax:
        raise ValueError('来源取景无法保留完整人脸及头顶余量')
    xs={x,math.ceil(xmin/2)*2,math.floor(xmax/2)*2}
    ys={y,math.ceil(ymin/2)*2,math.floor(ymax/2)*2}
    for original,(a,b,c,d) in zip(exclusions,marks):
        xs.update((math.floor((a-w-4)/2)*2,math.ceil((c+4)/2)*2))
        # Full-width text bands already include their OCR safety expansion.
        # Adding another 4px and rounding again can miss a valid 2px-grid
        # position beside the chin (#0915 at source 799.1s). The final overlap
        # and complete-face checks below remain mandatory for every proposal.
        pad=0 if original[0]==0 and original[2]==1 else 4
        ys.update((math.floor((b-h-pad)/2)*2,math.ceil((d+pad)/2)*2))
    valid=[(px,py,w,h) for px in xs for py in ys
           if 0<=px<=width-w and 0<=py<=height-h
           and px+8<=fx and fx+fw<=px+w-8
           and py+max(8,fh*.22)<=fy and fy+fh<=py+h-2
           and not overlaps(px,py)]
    if not valid:
        raise ValueError('来源角标无法避开且保留完整人脸，须换取景或素材')
    return min(valid,key=lambda row:(row[0]-x)**2+(row[1]-y)**2)


def scene_cover_crop(face, width, height, exclusions, maximum_width=None):
    """Largest real-pixel 16:9 scene avoiding measured overlays.

    Geometry is a proposal only. Identity, OCR, QR, black edges, sharpness
    and feed cropping still require independent checks on the cropped image.
    Never enlarge a small source. A sufficiently wide portrait may contain a
    valid native 16:9 window; actual face margins and overlays decide that.
    """
    if width<960 or height<540:
        raise ValueError('原始画面不足以提供清晰横向现场封面')
    fx,fy,fw,fh=map(float,face[:4])
    if not all(math.isfinite(v) for v in (fx,fy,fw,fh)) or min(fw,fh)<=0:
        raise ValueError('现场封面缺少可核对的完整人脸')
    maximum=int(min(width,height*16/9,fw*10))//2*2
    if maximum_width is not None:maximum=min(maximum,int(maximum_width)//2*2)
    if maximum<960:
        raise ValueError('原始像素中没有保留足够人物占比的清晰现场封面')
    sizes=sorted(set([960]+list(range(maximum,959,-32))),reverse=True)
    for cw in sizes:
        ch=int(cw*9/16)//2*2
        if cw>width or ch>height or ch<540:continue
        left=max(0,min(width-cw,fx+fw/2-cw/2))
        top=max(0,min(height-ch,fy+fh/2-ch/2))
        box=(int(left)//2*2,int(top)//2*2,cw,ch)
        try:return avoid_overlays(box,face,width,height,exclusions)
        except ValueError:continue
    raise ValueError('原始像素中没有避开来源文字且保留完整人物的清晰现场封面')


def crop_box(face, width, height, ratio=632/470, exclusions=(), output_size=(632, 470)):
    x,y,w,h=map(float,face[:4])
    candidates=[]
    # The preferred half-body framing may be wider than the clean corridor
    # between two measured corner marks. At a NEW shot choose the widest
    # feasible crop, preserving the same face margins and pixel minimum.
    for scale in (2.1,2.0,1.9,1.8,1.7,1.6,1.5,1.4,1.3):
        # A small face does not imply the source is low resolution. #879/#883
        # cropped a clean interview down to 208–292px and then rejected the
        # resulting upscaling. Retain more real surrounding pixels first.
        minimum_h=math.ceil(max(output_size[1]/2,output_size[0]/2/ratio)/2)*2
        ch=min(height,max(h*scale,minimum_h),width/ratio);cw=ch*ratio
        if cw < output_size[0]/2 or ch < output_size[1]/2:break
        left=max(0,min(width-cw,x+w/2-cw/2))
        top=max(0,min(height-ch,y-h*.48))
        box=tuple(int(v)//2*2 for v in (left,top,cw,ch))
        if box[2] < output_size[0]/2 or box[3] < output_size[1]/2:
            continue
        try:
            clean=avoid_overlays(box,face,width,height,exclusions)
            # A wide window translated far above/beside the face can lock a
            # shot against two overlays and fail on the next small head move.
            # Prefer a slightly tighter, centred window over a large forced
            # translation. Pixel minima and complete-face margins are unchanged.
            displacement=abs(clean[0]-box[0])/box[2]+abs(clean[1]-box[1])/box[3]
            cost=displacement+.2*(2.1-scale)
            candidates.append((cost,clean))
            if cost==0:return clean
        except ValueError:
            continue
    if candidates:return min(candidates,key=lambda row:row[0])[1]
    # Adjacent scale presets can straddle a clean corridor. Only after
    # those fail, search the remaining even-pixel sizes down to the real
    # face + margins. An impossible source region cannot improve by zoom.
    if exclusions and not geometry_obstruction(face,width,height,exclusions):
        lower=max(minimum_h,h+max(8,h*.22)+2,(w+16)/ratio)
        upper=min(height,max(h*2.1,minimum_h),width/ratio)
        for ch in range(int(upper)//2*2,math.ceil(lower)-1,-2):
            cw=int(ch*ratio)//2*2
            if cw<output_size[0]/2 or cw<w+16:continue
            left=max(0,min(width-cw,x+w/2-cw/2))
            top=max(0,min(height-ch,y-h*.48))
            try:
                return avoid_overlays((int(left)//2*2,int(top)//2*2,cw,ch),
                                      face,width,height,exclusions)
            except ValueError:
                continue
    raise ValueError('来源角标无法避开且保留完整人脸，须换取景或素材')


def shot_crop(framing,face,width,height,n,exclusions=()):
    output_size = framing.output_size
    ratio = output_size[0] / output_size[1]
    # Run 801 failed on a larger jittered proposal before StableFraming could
    # reuse its valid locked crop. Reframe only at a source camera cut; keep
    # scale fixed while that crop remains feasible. Embedded black margins can
    # hide a real source cut from whole-frame cut detection; a valid new window
    # must not be rejected just because the previous shot's scale is too small.
    if framing.box is not None and not framing.pending_cut:
        try:
            avoid_overlays(framing.box,face,width,height,exclusions)
        except ValueError as exc:
            replacement=crop_box(face,width,height,ratio,exclusions,output_size)
            framing.geometry_reframes.append(dict(frame=n,previous=list(framing.box),
                replacement=list(replacement),reason=str(exc)))
            framing.box=None
    proposed=(crop_box(face,width,height,ratio,exclusions,output_size)
              if framing.box is None or framing.pending_cut else framing.box)
    return framing.update(proposed,face,width,height,n,exclusions=exclusions)


def checked_shot_crop(framing,face,width,height,n,exclusions,first_frame,fps):
    """Feed the measured source frame back to the same preflight planner."""
    try:
        return shot_crop(framing,face,width,height,n,exclusions)
    except ValueError as exc:
        if str(exc)!='来源角标无法避开且保留完整人脸，须换取景或素材':
            raise
        stamp=(first_frame+n)/fps
        # Retry routing uses the original exception. Only the measured cause
        # in the incident report distinguishes frame edges from overlays.
        failure=ValueError(f'整段取景预检：源 {stamp:.2f}s，逐帧取景：{exc}')
        if face is not None and width>0 and height>0:
            detail=geometry_obstruction(face,width,height,exclusions)
            if detail:
                if 'source_mark' in detail:
                    detail['source_mark']=list(map(float,detail['source_mark']))
                left,top,right,bottom=detail['required_region']
                gaps={k:round(v,3) for k,v in (
                    ('left',-left),('top',-top),('right',right-width),
                    ('bottom',bottom-height)) if v>0}
                failure.frame_obstruction=dict(frame=first_frame+n,source_time=stamp,
                    resolution=[width,height],face=list(map(float,face[:4])),
                    **detail,edge_overflow_px=gaps,
                    kind='frame_edge' if gaps else 'overlay',
                    final_quality_approved=False)
        raise failure from exc


def geometry_obstruction(face, width, height, exclusions=()):
    """A necessary condition for every crop, independent of zoom or pan.

    Reject only when even the smallest rectangle retaining the same mandatory
    face margins is outside the source or intersects an excluded source mark.
    Passing is not approval: tracking and final picture gates still run.
    """
    x,y,w,h=map(float,face[:4])
    region=(x-8,y-max(8,h*.22),x+w+8,y+h+2)
    a,b,c,d=region
    if a<0 or b<0 or c>width or d>height:
        return dict(reason='原始画面不足以保留完整人脸及头顶余量',required_region=list(region))
    for mark in exclusions:
        mx,my,mr,mb=mark
        if a<mr*width and c>mx*width and b<mb*height and d>my*height:
            return dict(reason='来源角标覆盖必须保留的人脸或头顶区域',
                        required_region=list(region),source_mark=list(mark))
    return None


def preflight_geometry(cap, first_frame, count, fps, matching_face, exclusions, output):
    """Check the entire selected interval before per-frame recognition/encoding.

    Only a mathematically impossible crop is an early rejection. Missing face
    detections remain inconclusive and never approve or reject the whole clip.
    Always rewind the decoder to the original exact start frame.
    """
    import cv2
    samples=[];obstruction=None;decoded_samples=[]
    indices=sorted({first_frame+min(count-1,int(count*(i+.5)/12)) for i in range(12)})
    try:
        for index in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES,index);ok,frame=cap.read()
            if not ok:
                samples.append(dict(frame=index,status='unreadable'))
                continue
            decoded_samples.append(frame)
            face=matching_face(frame)
            if face is None:
                samples.append(dict(frame=index,status='identity_inconclusive'))
                continue
            height,width=frame.shape[:2]
            problem=geometry_obstruction(face,width,height,exclusions)
            row=dict(frame=index,source_time=index/fps,face=list(map(float,face[:4])),
                     status='impossible' if problem else 'not_excluded')
            if problem:
                row.update(problem);obstruction=row
                evidence=Path(output).with_suffix('.evidence');evidence.mkdir(exist_ok=True)
                cv2.imwrite(str(evidence/'preflight-failure.jpg'),frame)
            samples.append(row)
            if obstruction:break
    finally:
        cap.set(cv2.CAP_PROP_POS_FRAMES,first_frame)
    proof=dict(version=1,stage='selected-geometry-preflight',
        source_start=first_frame/fps,duration=count/fps,samples=samples,
        outcome='impossible' if obstruction else 'requires_full_verification',
        final_quality_approved=False)
    # A valid face crop can still straddle an encoded source bar. Measure only
    # uniform strips present in EVERY selected-interval sample, then route the
    # unchanged crop planner around them like other source exclusions. Never
    # waive the final black-edge gate or remove a large/dynamic dark region.
    proof['source_border_exclusions']=[]
    if not obstruction and len(decoded_samples)==len(indices) and len(indices)>=6:
        from source_geometry import black_border_crop
        height,width=decoded_samples[0].shape[:2]
        try:
            w,h,x,y=black_border_crop(decoded_samples)
            marks=[]
            if x:marks.append([0,0,x/width,1])
            if x+w<width:marks.append([(x+w)/width,0,1,1])
            if y:marks.append([0,0,1,y/height])
            if y+h<height:marks.append([0,(y+h)/height,1,1])
            proof['source_border_exclusions']=marks
            proof['source_border_geometry']=dict(samples=len(decoded_samples),
                input=[width,height],crop=[w,h,x,y],final_quality_approved=False)
            if all('face' in row for row in samples):
                # A question/logo at the far left can interrupt a real top bar.
                # Inspect the corridor containing EVERY matched face plus its
                # unchanged side margins. Exclude only the measured black ROI,
                # not an imagined full-width bar or a region containing people.
                left=max(0,math.floor(min(row['face'][0]-8 for row in samples)/2)*2)
                right=min(width,math.ceil(max(row['face'][0]+row['face'][2]+8
                                             for row in samples)/2)*2)
                if right>left:
                    cw,ch,cx,cy=black_border_crop([frame[:,left:right] for frame in decoded_samples])
                    corridor_marks=[]
                    if cy:corridor_marks.append([left/width,0,right/width,cy/height])
                    if cy+ch<height:corridor_marks.append([left/width,(cy+ch)/height,right/width,1])
                    marks.extend(mark for mark in corridor_marks if not any(
                        other[0]<=mark[0] and other[1]<=mark[1]
                        and other[2]>=mark[2] and other[3]>=mark[3] for other in marks))
                    proof['source_border_geometry']['subject_corridor']=dict(
                        bounds=[left,0,right,height],crop=[cw,ch,cx,cy],
                        source_frames=[row['frame'] for row in samples],
                        exclusions=corridor_marks,final_quality_approved=False)
        except ValueError as exc:
            proof['source_border_exclusions']=[]
            proof['source_border_geometry']=dict(samples=len(decoded_samples),
                applied=False,reason=str(exc),final_quality_approved=False)
    Path(output).with_suffix('.preflight.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
    if obstruction:
        proof.update(passed=False,error=obstruction['reason'],
                     failure_source_time=obstruction['source_time'])
        Path(output).with_suffix('.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
        raise ValueError(f"整段取景预检：源 {obstruction['source_time']:.2f}s，{obstruction['reason']}")
    return proof


def complete_face(face, width, height):
    x,y,w,h=map(float,face[:4])
    return (min(w,h)>=48 and x>=8 and y>=max(8,h*.18)
            and x+w<=width-8 and y+h<=height-2)


def reference_faces(frames,reference,model_paths,threshold=.363):
    """Find the configured guest before choosing a preview crop, not the host."""
    import cv2
    detector=cv2.FaceDetectorYN.create(str(model_paths[0]),'',(320,320),
        score_threshold=.8,nms_threshold=.3,top_k=5000)
    recognizer=cv2.FaceRecognizerSF.create(str(model_paths[1]),'')
    def detect(frame):
        if frame is None:raise ValueError('人物取景预检读取参考图失败')
        detector.setInputSize((frame.shape[1],frame.shape[0]))
        _,found=detector.detect(frame)
        return [] if found is None else found
    ref=cv2.imread(str(reference));found=detect(ref)
    if not len(found):raise ValueError('人物取景预检参考照没有人脸')
    face=max(found,key=lambda f:float(f[2]*f[3]))
    identity=recognizer.feature(recognizer.alignCrop(ref,face))
    matches=[]
    for frame in frames:
        candidates=[]
        for face in detect(frame):
            feature=recognizer.feature(recognizer.alignCrop(frame,face))
            score=float(recognizer.match(identity,feature,cv2.FaceRecognizerSF_FR_COSINE))
            if score>=threshold:candidates.append((score,face[:4]))
        if candidates:matches.append(max(candidates,key=lambda item:item[0])[1])
    return matches


def verified_size_dip(face, primary, threshold, detected_count, fps, streak, *, locked, cut):
    """A near-size frame can stay on screen, but never earns a 96px match.

    Require the primary reference on the current frame, a locked single shot
    and a brief excursion. Aggregate proof still needs 80% full-size frames.
    """
    return (locked and not cut and detected_count == 1
            and 88 <= min(face[2:4]) < 96 and primary >= max(.45, threshold)
            and streak + 1 <= round(fps))


def check_guest_crop(box, guest, detected, *, measured_edge=None):
    """Keep the matched guest whole and other faces completely outside the window."""
    x,y,w,h = box
    for other in detected:
        fx,fy,fw,fh = other[:4]
        if tuple(other[:4]) == tuple(guest[:4]):
            lower=fy+fh+2 <= y+h or (measured_edge is not None and y+h==measured_edge and fy+fh+2>measured_edge)
            if not (x <= fx-8 and y <= fy-max(8,fh*.22) and fx+fw+8 <= x+w and lower):
                raise ValueError('单人取景可能裁切林园')
        elif fx+fw+8 > x and fy+fh+8 > y and fx-8 < x+w and fy-8 < y+h:
            raise ValueError('单人取景仍包含其他人物')


def render_tracked(src,start,duration,output,reference,model_paths,threshold=.363,exclusions=(),
                   context_crop=None,participant_reference=None,reference_samples=(),overlay_probe=None,
                   output_size=(632,470),guest_only=False,caption_measurement=None,immutable_marks=(),
                   keep_source_edge=False):
    """Track the reference identity through camera cuts, with no static fallback."""
    import cv2
    cv2.setNumThreads(2)
    detector=cv2.FaceDetectorYN.create(str(model_paths[0]),'',(320,320),
        score_threshold=.8,nms_threshold=.3,top_k=5000)
    recognizer=cv2.FaceRecognizerSF.create(str(model_paths[1]),'')

    def faces(frame):
        h,w=frame.shape[:2]
        scale=min(1,960/max(w,h))
        small=cv2.resize(frame,(round(w*scale),round(h*scale))) if scale<1 else frame
        detector.setInputSize((small.shape[1],small.shape[0]))
        _,found=detector.detect(small)
        if found is None:return []
        rows=found.copy()
        rows[:,:14]/=scale
        return rows

    ref=cv2.imread(str(reference)); refs=faces(ref)
    if not len(refs):raise ValueError('动态取景参考照未检出人脸')
    rf=max(refs,key=lambda f:float(f[2]*f[3]))
    identity=recognizer.feature(recognizer.alignCrop(ref,rf))
    def load_features(path):
        extra=cv2.imread(str(path));found=faces(extra)
        return [recognizer.feature(recognizer.alignCrop(extra,face)) for face in found]
    identities,gallery_evidence=verified_identity_gallery(identity,reference_samples,load_features,
        lambda a,b:recognizer.match(a,b,cv2.FaceRecognizerSF_FR_COSINE),threshold)
    participant=None
    if participant_reference is not None:
        other=cv2.imread(str(participant_reference));found=faces(other)
        if not len(found):raise ValueError('访谈另一参与者参考帧没有人脸')
        of=max(found,key=lambda f:float(f[2]*f[3]))
        participant=recognizer.feature(recognizer.alignCrop(other,of))
        if float(recognizer.match(identity,participant,cv2.FaceRecognizerSF_FR_COSINE))>=threshold:
            raise ValueError('访谈另一参与者参考帧重复使用了嘉宾身份')
    cap=cv2.VideoCapture(str(src));fps=cap.get(cv2.CAP_PROP_FPS)
    if not fps or fps>120:raise ValueError('动态取景源帧率无效')
    first_frame,count=frame_interval(start,duration,fps,round(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
    cap.set(cv2.CAP_PROP_POS_FRAMES,first_frame)
    output=Path(output); log=output.with_suffix('.ffmpeg.log')
    geometry={}
    pane=None
    backdrop=None
    anchors=[];supported=[]
    if guest_only and context_crop is None and output_size==(680,752):
        import guest_panel
        def primary_score(frame,face):
            feature=recognizer.feature(recognizer.alignCrop(frame,face))
            return float(recognizer.match(identity,feature,cv2.FaceRecognizerSF_FR_COSINE))
        try:
            pane=guest_panel.propose(cap,first_frame,count,faces,primary_score,threshold)
            if pane is None and cap.get(cv2.CAP_PROP_FRAME_HEIGHT)>cap.get(cv2.CAP_PROP_FRAME_WIDTH):
                pane=guest_panel.dual_portrait(cap,first_frame,count,faces,primary_score,threshold)
            if pane:
                active=guest_panel.fit(pane,output_size)
                def pane_feature(region,face):
                    return recognizer.feature(recognizer.alignCrop(region,face))
                def similarity(a,b):
                    return float(recognizer.match(a,b,cv2.FaceRecognizerSF_FR_COSINE))
                anchors=guest_panel.direct_samples(cap,first_frame,count,pane,faces,primary_score,pane_feature,threshold)
                def support(region,face,direct):
                    return guest_panel.corroboration(direct,threshold,pane_feature(region,face),anchors,similarity,fps)
                # A small framed portrait on the wall may look like another
                # participant. Require fixed pixels and a separate moving face.
                x,y,w,h=pane
                ok,still=cap.read()
                cap.set(cv2.CAP_PROP_POS_FRAMES,first_frame)
                if ok and 2<=len(faces(still[y:y+h,x:x+w]))<=4:
                    backdrop=guest_panel.background_portrait(cap,first_frame,count,pane,faces,primary_score,threshold,support)
        except BaseException:
            cap.release()
            raise
    if context_crop is None:
        def matching_face(frame):
            matches=[]
            for face in faces(frame):
                if min(face[2:4])<96:continue
                try:
                    feature=recognizer.feature(recognizer.alignCrop(frame,face))
                    score=max(float(recognizer.match(identity,feature,cv2.FaceRecognizerSF_FR_COSINE))
                              for identity in identities)
                except cv2.error:
                    continue
                if score>=threshold:matches.append((score,face))
            return max(matches,key=lambda row:row[0])[1] if matches else None
        try:
            geometry=preflight_geometry(cap,first_frame,count,fps,matching_face,exclusions,output) or {}
            exclusions=tuple(exclusions)+tuple(geometry.get('source_border_exclusions') or [])
        except BaseException:
            cap.release()
            raise
    output_width, output_height = output_size
    if context_crop is not None and output_size != (632, 470):
        cap.release()
        raise ValueError('保留访谈双方和插图的原验证画框')
    matched=0;missing=0;longest_missing=0;previous=None;first=None;last=None
    other_faces=0;no_face=0;blank_streak=0
    small_target_frames=0;largest_target_short_edge=0.
    decoded=0;encoded=0;frame=None;n=0;recent=deque(maxlen=7)
    last_target_time=None
    target_times=[];roles=[];context_frames=0;picture_frames=0;unmatched_detections=0
    from stable_framing import StableFraming
    framing = StableFraming(fps, output_size, keep_face=guest_only)
    if keep_source_edge and (not guest_only or output_size!=(680,752) or pane or context_crop is not None):
        cap.release()
        raise ValueError('仅支持已核验的单人动态窗口保留原画底边')
    caption_fit=None
    bottom_box=None
    if keep_source_edge:
        from source_edge_hold import proposal
        planned=proposal(geometry['samples'],int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                         int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        if not planned:
            cap.release()
            raise ValueError('取景复核缺少贯穿全段的稳定嘉宾画面')
        bottom_box,caption_fit=planned
    caption_checks=[]
    edge_holds=[]
    edge_pending=False
    previous_guest=False
    source_exclusions=list(exclusions)
    from replay_evidence import guest_window
    tight=None
    steady=0

    detect_pane=pane
    interval=(guest_panel.PoseInterval(fps,count,similarity)
              if pane and not backdrop and threshold==.363 else None)

    frame_identity=None
    def evidence(error=None):
        proof=dict(engine='yunet_sface_per_frame_cpu',source_start=start,duration=duration,
            **({'retained_source_bottom':edge_holds} if edge_holds else {}),
            source_first_frame=first_frame,encoded_duration=encoded/fps,
            frames=count,decoded_frames=decoded,encoded_frames=encoded,
            matched_frames=matched,other_face_frames=other_faces,no_face_frames=no_face,
            identity_matched_below_min_size_frames=small_target_frames,
            largest_identity_matched_short_edge=largest_target_short_edge,
            minimum_target_short_edge=96,
            longest_unmatched_seconds=longest_missing/fps,
            first_crop=first,last_crop=last,threshold=threshold,
            passed=error is None and (context_frames/count>=.7 and len(target_times)>=6
                if context_crop is not None else matched/count>=.8),matched_ratio=matched/count)
        proof['framing'] = framing.proof()
        if caption_checks:proof['framing']['caption_edge_checks']=caption_checks
        if caption_fit:
            proof['framing']['caption_fit']=dict(active_size=list(caption_fit),output_size=list(output_size),
                                                 verified_frames=encoded,source_frames=count)
        if pane:
            proof['framing']['fixed_panel']=dict(crop=list(pane),active_size=list(active),detection_area=list(detect_pane),
                output_size=list(output_size),verified_frames=encoded,source_frames=count)
        if interval and interval.proof:
            proof['framing']['pose_interval']=dict(frames=interval.proof,counted_as_direct=False)
        if supported:
            proof['framing']['corroborated_guest']=dict(
                samples=[[k,round(score,5)] for k,score,_ in anchors],frames=supported,
                counted_as_direct=False)
        if backdrop:
            proof['framing']['static_portrait']=dict(boxes=[list(t[0]) for t in backdrop],reverified_frames=encoded)
        proof['source_border_geometry']=geometry.get('source_border_geometry')
        proof['reference_gallery']=dict(primary_sha256=hashlib.sha256(Path(reference).read_bytes()).hexdigest(),
            feature_count=len(identities),samples=gallery_evidence,
            admission='Every sample face independently matches the original reference; no online expansion')
        if context_crop is not None:
            strong=[]
            for t in target_times:
                index=round(t*fps-.5)
                if strong and strong[-1][1]==index:strong[-1][1]=index+1
                else:strong.append([index,index+1])
            proof.update(mode='verified_interview_context_v1',verified_face_ratio=context_frames/count,
                source_frames_preserved=decoded==encoded==count,source_crop=list(context_crop),
                target_reference_spans=strong,
                context_picture_frames=picture_frames,unmatched_detection_frames=unmatched_detections,
                roles=roles,target_sample_times=[target_times[min(len(target_times)-1,
                    int(len(target_times)*(i+.5)/6))] for i in range(6)] if len(target_times)>=6 else [])
        if error is not None:
            directory=output.with_suffix('.evidence');directory.mkdir(exist_ok=True)
            samples=[]
            for index,jpeg in recent:
                name=f'source-{first_frame+index}.jpg'
                (directory/name).write_bytes(jpeg)
                samples.append(dict(file=name,source_time=(first_frame+index)/fps))
            if frame is not None:
                cv2.imwrite(str(directory/'failure.jpg'),frame)
            if frame_identity is not None and frame_identity['frame']==first_frame+n:
                proof['failure_identity']=frame_identity
                proof['failure_exclusions']=[list(map(float,r)) for r in source_exclusions]
            proof.update(error=str(error),failure_source_time=(first_frame+n)/fps,
                failure_relative_time=n/fps,last_target_source_time=last_target_time,
                consecutive_no_face_seconds=blank_streak/fps,
                evidence_directory=directory.name,samples=samples)
        output.with_suffix('.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
        return proof
    with log.open('wb') as errors:
        proc=subprocess.Popen(['ffmpeg','-y','-loglevel','error','-f','rawvideo',
            '-pix_fmt','bgr24','-s',f'{output_width}x{output_height}','-r',str(fps),'-i','-',
            '-an','-c:v','libx264','-preset','veryfast','-crf','18',
            '-pix_fmt','yuv420p',str(output)],stdin=subprocess.PIPE,stderr=errors)
        try:
            for n in range(count):
                ok,frame=cap.read()
                if not ok:raise ValueError(f'动态取景解码提前结束：实际{n}/{count}帧，起始帧{first_frame}，fps={fps}')
                decoded+=1
                framing.observe(frame, n)
                if overlay_probe and (n==0 or framing.pending_cut or n%max(1,round(fps*30))==0):
                    # Full-width source text can disappear briefly at a camera
                    # cut. Keep its measured band so it cannot re-enter later.
                    source_exclusions=list(exclusions)+[r for r in source_exclusions
                        if r[0]==0 and r[2]==1 and r not in exclusions]
                    for rect in overlay_probe(frame,first_frame+n):
                        if rect not in source_exclusions:source_exclusions.append(rect)
                if n%max(1,round(fps/2))==0:
                    saved,jpeg=cv2.imencode('.jpg',frame)
                    if saved:recent.append((n,jpeg.tobytes()))
                height,width=frame.shape[:2]; candidates=[];other_candidates=[];role=None
                if pane:
                    # Re-detect at native resolution, including the opening and every
                    # frame before the first confident full-scene match. Never extrapolate.
                    x,y,w,h=detect_pane
                    region=frame[y:y+h,x:x+w]
                    people=faces(region)
                    if backdrop:
                        people=guest_panel.live_guest(region,people,backdrop,primary_score,threshold,support)
                    vector=pane_feature(region,people[0]).copy() if len(people)==1 else None
                    direct=similarity(identity,vector) if vector is not None else -1.
                    extra=None
                    if (len(people)==1 and .363<=direct<.45 and min(people[0][2:4])>=96
                            and not framing.pending_cut and missing+1<=round(fps)):
                        extra=support(region,people[0],direct)
                    needs_pair=not extra and not max(.45,threshold)<=direct<=1.00001
                    paired=False
                    if interval:
                        paired=interval.observe(n,people[0] if len(people)==1 else None,
                            direct,vector,framing.pending_cut,needs_pair and missing+1<=round(fps))
                    if extra:
                        supported.append(dict(frame=n,**extra))
                    elif paired:
                        extra=True
                    elif needs_pair:
                        raise ValueError(f'固定分屏第{n}帧无法独立确认林园')
                    person=people[0].copy()
                    person[0]+=x
                    person[1]+=y
                    if n==0:
                        pane=guest_panel.clean_pane(pane,person,width,height,source_exclusions,output_size)
                        active=guest_panel.fit(pane,output_size)
                    x,y,w,h=pane
                    region=frame[y:y+h,x:x+w]
                    local=person.copy()
                    local[0]-=x
                    local[1]-=y
                    if not complete_face(local,w,h) or local[1]+local[3] >= (output_height-124)*h/active[1]:
                        raise ValueError(f'固定分屏第{n}帧人脸或字幕余量不足')
                    if avoid_overlays(pane,person,width,height,source_exclusions)!=pane:
                        raise ValueError('分屏与来源标记重叠')
                    # The measured pane edges are also hard framing constraints.
                    bounds=[(0,0,x/width,1),((x+w)/width,0,1,1)]
                    if framing.update(pane,person,width,height,n,exclusions=source_exclusions+bounds)!=pane:
                        raise ValueError('分屏窗口不能保持稳定')
                    if min(person[2:4])>=96 and not extra:
                        matched+=1
                        missing=0
                    else:
                        if not extra:small_target_frames+=1
                        missing+=1
                        longest_missing=max(longest_missing,missing)
                    largest_target_short_edge=max(largest_target_short_edge,float(min(person[2:4])))
                    last_target_time=(first_frame+n)/fps
                    proc.stdin.write(guest_panel.extend(region,active,output_size).tobytes())
                    encoded+=1
                    first=last=list(pane)
                    continue
                if n==0:
                    tight=guest_window(geometry.get('samples',[]),source_exclusions,width,height,output_size)
                if framing.pending_cut:
                    tight=None
                detected=faces(frame);small_target=False;dip=None;identity_matches=0
                for face in detected:
                    try:
                        feature=recognizer.feature(recognizer.alignCrop(frame,face))
                        score=max(float(recognizer.match(identity,feature,cv2.FaceRecognizerSF_FR_COSINE))
                                  for identity in identities)
                    except cv2.error:
                        continue
                    if score>=threshold:
                        identity_matches+=1
                        edge=float(min(face[2:4]))
                        largest_target_short_edge=max(largest_target_short_edge,edge)
                        small_target=small_target or edge<96
                        if edge<96 and guest_only and context_crop is None and output_size==(680,752):
                            primary=float(recognizer.match(identities[0],feature,cv2.FaceRecognizerSF_FR_COSINE))
                            if verified_size_dip(face,primary,threshold,sum(min(f[2:4])>=80 for f in detected),
                                                 fps,missing,
                                                 locked=framing.box is not None,cut=framing.pending_cut):
                                dip=(score,face,primary)
                    if score>=threshold and min(face[2:4])>=96:
                        primary=float(recognizer.match(identities[0],feature,cv2.FaceRecognizerSF_FR_COSINE))
                        candidates.append((score,face,primary))
                    elif participant is not None:
                        other_score=float(recognizer.match(participant,feature,cv2.FaceRecognizerSF_FR_COSINE))
                        if other_score>=threshold:other_candidates.append((other_score,face))
                frame_identity=dict(frame=first_frame+n,detected=len(detected),
                    matched=identity_matches,eligible=len(candidates),guest_only=guest_only,
                    output_size=list(output_size))
                small_target_frames+=int(small_target and not candidates)
                if edge_pending and (framing.pending_cut or len(candidates)!=1 or dip is not None):
                    raise ValueError('动态取景低头后未回到同一人物完整画面')
                held_bottom=False
                if guest_only and len(candidates)!=1 and dip is None:
                    exc=ValueError('该镜头未核实林园，不能切换到其他人')
                    if n>0 and len(detected)==1 and not small_target and matched>=n*.8:
                        exc.guest_end_limit=(first_frame+n)/fps
                    raise exc
                if candidates or dip is not None:
                    if candidates:
                        score,face,primary=max(candidates,key=lambda row:row[0])
                        matched+=1;missing=0
                    else:
                        score,face,primary=dip
                        missing+=1
                        longest_missing=max(longest_missing,missing)
                    blank_streak=0
                    last_target_time=(first_frame+n)/fps
                    # A guest may lean into the camera during the opening.
                    # Wait for a full second of fit before a single scale change.
                    if tight is not None:
                        try:
                            fits=avoid_overlays(tight,face,width,height,source_exclusions)==tight
                        except ValueError:
                            fits=False
                        steady=steady+1 if fits else 0
                    if bottom_box is not None:
                        tight=None
                    if tight is not None and steady>=round(fps) and framing.box is not None:
                        framing.geometry_reframes.append(dict(frame=n,previous=list(framing.box),
                            replacement=list(tight),reason='stable guest between source columns'))
                        framing.box=None
                        box=framing.update(tight,face,width,height,n,exclusions=source_exclusions)
                        tight=None
                    else:
                        try:
                            frame_exclusions=source_exclusions
                            if (caption_measurement and guest_only and len(detected)==1 and dip is None
                                    and framing.box is not None and not framing.pending_cut):
                                from source_caption_reframe import caption_grid
                                result=caption_grid(frame,face,caption_measurement,source_exclusions,immutable_marks,framing.box)
                                if result:
                                    frame_exclusions,check=result
                                    caption_checks.append(dict(frame=first_frame+n,**check))
                            if bottom_box is not None and n==0:
                                box=framing.update(bottom_box,face,width,height,n,exclusions=frame_exclusions)
                            else:
                                box=checked_shot_crop(framing,face,width,height,n,frame_exclusions,first_frame,fps)
                            if frame_exclusions is not source_exclusions:
                                left,right=check['columns']
                                if not left<=box[0]<box[0]+box[2]<=right:
                                    raise ValueError('复核后的画面超出已核验字幕边界')
                        except ValueError as problem:
                            if (keep_source_edge and getattr(problem,'frame_obstruction',{}).get('edge_overflow_px',{}).keys()=={'bottom'}
                                    and output_size==(680,752) and guest_only and context_crop is None
                                    and not caption_measurement and previous_guest and not framing.pending_cut
                                    and len(candidates)==1 and dip is None and primary>=threshold):
                                from source_edge_hold import bottom_window
                                box=bottom_window(face,previous,(width,height),source_exclusions,
                                    fps=fps,frames=count,n=n,used=len(edge_holds))
                                if box is None:raise
                                framing.box=box
                                held_bottom=True
                                edge_holds.append(dict(frame=first_frame+n,box=list(box),
                                    face=list(map(float,face[:14])),primary_score=float(primary)))
                            elif (keep_source_edge or n!=0 or not guest_only or output_size!=(680,752) or not source_exclusions
                                    or '来源角标无法避开' not in str(problem)):raise
                            else:
                                caption_fit=(680,640)
                                framing=StableFraming(fps,caption_fit,keep_face=True)
                                framing.observe(frame,n)
                                tight=None
                                box=checked_shot_crop(framing,face,width,height,n,source_exclusions,first_frame,fps)
                                print('[取景] 保持完整原比例，在字幕带上方保留真人画面',box,flush=True)
                    previous=box
                    role='guest';context_frames+=1
                    if dip is None and primary>=threshold+.03:target_times.append((n+.5)/fps)
                else:
                    steady=0
                    missing+=1;longest_missing=max(longest_missing,missing)
                    unknown=bool(len(detected)) and context_crop is not None and not other_candidates
                    if unknown:
                        # B-roll can contain strangers or face-like numerals.
                        # Keep the original composition, never make an unknown
                        # detection into a guest/host close-up or count it as one.
                        unmatched_detections+=1;detected=[]
                    if len(detected):
                        # Preserve a brief original interviewer reaction shot. It
                        # is explicitly NOT counted as a matched target frame;
                        # aggregate 80% and final independent 5/6 gates still apply.
                        face=(max(other_candidates,key=lambda x:x[0])[1] if context_crop is not None
                              else max(detected,key=lambda f:float(f[2]*f[3])))
                        box=checked_shot_crop(framing,face,width,height,n,source_exclusions,first_frame,fps);previous=box
                        other_faces+=1;blank_streak=0
                        role='participant';context_frames+=1
                    else:
                        no_face+=int(not unknown);blank_streak+=1
                        if context_crop is not None:
                            box=context_crop;role='source_illustration';picture_frames+=1
                        elif blank_streak/fps>2:
                            error=ValueError(f'动态取景连续{blank_streak/fps:.2f}秒缺少人脸')
                            error.source_gap=((first_frame+n+1-blank_streak)/fps,(first_frame+n+1)/fps)
                            raise error
                        elif previous is None:
                            # A cut/fade at the opening has no previous face box.
                            # Preserve the current source frame, never freeze a
                            # future portrait or shift audio; 80% identity gate
                            # and the two-second bound still apply.
                            box=(0,0,width,height);role='source_illustration'
                        else:box=previous
                previous_guest=role=='guest' and len(candidates)==1 and dip is None
                edge_pending=held_bottom
                x,y,w,h=box
                if bottom_box is not None and box!=bottom_box:
                    raise ValueError('取景复核原画窗口发生变化，不能保证完整保留下沿')
                real_width,real_height=caption_fit or output_size
                if role in {'guest','participant'} and (w < real_width/2 or h < real_height/2):
                    raise ValueError(f'真人取景源区域仅{w}x{h}像素，超过2倍放大上限，疑似远景小头像')
                if guest_only:
                    check_guest_crop(box, face, detected, measured_edge=height if held_bottom else None)
                elif output_size != (632, 470) and len(detected) > 1:
                    for fx, fy, fw, fh in (face[:4] for face in detected if min(face[2:4]) >= 96):
                        if not (x <= fx - 8 and y <= fy - max(8, fh*.22)
                                and fx + fw + 8 <= x + w and fy + fh + 2 <= y + h):
                            raise ValueError('竖版窄窗口无法保留同屏人物，须沿用原画幅')
                region=frame[y:y+h,x:x+w]
                if region.shape[:2]!=(h,w):raise ValueError('动态取景越出源画面')
                if role=='source_illustration':
                    # Preserve the original contemporaneous illustration, with
                    # its aspect ratio. Never freeze a guest portrait over it.
                    if float(region.mean())<5 and float(region.std())<2:
                        raise ValueError('资料画面为空黑帧')
                    scale=min(output_width/w,output_height/h);rw,rh=round(w*scale),round(h*scale)
                    fitted=cv2.resize(region,(rw,rh),interpolation=cv2.INTER_LANCZOS4)
                    result=cv2.copyMakeBorder(fitted,(output_height-rh)//2,output_height-rh-(output_height-rh)//2,
                        (output_width-rw)//2,output_width-rw-(output_width-rw)//2,cv2.BORDER_CONSTANT,value=(250,250,250))
                else:
                    if caption_fit:
                        bottom=height if held_bottom else face[1]+face[3]
                        if (bottom-y)*caption_fit[1]/h >= output_height-124:
                            raise ValueError('真人区下颌与字幕余量不足')
                        result=guest_panel.extend(region,caption_fit,output_size)
                        if keep_source_edge:
                            # Side and caption margins stay outside the live raster.
                            cw,ch=caption_fit
                            left=(output_width-cw)//2
                            result[:ch,left:left+cw]=cv2.resize(region,caption_fit,interpolation=cv2.INTER_LANCZOS4)
                    else:
                        result=cv2.resize(region,output_size,interpolation=cv2.INTER_LANCZOS4)
                if context_crop is not None:
                    if roles and roles[-1]['role']==role:roles[-1]['end_frame']=n+1
                    else:roles.append(dict(role=role,start_frame=n,end_frame=n+1))
                proc.stdin.write(result.tobytes())
                encoded+=1
                if context_crop is None and matched+(count-decoded)<math.ceil(count*.8):
                    error=ValueError(f'动态取景剩余帧即使全部匹配也达不到80%：已匹配{matched}/{decoded}，总帧数{count}；'
                                     f'身份匹配但人脸短边不足96px的帧数{small_target_frames}')
                    # A switch to the host can invalidate an otherwise usable
                    # complete answer. Record only the observed trailing gap.
                    if last_target_time is not None:
                        prefix=round(last_target_time*fps)-first_frame+1
                        if (prefix/fps>=20 and matched>=math.ceil(prefix*.8)
                                and (decoded-prefix)/fps>2):
                            error.source_gap=((first_frame+prefix)/fps,(first_frame+decoded)/fps)
                    raise error
                if first is None:first=list(box)
                last=list(box)
                if n%max(1,round(fps*30))==0:
                    print(f'[动态取景] {n/fps:.0f}/{duration:.0f}s，身份匹配{matched}/{n+1}帧',flush=True)
            if interval:interval.finish()
            proc.stdin.close()
            if proc.wait(timeout=120):raise ValueError('动态取景编码失败：'+log.read_text()[-1000:])
        except BaseException as exc:
            proc.kill();proc.wait();output.unlink(missing_ok=True)
            try:
                evidence(exc)
            except Exception as diagnostic_error:
                print(f'[取景证据] 保存失败：{diagnostic_error}',flush=True)
            raise
        finally:
            cap.release()
    proof=evidence()
    if context_crop is not None and (context_frames/count<.7 or len(target_times)<6):
        output.unlink(missing_ok=True)
        raise ValueError(f'访谈已核验人物动态不足70%：{context_frames}/{count}帧')
    if context_crop is None and matched/count<.8:
        output.unlink(missing_ok=True)
        raise ValueError(f'动态取景目标人物匹配不足80%：{matched}/{count}帧（{matched/count:.1%}），'
                         f'其他人脸{other_faces}帧，无人脸{no_face}帧；已保存取景证据')
    return proof
