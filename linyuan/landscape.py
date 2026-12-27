"""Landscape presentation of a verified moving window; never stretch a portrait card."""
import os
import re
import subprocess
from pathlib import Path

from presentation import VIDEO_BRAND_SCALE

CANVAS = (1280, 720)
BRAND_WIDTH = round(180 * VIDEO_BRAND_SCALE)


def brand_geometry(gutter, brand):
    """Keep visible ink in the gutter, discounting only verified PNG padding."""
    if gutter is None or gutter >= BRAND_WIDTH + 20:
        return BRAND_WIDTH, 16
    if gutter < 104:
        return 180, 16  # existing full-bleed fallback
    from PIL import Image
    with Image.open(brand) as logo:
        bounds = logo.convert("RGBA").getchannel("A").getbbox()
        pad = min(bounds[0], logo.width - bounds[2]) / logo.width if bounds else 0
    # Leave four pixels on each side plus space for the scaling filter.
    cap = int((gutter - 10) / max(.5, 1 - 2 * pad))
    width = min(BRAND_WIDTH, round(max(104, gutter - 16) * VIDEO_BRAND_SCALE), cap)
    return width, (gutter - width) // 2


def brand_filter(width, margin):
    return ('format=rgba,colorchannelmixer=aa=0.68,'
            f'scale={width}:-1[brand];'
            f'[base][brand]overlay=W-w-({margin}):22:shortest=1[outv]')


# Keep the 632:470 clean window's aspect ratio to within one encoded pixel.
# Final source-text inspection scans the whole live window. V2 placed our
# generated captions inside that window; all six cc5113b landscape attempts
# were then mistaken for dirty source footage. Keep every source-pixel check
# unchanged and place our captions in a separate footer.
LIVE_REGION = dict(x=270, y=0, width=740, height=550)


def source_window(meta):
    # Timeline review found moving yellow captions reaching the speaker's chin.
    # A tighter crop cannot remove these without cutting the face.
    if meta.get('fingerprints',{}).get('sha256')=='a0a1a9c3674e4620ad36595fde0b17abca69ddb44e17376a1734d25d76d302ec':
        raise ValueError('原片动态黄色大字遮挡人物，不能以裁切冒充干净横版')
    spec=meta.get('layout_proof',{})
    if spec.get('template') in {'live-card-in-picture-v1','landscape-live-in-picture-v1'}:
        raise ValueError('嵌入字幕的成片不能充当无字原画')
    if spec.get('canvas')==dict(width=1280,height=720):
        # Read older quiet outputs only when both recorded regions match the
        # previous renderer exactly; never guess a crop for unknown layouts.
        if spec.get('template')=='landscape-live-v4-quiet-footer':
            if (spec.get('live_region')!=dict(x=237,y=0,width=806,height=600)
                    or spec.get('subtitle_region')!=dict(x=180,y=600,width=920,height=120)):
                raise ValueError('旧横版输入的真人窗口或字幕区域已变化')
            return dict(spec['live_region'])
        styles={layout('classic')['template']:'classic',layout('quiet')['template']:'quiet'}
        style=styles.get(spec.get('template'))
        if (not style or spec.get('live_region')!=layout(style)['live_region']
                or spec.get('subtitle_region')!=layout(style)['subtitle_region']):
            raise ValueError('横版输入的真人窗口或字幕区域不是已知的独立区域')
        return dict(spec['live_region'])
    return dict(x=44,y=360,width=632,height=470)


def selected(meta, requested='auto'):
    if requested not in {'auto', 'portrait', 'landscape'}:
        raise ValueError('未知横竖屏选择')
    if meta.get('render_mode') != 'live_video_card':
        return False  # Native footage is framed before subtitles; audio cards stay portrait.
    if requested == 'auto' and len(meta.get('subtitle_files', [])) != 1:
        return False
    if requested != 'auto':
        return requested == 'landscape'
    # Format follows verified picture geometry, not a source-hash lottery.
    # This generated portrait template holds a horizontal 632x470 window.
    # Native portrait/stage footage and unknown layouts keep their own frame.
    spec = meta.get('layout_proof') or {}
    return (meta.get('audio_card_template') == 'live_editorial_v4_readable'
            and spec.get('canvas') == dict(width=720, height=1280)
            and spec.get('live_region', dict(x=44,y=360,width=632,height=470))
                == dict(x=44,y=360,width=632,height=470))


def style_name(value=None):
    value=value or os.environ.get('LINYUAN_LANDSCAPE_STYLE','quiet')
    if value not in ('classic','quiet'):raise ValueError('未知横版画面样式')
    return value


def layout(style=None):
    from presentation import layout_for
    style=style_name(style)
    result = layout_for(*CANVAS)
    result.update(live_region=dict(LIVE_REGION), subtitle_region=dict(x=200,y=570,width=880,height=138),
                  subtitle_font_px=44, line_capacity=18, subtitle_style='white-outline',
                  template='landscape-live-v3-footer', preserve_display_text=True)
    if style=='quiet':
        # Full-video trials retain 44 visible caption pixels and two lines
        # outside the 584px picture. Keep every source pixel in the scan.
        result.update(live_region=dict(x=248,y=0,width=784,height=584),
                      subtitle_region=dict(x=180,y=584,width=920,height=136),
                      subtitle_font_px=44,line_capacity=20,
                      template='landscape-live-v5-quiet-readable-footer')
    return result


def in_picture_layout(window, style):
    spec = layout(style)
    width, height = CANVAS
    picture_width = 4 * round(window['width'] * height / window['height'] / 4)
    if picture_width > width:
        raise ValueError('原画保留完整构图时无法填满横版的高度')
    picture_x = (width - picture_width) // 2
    region = dict(x=picture_x, y=0, width=picture_width, height=height)
    caption = spec['subtitle_region']
    # Keep the original caption anchor. Only its background changes from a
    # separate footer to the lower part of the same moving picture.
    caption_width = min(caption['width'], picture_width - 32)
    spec.update(live_region=region,
                subtitle_region={**caption,'x':(width-caption_width)//2,'width':caption_width},
                subtitle_position='in_picture',template='landscape-live-in-picture-v1')
    return spec


def background(path, style=None):
    from PIL import Image, ImageDraw
    if style_name(style)=='quiet':
        Image.new('RGB',CANVAS,(23,25,28)).save(path)
        return
    image = Image.new('RGB', CANVAS, (117, 34, 47))
    draw = ImageDraw.Draw(image)
    # Original understated snowball motif; no borrowed artwork or account mark.
    for x,y,r in [(65,150,22),(96,500,28),(1215,500,22)]:
        draw.ellipse((x-r,y-r,x+r,y+r),outline=(171,111,78),width=3)
    image.save(path)


def edge_gradient_background(path, source, source_region, output_region):
    """Make a restrained gutter fill from averaged colours, never source imagery."""
    import cv2
    import numpy as np
    from PIL import Image

    x, y, w, h = (source_region[k] for k in ('x', 'y', 'width', 'height'))
    edge = max(8, w // 25)
    capture = cv2.VideoCapture(str(source))
    samples = []
    try:
        count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        for i in range(8):
            capture.set(cv2.CAP_PROP_POS_FRAMES, int(count * (i + .5) / 8))
            ok, frame = capture.read()
            if not ok:
                raise ValueError('横版取色抽帧不足')
            crop = frame[y:y+h, x:x+w, ::-1]
            if crop.shape != (h, w, 3):
                raise ValueError('横版取色原画区域不完整')
            samples.append([np.median(band.reshape(-1, 3), axis=0)
                for strip in (crop[:, :edge], crop[:, -edge:]) for band in np.array_split(strip, 4)])
    finally:
        capture.release()
    palettes = np.median(samples, axis=0).reshape(2, 4, 3)
    width, height = CANVAS
    base_colour = np.array([23, 25, 28])
    canvas = np.broadcast_to(base_colour, (height, width, 3)).copy().astype(float)
    centres = (np.arange(4) + .5) * height / 4
    left, right = output_region['x'], output_region['x'] + output_region['width']
    for palette, (begin, end), reverse in zip(palettes, ((0, left), (right, width)), (False, True)):
        if begin == end:
            continue
        luma = palette @ np.array([.2126, .7152, .0722])
        muted = .4 * palette + .6 * luma[:, None]
        edge_colour = np.clip(.38 * base_colour + .26 * muted, 17, 68)
        columns = np.linspace(0, 1, end - begin)
        if reverse:
            columns = columns[::-1]
        ramp = (columns * columns * (3 - 2 * columns))[None, :, None]
        vertical = np.stack([np.interp(np.arange(height), centres, edge_colour[:, channel])
                             for channel in range(3)], axis=-1)[:, None, :]
        canvas[:, begin:end] = base_colour + (vertical - base_colour) * ramp
    Image.fromarray(np.rint(canvas).astype('uint8')).save(path)


def read_captions(directory, names):
    if len(names) != 1:
        raise ValueError('横版重排只接受一段连续源视频，不能猜测多段字幕偏移')
    rows=[]
    def seconds(value):
        h,m,s=value.split(':');return int(h)*3600+int(m)*60+float(s)
    for line in (Path(directory)/names[0]).read_text(encoding='utf-8-sig').splitlines():
        if not line.startswith('Dialogue:'):continue
        fields=line.split(',',9)
        text=re.sub(r'\{[^}]*\}', '', fields[9]).replace('\\N','').replace('\\n','')
        rows.append(dict(start_sec=seconds(fields[1]),end_sec=seconds(fields[2]),zh=text,
                         semantic_group=True))
    if not rows:raise ValueError('横版重排没有真实字幕')
    return rows


def delivery_motion(target, spec, identity):
    """Apply the same subtitle-free measurement as validate_part before replacement."""
    import live_motion
    import produce_cn as producer
    rect = live_motion.window_for_meta({'layout_proof':spec})
    if rect == identity.get('motion',{}).get('window'):
        return identity
    try:
        proof = live_motion.verify_window(target,rect)
    except ValueError as exc:
        raise producer.VisualQualityError('横版字幕外真人动作无法复检') from exc
    if proof.get('passed') is not True:
        raise producer.VisualQualityError('横版字幕外真人动作不足，不能替换原版')
    return dict(identity, full_window_motion=identity.get('motion'), motion=proof)


def optional_reframe(meta, directory, work, speaker='林园', api_key=None,
                     requested='auto', *, source_plate=None):
    """An optional format must not discard a byte-identical verified portrait.

    Explicit landscape requests still fail closed. A rejected landscape is
    never returned or admitted; only the already verified original and its
    unchanged review/subtitle assets can survive an automatic-format failure.
    """
    import copy
    import produce_cn as producer
    directory = Path(directory)
    original = copy.deepcopy(meta)
    required = ('live_region_verified', 'no_qr_verified', 'no_black_bars_verified',
                'review_assets_verified', 'subtitle_word_boundaries_verified',
                'subtitle_semantic_groups_verified', 'title_quality_verified')
    if (meta.get('render_mode') != 'live_video_card'
            or meta.get('layout_proof', {}).get('canvas') != {'width':720, 'height':1280}
            or any(meta.get(key) is not True for key in required)
            or meta.get('corner_review', {}).get('passed') is not True):
        raise producer.VisualQualityError('可选横版转换缺少已验收竖版证明')
    names = [meta.get(key) for key in ('final', 'cover', 'preview_30s', 'contact_sheet_6')]
    names += list(meta.get('subtitle_files', [])) + list(meta.get('subtitle_edit_proofs', []))
    if (not meta.get('subtitle_files') or not meta.get('subtitle_edit_proofs')
            or any(not name or Path(name).name != name for name in names)):
        raise producer.VisualQualityError('可选横版转换缺少原始交付资产')
    hashes = {name: producer._file_sha256(directory/name) for name in names}
    if (hashes[meta['final']] != meta.get('fingerprints', {}).get('sha256')
            or hashes[meta['final']] != meta['corner_review'].get('media_sha256')):
        raise producer.VisualQualityError('可选横版转换前竖版指纹与验收证明不一致')
    try:
        plate_args = {'source_plate':source_plate} if source_plate is not None and requested=='landscape' else {}
        return reframe(copy.deepcopy(meta), directory, work, speaker, api_key, **plate_args)
    except producer.VisualQualityError as exc:
        if requested != 'auto':
            raise
        # reframe replaces the input only after its media checks. If a later
        # operation fails, never label the changed file with portrait proofs.
        if any(not (directory/name).is_file()
               or producer._file_sha256(directory/name) != digest
               for name, digest in hashes.items()):
            raise producer.VisualQualityError('横版失败且原交付资产已变化，禁止回退') from exc
        print('[横版] 可选转换未通过；保留指纹及验收证明未变化的竖版：'+str(exc), flush=True)
        return {**original, 'layout_fallback': dict(
            version=1, requested='auto', rejected_layout='landscape',
            retained_layout='portrait', reason=str(exc),
            retained_asset_sha256=hashes, rejected_layout_accepted=False)}


def verified_plate_window(meta, plate, original):
    """Only the already inspected, pre-ASS picture from this render is eligible."""
    from presentation import PORTRAIT_LARGE_LIVE_REGION
    from produce_cn import _file_sha256
    spec=meta.get('layout_proof') or {}
    audit=meta.get('corner_review') or {}
    plate=Path(plate)
    if (spec.get('template')!='live-card-in-picture-v1'
            or spec.get('canvas')!={'width':720,'height':1280}
            or spec.get('live_region')!=PORTRAIT_LARGE_LIVE_REGION
            or spec.get('subtitle_position')!='in_picture'
            or meta.get('interview_context') or meta.get('layout_review_only')
            or audit.get('passed') is not True
            or audit.get('ocr_scope')!='whole_picture_before_generated_captions'
            or not plate.is_file() or plate.is_symlink() or plate.samefile(original)
            or audit.get('media_sha256')!=_file_sha256(original)
            or audit.get('caption_free_plate_sha256')!=_file_sha256(plate)
            or audit['media_sha256']==audit['caption_free_plate_sha256']):
        raise ValueError('横版转换缺少同次出片、验收过的无字底片')
    return dict(PORTRAIT_LARGE_LIVE_REGION)


def reframe(meta, directory, work, speaker='林园', api_key=None, *, review_top_trim=0,
            edge_gradient=False, edge_blur=False, source_plate=None):
    """Reuse verified source pixels/audio and timing, then verify the actual new file."""
    import produce_cn as producer
    import presentation
    from editorial_policy import subtitle_files_text, text_digest
    directory,work=Path(directory),Path(work)
    if meta.get('render_mode')!='live_video_card':raise ValueError('横版真人模板需要实际动态画面')
    if meta['layout_proof']['canvas'] not in ({'width':720,'height':1280}, {'width':1280,'height':720}):
        raise ValueError('横版重排输入不是支持的真人窗口布局')
    original=directory/meta['final']
    if producer._file_sha256(original)!=meta['fingerprints']['sha256']:
        raise ValueError('横版重排输入视频指纹变化')
    picture_source=original
    if source_plate is None:
        window=source_window(meta)
    else:
        if (review_top_trim or edge_gradient or edge_blur or os.environ.get('LINYUAN_LAYOUT_REVIEW')=='1'
                or os.environ.get('LINYUAN_LAYOUT_RELEASE')!='1' or style_name()!='quiet'):
            raise ValueError('无字底片仅用于正式横版原画重排')
        window=verified_plate_window(meta,source_plate,original)
        picture_source=Path(source_plate)
    work.mkdir(parents=True,exist_ok=True)
    # Existing illustrated chart footers have source-bound coordinates. Keep
    # their proven layout until a separate chart layout has been verified.
    context=meta.get('interview_context') or {}
    charts=context.get('illustration_cards')
    chosen_style='classic' if charts else style_name()
    layout_review = os.environ.get('LINYUAN_LAYOUT_REVIEW') == '1'
    if (edge_gradient or edge_blur) and not layout_review:
        raise ValueError('横版两侧填充试验仅供离线审阅')
    if edge_gradient and edge_blur:
        raise ValueError('横版两侧填充试验只能选择一种效果')
    if review_top_trim:
        if (not layout_review or type(review_top_trim) is not int or review_top_trim % 2
                or not 0 < review_top_trim <= window['height'] * .10):
            raise ValueError('审阅裁切必须在原真人窗口顶部 10% 内，不能修改生产出片')
        window = {**window, 'y': window['y']+review_top_trim, 'height': window['height']-review_top_trim}
    if layout_review and charts:
        raise producer.VisualQualityError('图表内说明仍占用画面底部，需单独核验可用字幕位置')
    released = (not layout_review and chosen_style == 'quiet'
                and os.environ.get('LINYUAN_LAYOUT_RELEASE') == '1')
    in_picture = layout_review or released
    spec = in_picture_layout(window, chosen_style) if in_picture else layout(chosen_style)
    if source_plate is not None:
        spec['line_capacity']=min(spec['line_capacity'],int((spec['subtitle_region']['width']-32)/(spec['subtitle_font_px']*1.05)))
    region=spec['live_region']
    edge_blur = edge_blur or (released and region['x'] > 0)
    font=os.environ.get('ZH_FONT','Noto Sans CJK SC')
    matched=subprocess.check_output(['fc-match','-f','%{family}',font],text=True)
    if font.casefold() not in matched.casefold():
        raise ValueError('横版字幕字体不可用，拒绝输出缺字方框：'+font)
    captions=read_captions(directory,meta['subtitle_files'])
    subtitle=directory/('landscape-'+meta['subtitle_files'][0])
    presentation.write_ass(captions,subtitle,spec,font)
    if meta.get('field_dialogue'):
        from field_dialogue import accent_question
        accent_question(subtitle,meta['field_dialogue'])
    if text_digest(subtitle_files_text(directory,[subtitle.name])) != meta['subtitle_text_sha256']:
        raise ValueError('横版重排改变了字幕文字')
    bg=work/'landscape-background.png'
    if edge_gradient:
        edge_gradient_background(bg, original, window, region)
    elif not edge_blur:
        background(bg, chosen_style)
    target=work/'landscape.mp4';brand=producer.brand_watermark_path()
    rate=subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
        '-show_entries','stream=avg_frame_rate','-of','default=nw=1:nk=1',str(original)],text=True).strip()
    card_footer=''
    # Reposition the footer on our own generated chart so overlaid captions do
    # not collide with it. The chart's values and attribution remain visible.
    if context.get('graphics_profile_source_sha256')=='67ed2a6894ef419b44607632623c02153fc724907c233a20e33629e7125cd42e':
        for card in context.get('illustration_cards',[]):
            if card.get('kind')!='source_quoted_financial_comparison':continue
            a,b=int(card['start_frame']),int(card['end_frame'])
            condition=f'gte(n,{a})*lt(n,{b})'
            card_footer+=(f",drawbox=x=0:y=570:w=iw:h=150:color=0xfafafa:t=fill:enable='{condition}'"
                f",drawtext=font='Noto Sans CJK SC':text='数据为原访谈中的表述':fontsize=22:fontcolor=0x6e747b:"
                f"x=(w-tw)/2:y=540:enable='{condition}'")
    scaled_picture = (f'[0:v]crop={window["width"]}:{window["height"]}:{window["x"]}:{window["y"]},'
                      f'scale={region["width"]}:{region["height"]}:flags=lanczos,setsar=1{card_footer}')
    side_gutter = CANVAS[0] - (region['x'] + region['width'])
    inputs = ['-i', str(picture_source)]
    if edge_blur:
        if min(region['x'], side_gutter) <= 0 or region['y'] != 0 or region['height'] != CANVAS[1]:
            raise ValueError('模糊延展需要满高画面且左右均有留白')
        # Stretch only the edges of the verified picture. The central panel
        # continues through the render with the same framing and pixels.
        edge_width = max(2, region['width'] // 20 * 2)
        blur = 'setsar=1,gblur=sigma=24:sigmaV=32,eq=contrast=0.82:brightness=-0.10:saturation=0.60'
        picture = (scaled_picture + ',split=3[center][left_source][right_source];'
                   f'[left_source]crop={edge_width}:ih:0:0,scale={region["x"]}:ih:flags=bicubic,{blur}[left];'
                   f'[right_source]crop={edge_width}:ih:iw-ow:0,scale={side_gutter}:ih:flags=bicubic,{blur}[right];'
                   '[left][center][right]hstack=inputs=3:shortest=1')
    else:
        inputs += ['-loop', '1', '-framerate', rate, '-i', str(bg)]
        picture = (scaled_picture + '[v];'
                   f'[1:v][v]overlay={region["x"]}:{region["y"]}:shortest=1')
    brand_width, brand_margin = brand_geometry(side_gutter if in_picture else None, brand)
    brand_overlay = brand_filter(brand_width, brand_margin)
    ffmpeg=['ffmpeg','-y','-loglevel','error']
    brand_input=['-loop','1','-framerate',rate,'-i',str(brand)]
    video_encoding=['-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p']
    audio_encoding=['-af','asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0',
                    '-c:a','aac','-b:a','192k','-ar','48000']
    timeout=max(180,int(meta['duration_sec']*5))
    caption_free_plate=None
    if in_picture:
        caption_free_plate=work/'landscape-caption-free.mp4'
        subprocess.run([*ffmpeg,*inputs,'-filter_complex',picture+'[outv]',
                        '-map','[outv]','-map','0:a:0',*video_encoding,'-crf','0',
                        *audio_encoding,str(caption_free_plate)],check=True,timeout=timeout)
        if edge_blur:
            producer.verify_review_tiled_source_marks(caption_free_plate, 0, meta['duration_sec'],
                                                       work/'tiled-review.json')
        # The same decoded, lossless plate goes to the existing OCR gates and
        # supplies the pixels under the captions in the finished video.
        filters=f'[0:v]ass={subtitle}[base];[1:v]'+brand_overlay
        subprocess.run([*ffmpeg,'-i',str(caption_free_plate),*brand_input,'-filter_complex',filters,
                        '-map','[outv]','-map','0:a:0',*video_encoding,'-crf','18',
                        '-c:a','copy','-movflags','+faststart',str(target)],check=True,timeout=timeout)
    else:
        filters=picture+f',ass={subtitle}[base];[2:v]'+brand_overlay
        subprocess.run([*ffmpeg,*inputs,*brand_input,'-filter_complex',filters,
                        '-map','[outv]','-map','0:a:0',*video_encoding,'-crf','18',
                        *audio_encoding,'-movflags','+faststart',str(target)],check=True,timeout=timeout)
    timeline=presentation.verify_caption_av_timeline(target,captions,meta['duration_sec'])
    checks=presentation.verify_render(target,spec)
    times=context.get('target_sample_times')
    in_picture_checks = {'caption_free_plate':caption_free_plate} if caption_free_plate else {}
    checks.update(producer.verify_live_region_after_render(target,actor_times=times or (),
                                                           live_region=region,**in_picture_checks))
    identity=producer.verify_final_live_identity(target,work,speaker,api_key,'-landscape',
                                                  target_times=times,live_region=region)
    if meta.get('render_mode')=='live_video_card':
        identity=delivery_motion(target,spec,identity)
    # Recognition-aware final-image inspection distinguishes our generated
    # brand from third-party source text; the old shape-only source detector
    # reports our own quiet-layout wordmark as an external logo.
    external_logos=producer.detect_external_logos_after_render(target,'crop',*CANVAS)
    if external_logos:raise producer.VisualQualityError('重排成片仍有外部角标：'+str(external_logos))
    actual=float(producer.probe(target,'format=duration'))
    if abs(actual-meta['duration_sec'])>.15:raise ValueError('横版重排改变了时长')
    fingerprints=producer.build_content_fingerprints(target,subtitle_files_text(directory,[subtitle.name]))
    # Audio is stream-copied; retain the exact original transcript evidence used for dedup.
    for key in ('transcript_ngrams','transcript_simhash'):
        if key in meta['fingerprints']:fingerprints[key]=meta['fingerprints'][key]
    original_sha=meta['fingerprints']['sha256']
    target.replace(original)
    preview,sheet=producer.make_review_assets(original,directory,'-landscape',actual)
    return {**meta,**checks,**({'layout_review_only':True} if layout_review else {}),
            'layout_proof':spec,'resolution':dict(width=1280,height=720,short_edge=720),
            'vertical':False,'duration_sec':round(actual,1),'final_live_identity':identity,
            'fingerprints':fingerprints,'subtitle_files':[subtitle.name],
            'video_title':None,'video_title_proof':None,'audio_card_template':spec['template'],
            'brand_watermark':{**meta.get('brand_watermark',{}),'width_ratio':brand_width/CANVAS[0]},
            'preview_30s':preview,'contact_sheet_6':sheet,
            'subtitle_timing_verified':True,'subtitle_timing_proof':timeline,
            'landscape_reframe':dict(version=6 if chosen_style=='quiet' else 4,style=chosen_style,input_sha256=original_sha,source_window=window,
                **({'source_plate_sha256':meta['corner_review']['caption_free_plate_sha256']} if source_plate is not None else {}),
                output_window=region,review_top_trim=review_top_trim,
                **({'gutter_fill': 'muted_source_edge_gradient'} if edge_gradient else {}),
                **({'gutter_fill': 'soft_source_edge_extension'} if edge_blur else {}),
                audio_stream_copied=False,audio_timeline_normalized=True,
                source_frame_rate=rate,subtitle_timing_preserved=True,
                subtitle_timing_proof=timeline)}
