"""Shared presentation v1: semantic captions, native aspect, thumbnail-first covers.

No source-specific coordinates, network requests, or publishing side effects.
"""
import re
from functools import lru_cache
from pathlib import Path

VERSION = 4
VIDEO_BRAND_SCALE = 1.20
# Bilibili's two-column feed commonly displays a centre square crop of a 16:9
# cover.  Treat that crop as a delivery surface, not merely a preview: headline
# and face must survive it in full.  The extra pixels at either side are only
# background/brand breathing room.
FEED_SAFE_CROP = (280, 0, 1000, 720)
# Keep the old square contract for immutable historical deliveries. New
# covers use the wider 4:3 feed surface without shrinking the whole artwork.
FEED_WIDE_CROP = (160, 0, 1120, 720)
FEED_SAFE_INSET = 16
PROTECTED = ('贵州茅台', '茅台', '五粮液', '片仔癀', '达仁堂', '林园', '林总',
             '价值投资者', '长期投资者', '价值投资', '现金流', '人工智能', '机器人', '不可能', '不会',
             '不能', '没有', '不是', '不应该', '不代表', '基础能源', '新能源', '老能源',
             '买入系统', '卖出系统', '中药板块', '最核心')
UNIT = re.compile(r'(?:\d+(?:\.\d+)?(?:年|月|日|倍|亿|万|元|%|％|个百分点|小时|分钟|秒))+')
CLOSE = '，。！？；：、,.!?;:%％）】》」』”’'


@lru_cache(maxsize=1)
def _caption_tokenizer():
    """Caption-only dictionary. Never change the publisher's POS vocabulary."""
    import jieba
    tokenizer = jieba.Tokenizer()
    for word in PROTECTED:
        tokenizer.add_word(word, freq=1000000)
    return tokenizer


def word_spans(text):
    """Dictionary segmentation plus explicit entity/unit boundary protection."""
    spans = [(start, end) for _, start, end in _caption_tokenizer().tokenize(text)]
    protected = [m.span() for m in UNIT.finditer(text)]
    for word in PROTECTED:
        protected.extend(m.span() for m in re.finditer(re.escape(word), text))
    boundaries = {0, len(text)} | {b for a, b in spans}
    boundaries = {b for b in boundaries if not any(a < b < z for a, z in protected)}
    boundaries = {b for b in boundaries if b in (0,len(text)) or text[b] not in CLOSE}
    points = sorted(boundaries)
    return list(zip(points, points[1:]))


def wrap_words(text, capacity):
    """Explicit lines only; never fall back to character slicing."""
    tokens = [text[a:b] for a, b in word_spans(text)]
    if any(len(t) > capacity for t in tokens):
        raise ValueError('完整词/数字单位超过字幕行容量，需要扩大字幕区域')
    if len(text) <= capacity:
        return [text]
    choices = [b for a, b in word_spans(text)
               if b < len(text) and b <= capacity and len(text)-b <= capacity]
    if not choices:
        raise ValueError('完整词句无法放入两行；必须先重新分段')
    cut = min(choices, key=lambda n: (abs(n-(len(text)/2)) -
               (2 if text[n-1] in '，；：、' else 0), n))
    return [text[:cut], text[cut:]]


def layout_for(width, height, card=False):
    width, height = int(width), int(height)
    if min(width, height) < 480:
        raise ValueError('成片短边不足480')
    if card:
        if (width, height) != (720, 1280):
            raise ValueError('人物卡画布必须为720×1280')
        mode, region, font = 'audio_card', dict(x=38,y=874,width=644,height=166), 44
    else:
        mode = 'landscape' if width > height*1.15 else ('portrait' if height > width*1.15 else 'square')
        region = dict(x=round(width*.06), y=round(height*(.73 if mode=='portrait' else .72)),
                      width=round(width*.88), height=round(height*.25))
        # Ultrawide interviews must remain readable at phone width too. Cap by
        # short edge so two lines still fit the reserved region.
        font = min(int(min(width,height)*.08),
                   max(28, round(min(width,height)*.055), round(width*.035)))
        font = min(int(min(width,height)*.10), round(font*1.40))
        # Captions have one line: the obsolete two-line height limit was
        # unnecessarily shrinking wide interviews after the single-line fix.
        font = min(font, int((region['height']-16)/1.448))
    from caption_readability import VERSION as READABILITY_VERSION
    return {'version':VERSION,'mode':mode,'canvas':{'width':width,'height':height},
            'subtitle_region':region,'subtitle_font_px':font,'subtitle_max_lines':1,
            'subtitle_vertical_alignment':'center','subtitle_layout_version':6,
            'readability_version':READABILITY_VERSION,
            # A filled ASS box reads as a white slab on interview footage and
            # can cover the speaker.  Use the familiar high-contrast treatment
            # used by native short-video captions: white glyphs, dark edge and
            # a small shadow, with no full-line backing panel.
            'subtitle_style':'white-outline','subtitle_font_unit':'visible-glyph-px',
            'subtitle_preferred_max_seconds':6.0,'subtitle_max_seconds':8.0,'subtitle_target_seconds':3.5,
            'word_boundary_policy':'semantic-v1','caption_boundary_policy':'source-sentence-v2',
            'terminal_punctuation_policy':'no-comma-period',
            'line_capacity':max(8, int((region['width']-32)/(font*1.05)))}


def live_card_layout(theme='contrast'):
    """Same verified moving window and caption geometry, two visual treatments."""
    if theme not in ('contrast', 'light'):
        raise ValueError('真人卡风格只支持 contrast/light')
    layout = layout_for(720, 1280, True)
    layout['live_card_theme'] = theme
    if theme == 'contrast':
        layout['subtitle_style'] = 'white-outline'
    return layout


PORTRAIT_LARGE_LIVE_REGION = dict(x=20, y=256, width=680, height=752)


def portrait_review_layout(theme, live_region):
    layout = live_card_layout(theme)
    # Keep the accepted composition. Use its lower picture area for the same
    # single-line caption, with room for the outline above the picture edge.
    layout.update(template='live-card-in-picture-v1', live_region=dict(live_region),
                  subtitle_position='in_picture',
                  subtitle_region=dict(x=live_region['x'] + 12,
                      y=live_region['y'] + live_region['height'] - 120,
                      width=live_region['width'] - 24, height=112))
    return layout


def footer_layout_for(width, height, *, single_line=False):
    """Opt-in caption band outside the original image; never cover a mouth.

    Source pixels keep their original size and aspect. This changes the output
    canvas, so the caller must apply footer_filter before burning this layout.
    """
    layout = layout_for(width, height)
    width, height = int(width), int(height)
    band = (int(layout['subtitle_font_px'] * (1 if single_line else 2) * 1.448) + 33) // 2 * 2
    # Keep the publisher's existing 2*font safe region plus outer padding.
    # A compact single-line footer must satisfy that independent gate too.
    if single_line:band=max(band,(2*layout['subtitle_font_px']+17)//2*2)
    canvas_h = height + band
    layout.update(canvas=dict(width=width,height=canvas_h),
        mode='landscape' if width>canvas_h*1.15 else ('portrait' if canvas_h>width*1.15 else 'square'),
        source_region=dict(x=0,y=0,width=width,height=height),
        subtitle_position='dedicated_footer',subtitle_style='white-outline',
        footer_color='#101c2b')
    layout['subtitle_region']={**layout['subtitle_region'],'y':height+8,'height':band-16}
    return layout


def footer_filter(layout):
    if layout.get('subtitle_position') != 'dedicated_footer':
        return 'null'
    canvas=layout['canvas']
    return f"pad={canvas['width']}:{canvas['height']}:0:0:color=0x101c2b"


def prepare_captions(entries, layout):
    """Reconnect ASR fragments across nearby cues, then segment on words/pauses.

    Character timestamps interpolate *within each original cue*, preserving pauses
    and limiting drift; no text is paraphrased or discarded. Overlapping source
    cue end times are clipped to the next start time.
    """
    cap = layout['line_capacity']
    if entries and all(e.get('semantic_group') is True for e in entries):
        return [{**e,
                 'lines': wrap_words(e['zh'], e.get('line_capacity', cap)),
                 'font_px': e.get('font_px', layout['subtitle_font_px'])}
                for e in entries]
    entries = sorted(entries, key=lambda e: e['start_sec'])
    groups, group, last_end = [], [], None
    for i, entry in enumerate(entries):
        a, b = float(entry['start_sec']), float(entry['end_sec'])
        if i+1 < len(entries):
            b = min(b, float(entries[i+1]['start_sec']))
        text = re.sub(r'\s+', '', entry.get('zh') or '')
        if not text:
            continue
        if b <= a:
            raise ValueError('字幕时间重叠到零长度，禁止静默丢弃文本')
        # 原版只在较长停顿或上一 cue 末尾已有句末标点时分组。
        # SenseVoice 经常把口语标点省掉，于是多个 ASR cue 会被拼成一个超长
        # 字符流，再按屏幕容量机械切开，出现“邀请到的嘉宾也是我们首席 /
        # 说的新朋友来自0元投资的”这种半句话。现在把 ASR cue 本身也作为
        # 软语义边界：已有 cue 只要持续够可读，就先结束当前组；极短碎片
        # 才允许和下一 cue 合并。
        group_dur = (last_end-group[0][1]) if group and last_end is not None else 0
        unfinished = bool(group and re.search(r'(?:还更|更加|因为|所以|如果|那么|但是|而且|以及|的|把|被|与|比|要|更|还|是)$', ''.join(c[0] for c in group)))
        # An ASR cue is only a soft boundary. Reconnect 茅/台 and numeric units
        # before splitting screens; the 1.15s cutoff must not split a token.
        joined = ''.join(c[0] for c in group) + text
        boundary = len(group)
        split_word = group and any(lo < boundary < hi for lo, hi in word_spans(joined))
        if group and (a-last_end > .45 or group[-1][0] in '。！？!?' or
                      (group_dur >= 1.15 and not split_word and not unfinished)):
            groups.append(group); group=[]
        for k, char in enumerate(text):
            group.append((char, a+(b-a)*k/len(text), a+(b-a)*(k+1)/len(text)))
        last_end=b
    if group:
        groups.append(group)
    result=[]
    for group in groups:
        text=''.join(x[0] for x in group)
        stops=[b for a,b in word_spans(text)]
        start=0
        while start < len(text):
            candidates=[]
            for end in stops:
                if end <= start or end-start > 2*cap:
                    continue
                part=text[start:end]
                longest=max((b-a for a,b in word_spans(part)),default=0)
                cue_cap=max(cap,longest)
                cue_font=layout['subtitle_font_px']
                if longest>cap:
                    # A whole date/unit may exceed the enlarged default size.
                    # Fit that cue only, rather than split the entity or shrink
                    # every subtitle in the video. Never drop below 28px.
                    cue_font=min(cue_font,int((layout['subtitle_region']['width']-32)/(cue_cap*1.05)))
                    if cue_font<28:
                        continue
                try:
                    lines=wrap_words(part,cue_cap)
                except ValueError:
                    continue
                duration=group[end-1][2]-group[start][1]
                if duration <= 6 or not candidates:
                    candidates.append((end,lines,duration,cue_font))
            if not candidates:
                raise ValueError('字幕含无法安全展示的超长完整词')
            usable=[c for c in candidates if c[2] <= 6] or candidates[:1]
            strong=[c for c in usable if text[c[0]-1] in '。！？!?' and c[2]>=.8]
            soft=[c for c in usable if text[c[0]-1] in '，；：,;:' and c[2]>=1.0]
            end,lines,duration,cue_font=(strong[-1] if strong else (soft[-1] if soft else usable[-1]))
            if end<len(text) and group[-1][2]-group[end][1]<.8:
                # Do not leave a flashing "呢？" or a lone sentence ending on
                # the next screen after increasing font size.
                balanced=[c for c in usable if c[0]<end and len(text)-c[0]>=4
                          and group[-1][2]-group[c[0]][1]>=.8]
                if balanced:
                    end,lines,duration,cue_font=balanced[-1]
            if duration < .25:
                # 极短 ASR 碎片不单独闪屏：优先并入上一屏；若是首屏则
                # 扩到下一个完整词边界。保留全部原文，不放宽最终可读性。
                if result and len(result[-1]['zh']) + len(text[start:end]) <= 2*cap:
                    merged=result[-1]['zh']+text[start:end]
                    try:
                        merged_lines=wrap_words(merged,max(cap, max((b-a for a,b in word_spans(merged)),default=cap)))
                        result[-1]['zh']=merged; result[-1]['lines']=merged_lines
                        result[-1]['end_sec']=group[end-1][2]
                        start=end; continue
                    except ValueError:
                        pass
                later=[c for c in usable if c[0]>end and c[2]>=.25]
                if later:
                    end,lines,duration,cue_font=later[0]
                else:
                    raise ValueError('字幕极短碎片无法安全并入相邻完整意群')
            result.append({'start_sec':group[start][1],'end_sec':group[end-1][2],
                           'zh':text[start:end],'en':'','lines':lines,'font_px':cue_font})
            start=end
    if ''.join(e['zh'] for e in result) != ''.join(re.sub(r'\s+','',e.get('zh') or '') for e in entries):
        raise ValueError('字幕重分段改变了原文')
    return result


def trim_display_overlap(screens):
    """End the outgoing screen at the next onset for <=80ms ASR jitter."""
    out=list(screens)
    for i,(left,right) in enumerate(zip(screens,screens[1:])):
        stop=float(right['start_sec'])
        overlap=float(left['end_sec'])-stop
        if 0<overlap<=.080001 and stop-float(left['start_sec'])>=.80:
            out[i]=dict(left,end_sec=stop)
    return out


def write_ass(entries, path, layout, font_name):
    from caption_readability import ass_font_size
    if layout.get('subtitle_max_lines') == 1:
        from caption_lines import one_line_screens
        prepared=trim_display_overlap(one_line_screens(entries,layout))
    else:
        prepared=prepare_captions(entries,layout)
    region=layout['subtitle_region']; font=layout['subtitle_font_px']
    w,h=layout['canvas']['width'],layout['canvas']['height']
    x,y=region['x']+region['width']//2,region['y']+region['height']//2
    def ts(t):
        ticks=round(t*100)
        return f'{ticks//360000}:{ticks//6000%60:02}:{ticks//100%60:02}.{ticks%100:02}'
    # BorderStyle=3 creates a solid rectangular backing behind every subtitle.
    # It was the source of the conspicuous white panels in live footage.  Keep
    # captions readable over light and dark frames with a glyph outline instead.
    color,outline_color,box_style,box_outline='&H00FFFFFF','&H00000000',1,2.5
    lines=['[Script Info]','ScriptType: v4.00+','WrapStyle: 2',f'PlayResX: {w}',f'PlayResY: {h}',
           '', '[V4+ Styles]',
           'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
           f'Style: ZH,{font_name},{ass_font_size(font,font_name)},{color},&H000000FF,{outline_color},{outline_color},0,0,0,0,100,100,0,0,{box_style},{box_outline},0,5,0,0,0,1',
           '', '[Events]','Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    for cue in prepared:
        # Display-only cleanup: transcript and timing remain intact. Preserve
        # question/exclamation marks, decimals, and punctuation inside a line.
        cue['display_lines'] = (list(cue['lines']) if layout.get('preserve_display_text') else
                                [re.sub(r'[，。,．.]+(?=[”’」』）】]*$)', '', t) for t in cue['lines']])
        # Literal braces/backslashes are escaped; only our explicit line breaks are ASS commands.
        rendered='\\N'.join(t.replace('\\','／').replace('{','（').replace('}','）') for t in cue['display_lines'])
        size=ass_font_size(cue['font_px'],font_name)
        lines.append(f'Dialogue: 0,{ts(cue["start_sec"])},{ts(cue["end_sec"])},ZH,,0,0,0,,{{\\an5\\pos({x},{y})\\fs{size}}}{rendered}')
    Path(path).write_text('\n'.join(lines),encoding='utf-8-sig')
    return prepared


def verify_caption_av_timeline(path, entries, expected_duration, tolerance=.08):
    """Reject a rendered file whose audio/video clocks no longer share zero.

    Subtitle timestamps are relative to the selected excerpt.  Checking that an
    ASS file round-trips is insufficient: a stream-copied audio track can retain
    a non-zero PTS and make every caption appear late.  This check is independent
    of text layout and applies to every reframe before it can replace a verified
    delivery.
    """
    import json
    import math
    import subprocess
    data=json.loads(subprocess.check_output([
        'ffprobe','-v','error','-show_entries',
        'stream=codec_type,start_time,duration:format=duration',
        '-of','json',str(path)],text=True))
    streams={row.get('codec_type'):row for row in data.get('streams',[])}
    if not {'audio','video'} <= set(streams):
        raise ValueError('成片缺少音频或视频流，无法验收字幕同步')
    def number(value, name):
        try:
            result=float(value)
        except (TypeError,ValueError):
            raise ValueError('成片缺少可验证的'+name) from None
        if not math.isfinite(result):
            raise ValueError('成片'+name+'不是有限数')
        return result
    video_start=number(streams['video'].get('start_time'),'视频起始时间')
    audio_start=number(streams['audio'].get('start_time'),'音频起始时间')
    duration=number(data.get('format',{}).get('duration'),'时长')
    if abs(video_start)>tolerance or abs(audio_start)>tolerance:
        raise ValueError(f'成片时间轴未归零：video={video_start:.3f}s audio={audio_start:.3f}s')
    if abs(video_start-audio_start)>tolerance:
        raise ValueError(f'成片音视频时间轴不同步：差{abs(video_start-audio_start):.3f}s')
    if abs(duration-float(expected_duration))>.15:
        raise ValueError('成片时长与字幕母时间轴不一致')
    cues=sorted(entries,key=lambda row:float(row['start_sec']))
    if not cues:
        raise ValueError('没有可验收的字幕时间轴')
    previous=0.0
    for cue in cues:
        start,end=float(cue['start_sec']),float(cue['end_sec'])
        if not (math.isfinite(start) and math.isfinite(end) and 0<=start<end<=duration+tolerance):
            raise ValueError('字幕时间轴超出最终成片')
        if start+1e-6 < previous:
            raise ValueError('字幕时间轴倒退')
        previous=end
    return dict(version=1, checked_cues=len(cues), duration_sec=round(duration,3),
                video_start_sec=round(video_start,4),audio_start_sec=round(audio_start,4),
                av_offset_sec=round(audio_start-video_start,4),tolerance_sec=tolerance,
                passed=True)


def cover_break_penalty(lines):
    """Observable phrase breaks only; never edits the reviewed cover words."""
    tails=('不是','而是','因为','所以','取决于','来自','不靠','靠','把','被','的','才','是','唯一')
    return (sum(line.endswith(tails) for line in lines[:-1])
            +sum(line.startswith('的') for line in lines[1:]))


def cover_headline(title, speaker='林园', max_lines=2, line_capacity=9, min_line_chars=3):
    from headline_policy import cover_copy, body, compact
    # A caller may supply already-reviewed cover copy. Rendering must not
    # reinterpret it as a new title and replace its words with a topic label.
    if type(line_capacity) is not int or not 4 <= line_capacity <= 12:
        raise ValueError('封面单行容量无效')
    if type(min_line_chars) is not int or min_line_chars not in (2,3):
        raise ValueError('封面短行容量无效')
    text=body(title,speaker)
    short=text if len(compact(text))<=18 else cover_copy(title, speaker=speaker)['text']
    clauses=[part for part in re.split(r'[，,。；;]',short) if part]
    if len(clauses)==2 and all(len(part)<=line_capacity for part in clauses):
        return clauses
    if max_lines>=3 and len(clauses)==2 and sum(len(part)>line_capacity for part in clauses)==1:
        # Keep the actual clause boundary in source46's quote. Balancing the
        # entire text put the next clause's "你" at the end of the first line.
        lines=[]
        for part in clauses:
            if len(part)<=line_capacity:
                lines.append(part)
                continue
            cuts=[b for _,b in word_spans(part) if b<len(part)
                  and max(b,len(part)-b)<=line_capacity]
            if not cuts:
                break
            cut=min(cuts,key=lambda b:(cover_break_penalty([part[:b],part[b:]]),
                                       bool(re.search(r'(?:你|我|他|她|要|是|的|把|被)$',part[:b])),
                                       abs(b-len(part)/2)))
            lines.extend([part[:cut],part[cut:]])
        if len(lines)==3:
            return lines
    # Actual source42 quote was balanced into "垄断了好我有 / 定价权我说了算".
    # Preserve its complete clauses before trying character-balanced breaks.
    if len(clauses)==3 and all(3<=len(part)<=line_capacity for part in clauses):
        if max_lines>=3:
            return clauses
        clause_pairs=[[''.join(clauses[:i]),''.join(clauses[i:])] for i in (1,2)]
        clause_pairs=[pair for pair in clause_pairs if max(map(len,pair))<=line_capacity]
        if clause_pairs:
            return min(clause_pairs,key=lambda pair:abs(len(pair[0])-len(pair[1])))
    text=''.join(clauses)
    if len(text)<=line_capacity:return [text]
    # A dictionary protects words but still splits "不是靠 / 投入". Prefer a
    # complete predicate. Three lines are opt-in only for layouts with room.
    def broken_phrase(lines):
        # Actual covers split “才 / 是最好模式” and “最核心 / 的东西”.
        # These penalties choose another dictionary boundary without deleting
        # words, shrinking type, or claiming a complete syntactic parser.
        return cover_break_penalty(lines)
    points=[b for a,b in word_spans(text) if b<len(text)]
    pairs=[[text[:cut],text[cut:]] for cut in points if max(cut,len(text)-cut)<=line_capacity]
    best=min(pairs,key=lambda ls:(broken_phrase(ls),abs(len(ls[0])-len(ls[1])))) if pairs else None
    if best is not None and (not broken_phrase(best) or max_lines<3):return best
    if max_lines<3:
        raise ValueError('完整词句无法放入两行；必须先重新分段')
    triples=[[text[:a],text[a:b],text[b:]] for a in points for b in points
             if a<b and max(a,b-a,len(text)-b)<=line_capacity and min(a,b-a,len(text)-b)>=min_line_chars]
    complete=[ls for ls in triples if not broken_phrase(ls)]
    if not complete:
        if best is not None:return best
        if triples:
            return min(triples,key=lambda ls:(broken_phrase(ls),max(map(len,ls))-min(map(len,ls))))
        raise ValueError('完整词句无法放入三行；必须重新审核封面文案')
    # Keep contrast markers with their clause; otherwise prefer balanced lines.
    return min(complete,key=lambda ls:(-sum(x.startswith(('不是','而是')) for x in ls[1:]),
                                      max(map(len,ls))-min(map(len,ls))))


def editorial_detail_ok(identity):
    """Keep legacy proofs at 60. A new, strongly matched inset may use 40–60."""
    detail = identity.get('sharpness', 0)
    if detail >= 60:
        return True
    secondary = identity.get('inset_detail') or {}
    box = identity.get('face_box') or []
    measured = secondary.get('measured_size') or []
    # A real, large native face can look soft at full size but retain detail
    # at feed size. Require stronger identity and a separate downsample test.
    small = (20 <= detail < 40 and len(box)==4 and min(box[2:])>=144
             and identity.get('cosine_score',0)>=.60 and secondary.get('detail_at_96',0)>=50)
    return ((small or 40 <= detail < 60) and identity.get('cosine_score',0) >= .55
            and len(box)==4 and min(box[2:])>=96 and len(measured)==2
            and secondary.get('native_value',0) >= (20 if small else 40)
            and round(secondary['native_value'],2) == detail
            and secondary.get('value',0) >= (25 if small else 40)
            and secondary.get('metric') == 'face_laplacian_downsample_only_128_v1'
            and secondary.get('downsample_only') is True
            and secondary.get('native_size') == box[2:]
            and measured == [min(128,box[2]),round(box[3]*min(128,box[2])/box[2])])


def select_cover_style(clean_source, title, requested='auto'):
    """Prefer real scenes; vary verified portrait cards without random rerenders."""
    if requested not in ('auto','editorial','scene','photo','light','dark'):
        raise ValueError('封面风格只支持 auto/editorial/scene/photo/light/dark')
    if requested in ('editorial','scene','photo') and not clean_source:
        raise ValueError('原画未通过清理，不能强制原画封面')
    if requested != 'auto':
        return requested
    # Reference-account inspection: clean expressive scene first. The renderer
    # may fall back to editorial copy if the real frame cannot pass scene QA.
    if clean_source:
        return 'scene'
    import hashlib
    # A bounded, deterministic warm-paper alternative. No generated portrait,
    # no change to the video template or subtitle background.
    return 'light' if hashlib.sha256(title.encode('utf-8')).digest()[0] % 3 == 0 else 'dark'


def feed_safe_box(box, inset=FEED_SAFE_INSET, crop=FEED_SAFE_CROP):
    """True when a headline/face survives the centre-square feed crop."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return False
    x0, y0, x1, y1 = map(float, box)
    left, top, right, bottom = crop
    return (left + inset <= x0 <= x1 <= right - inset
            and top + inset <= y0 <= y1 <= bottom - inset)


def write_feed_square(image, path):
    """Write the exact centre-square crop used by the feed-quality gate."""
    from PIL import Image
    if image.size != (1280, 720):
        raise ValueError('信息流封面验证只接受1280×720画布')
    target = Path(path).with_name(Path(path).stem + '_feed_square.jpg')
    image.crop(FEED_SAFE_CROP).resize((360, 360), Image.Resampling.LANCZOS).save(target, quality=95)
    return target


def write_feed_wide(image, path):
    """A real 4:3 crop; never squash the 16:9 artwork into a square."""
    import hashlib
    from PIL import Image
    if image.size != (1280, 720):
        raise ValueError('信息流封面验证只接受1280×720画布')
    target = Path(path).with_name(Path(path).stem + '_feed_4_3.jpg')
    image.crop(FEED_WIDE_CROP).resize((480, 360), Image.Resampling.LANCZOS).save(target, quality=95)
    return dict(cover_layout_version=3, feed_aspect_ratio='4:3',
                feed_safe_crop=list(FEED_WIDE_CROP), feed_preview=target.name,
                feed_preview_sha256=hashlib.sha256(target.read_bytes()).hexdigest())


def save_scene_cover(image, path, face, identity):
    """Keep a clean, sharp landscape scene without added text or a blurred frame."""
    import cv2
    import hashlib
    import json
    import numpy as np
    from PIL import Image
    w, h = image.size
    if w < 960 or h < 540 or not 1.6 <= w / h <= 1.95:
        raise ValueError('现场原画封面需要足够清晰的横向画面，不能大幅裁竖图')
    if (not face or identity.get('engine') != 'opencv_yunet_sface_cpu'
            or identity.get('cosine_score', 0) < max(.363, identity.get('threshold', 1))
            or identity.get('sharpness', 0) < 60):
        raise ValueError('现场原画封面人物身份或清晰度不足')
    x, y, fw, fh = face
    cw, ch = min(w, int(h * 16 / 9)), min(h, int(w * 9 / 16))
    left = max(0, min(round(x + fw / 2 - cw / 2), w - cw))
    top = max(0, min(round(y + fh / 2 - ch / 2), h - ch))
    if (fw / cw < .10 or x < left or y < top
            or x + fw > left + cw or y + fh > top + ch):
        raise ValueError('现场原画封面人脸过小或裁切不完整')
    result = image.crop((left, top, left + cw, top + ch)).resize((1280, 720), Image.Resampling.LANCZOS)
    frame = cv2.cvtColor(np.asarray(result), cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    if any(float(e.mean()) < 5 and float(e.std()) < 2
           for e in (gray[:18], gray[-18:], gray[:, :32], gray[:, -32:])):
        raise ValueError('现场原画封面存在黑色填充边')
    detector = cv2.QRCodeDetector()
    found, points = detector.detect(frame)
    if found and points is not None and qr_is_plausible(points, 1280, 720) and qr_candidate_has_finders(frame, points):
        raise ValueError('现场原画封面存在二维码')
    result.save(path, quality=95)
    thumb = Path(path).with_name(Path(path).stem + '_list_160.jpg')
    result.resize((160, 90), Image.Resampling.LANCZOS).save(thumb, quality=95)
    # Map the verified source face into the 16:9 result before accepting the
    # no-text scene cover.  A beautiful source frame is still unusable if the
    # platform's square crop removes half the face.
    scale_x, scale_y = 1280 / cw, 720 / ch
    face_box = [(x-left)*scale_x, (y-top)*scale_y,
                (x+fw-left)*scale_x, (y+fh-top)*scale_y]
    if not feed_safe_box(face_box, crop=FEED_WIDE_CROP):
        raise ValueError('现场原画封面的人脸不在信息流中心安全区')
    feed = write_feed_wide(result, path)
    proof = dict(version=VERSION, style='scene', canvas=dict(width=1280, height=720),
        headline_lines=[], font_px=0, thumbnail_font_px=0, text_boxes=[],
        no_overflow=True, thumbnail=thumb.name, no_added_text=True,
        source_kind='verified_source_frame', source_resolution=dict(width=w, height=h),
        source_identity=identity, crop=[left, top, cw, ch],
        face_box=face_box, face_fully_visible=True, no_black_bars=True, no_qr=True,
        feed_safe_face=True, feed_safe_text=True,
        sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest())
    proof.update(feed)
    Path(str(path) + '.proof.json').write_text(json.dumps(proof, ensure_ascii=False, indent=2))
    return proof


def dark_cover(portrait_path, title, speaker, font_path, font_index=0, palette='dark'):
    """Large side-by-side editorial cover with modest feed-crop margins."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    if not portrait_path or not Path(portrait_path).is_file():
        raise ValueError('深色封面缺少真人参考图')
    if palette not in ('dark', 'light'):
        raise ValueError('未知真人卡片配色')
    light = palette == 'light'
    background = (244,239,229) if light else (20,27,36)
    primary = (25,37,49) if light else (248,249,250)
    accent = (133,45,27) if light else (255,202,70)
    muted = (73,83,91) if light else (168,178,192)
    image=Image.new('RGB',(1280,720),background)
    draw=ImageDraw.Draw(image)
    try:
        # A complete two-character word may occupy the final line. Keeping
        # “不变” whole restores a large portrait instead of squeezing six
        # characters against a smaller panel. Negation is never a dangling line.
        lines=cover_headline(title,speaker,max_lines=3,line_capacity=5,min_line_chars=2)
        portrait_left, portrait_width = 752, 352
    except ValueError:
        # Long reviewed copy keeps all its words; only its panel width adapts.
        lines=cover_headline(title,speaker,max_lines=3,line_capacity=6)
        portrait_left, portrait_width = 848, 256
    # Restore the large right-hand portrait instead of a tiny top-right icon.
    # Its face remains in the 4:3 crop; shoulders may extend into the side bleed.
    portrait=ImageOps.contain(Image.open(portrait_path).convert('RGB'),(portrait_width,584),
                              method=Image.Resampling.LANCZOS)
    portrait_xy=(portrait_left+(portrait_width-portrait.width)//2,68+(584-portrait.height)//2)
    image.paste(portrait,portrait_xy)
    draw.rectangle((176,172,192,202),fill=accent)
    tagfont=ImageFont.truetype(font_path,30,index=font_index)
    draw.text((176,66),speaker+' / 观点摘录',font=tagfont,fill=muted)
    font=ImageFont.truetype(font_path,112,index=font_index)
    boxes=[]
    for i,line in enumerate(lines):
        xy=(176,190+i*140) if len(lines)==3 else (176,252+i*148)
        draw.text(xy,line,font=font,fill=primary if i==0 else accent)
        boxes.append(draw.textbbox(xy,line,font=font))
    draw.text((176,650),'人物资料图 · 个人观点仅供交流',font=tagfont,fill=muted)
    face_box=[portrait_xy[0],portrait_xy[1],portrait_xy[0]+portrait.width,portrait_xy[1]+portrait.height]
    return image,lines,112,boxes,face_box


def cover_proof(image, path, lines, font_size, boxes, style=None, face_box=None,
                feed_crop=FEED_SAFE_CROP):
    import json
    from PIL import Image
    wide = tuple(feed_crop) == FEED_WIDE_CROP
    if tuple(feed_crop) not in (FEED_SAFE_CROP, FEED_WIDE_CROP):
        raise ValueError('未知信息流裁切合同')
    bounds = (176,190,1104,650) if wide else (296,300,984,650)
    three_line=(len(lines)==3 and (style in ('dark','editorial') or wide and style=='light') and len(boxes)==3
        and all(bounds[0]<=b[0] and bounds[1]<=b[1] and b[2]<=bounds[2] and b[3]<=bounds[3] for b in boxes)
        and all(a[3]<=b[1] for a,b in zip(boxes,boxes[1:])))
    if (len(lines)>2 and not three_line) or font_size<96 or any(b[0]<0 or b[1]<0 or b[2]>1280 or b[3]>720 for b in boxes):
        raise ValueError('封面大字/边界验收失败')
    feed_required = style in {'dark','editorial'} or wide and style=='light'
    if feed_required and (not all(feed_safe_box(box, crop=feed_crop) for box in boxes)
                          or (face_box is not None and not feed_safe_box(face_box, crop=feed_crop))):
        raise ValueError('封面主体或标题超出信息流中心安全区')
    thumb=Path(path).with_name(Path(path).stem+'_list_160.jpg')
    image.resize((160,90),Image.Resampling.LANCZOS).save(thumb,quality=95)
    feed=(write_feed_wide(image,path) if wide else write_feed_square(image,path)) if feed_required else None
    proof={'version':VERSION,'canvas':{'width':1280,'height':720},'headline_lines':lines,
           'font_px':font_size,'thumbnail_font_px':font_size/8,'thumbnail':thumb.name,
           'text_boxes':boxes,'no_overflow':True}
    if style:
        proof['style']=style
    if three_line:
        proof['headline_layout']='three_line_statement'
    if feed_required:
        proof.update(feed_safe_text=True,feed_safe_face=face_box is not None,
                     face_box=list(face_box) if face_box is not None else None)
        if wide:
            import hashlib
            proof.update(feed, sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest())
        else:
            proof.update(feed_safe_crop=list(FEED_SAFE_CROP),feed_square=feed.name)
    Path(str(path)+'.proof.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
    return proof


def qr_is_plausible(points, width, height):
    import cv2
    import numpy as np
    p=np.asarray(points).reshape(4,2)
    if not np.isfinite(p).all() or (p<0).any() or (p[:,0]>=width).any() or (p[:,1]>=height).any():
        return False
    edges=np.roll(p,-1,axis=0)-p
    lengths=np.linalg.norm(edges,axis=1)
    if min(lengths)<8 or max(lengths)/min(lengths)>1.8:
        return False
    angles=abs((edges*np.roll(edges,-1,axis=0)).sum(axis=1)/(lengths*np.roll(lengths,-1)))
    return bool((angles<.5).all() and cv2.isContourConvex(p.astype('float32')))


def qr_candidate_has_finders(frame, points):
    """An undecoded quad needs QR finder structure, not just four corners.

    OpenCV detects large quads across faces/bookshelves in this interview.
    Preserve undecodable/damaged codes with two surviving finder patterns;
    decoded codes and the producer's separate cropped-finder gate still reject.
    """
    import cv2
    import numpy as np
    p=np.asarray(points,dtype=np.float32).reshape(4,2)
    target=np.array([[0,0],[223,0],[223,223],[0,223]],dtype=np.float32)
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY) if frame.ndim==3 else frame
    square=cv2.warpPerspective(gray,cv2.getPerspectiveTransform(p,target),(224,224))
    template=np.zeros((7,7),dtype=np.uint8)
    template[1:6,1:6]=255; template[2:5,2:5]=0
    for modules in range(21,178,4):
        size=max(7,round(224*7/modules))
        edge=min(112,size+max(6,round(size*.25)))
        pattern=cv2.resize(template,(size,size),interpolation=cv2.INTER_NEAREST)
        pattern=cv2.GaussianBlur(pattern,(3,3),.6)
        hits=0
        for corner in (square[:edge,:edge],square[:edge,-edge:],
                       square[-edge:,:edge],square[-edge:,-edge:]):
            _,score,_,point=cv2.minMaxLoc(cv2.matchTemplate(corner,pattern,cv2.TM_CCOEFF_NORMED))
            x,y=point
            hits+=int(score>=.65 and float(corner[y:y+size,x:x+size].std())>=35)
        if hits>=2:
            return True
    return False


def verify_render(path, layout, samples=12):
    """Check actual encoded dimensions and frames, not a hardcoded portrait window."""
    import cv2
    import numpy as np
    cap=cv2.VideoCapture(str(path))
    width,height=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if (width,height)!=(layout['canvas']['width'],layout['canvas']['height']):
        cap.release(); raise ValueError('编码尺寸与版式证明不符')
    count=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    detector=cv2.QRCodeDetector(); black=0; checked=0
    for i in range(samples):
        cap.set(cv2.CAP_PROP_POS_FRAMES,int(count*(i+.5)/samples))
        ok,frame=cap.read()
        if not ok:
            cap.release(); raise ValueError('成片复检抽帧不足')
        checked+=1
        # In the generated card, source pixels exist only in this window.
        # Detecting across title glyphs + source pixels creates false QR quads
        # spanning unrelated layers (observed in actual final_3 on 2026-09-06).
        # Keep full-frame detection for native footage, and retain the separate
        # partial-finder checks on the moving source window in the producer.
        live=layout.get('live_region')
        if live:
            qr_frame=frame[live['y']:live['y']+live['height'],live['x']:live['x']+live['width']]
        else:
            qr_frame=frame[360:830,44:676] if layout['mode']=='audio_card' else frame
        qh,qw=qr_frame.shape[:2]
        scaled=cv2.resize(qr_frame,(round(qw*min(1,960/qw)),round(qh*min(1,960/qw))))
        found,points=detector.detect(scaled)
        text=''
        if found and points is not None:
            # OpenCV can return a collinear false candidate, then crash during
            # decode. A zero-area quad cannot be a QR image; validate first.
            quad=np.asarray(points,dtype=np.float32).reshape(4,2)
            if not np.isfinite(quad).all() or abs(cv2.contourArea(quad))==0:
                points=None
            else:
                text,_=detector.decode(scaled,points)
        plausible=points is not None and qr_is_plausible(points,scaled.shape[1],scaled.shape[0])
        finder_match=plausible and qr_candidate_has_finders(scaled,points)
        if plausible:
            # Keep the actual candidate for review even when it lacks QR structure.
            import json
            proof=Path(path).parent/'_tmp'/'qr_review'; proof.mkdir(parents=True,exist_ok=True)
            name=f'{Path(path).stem}-frame-{i}'
            cv2.imwrite(str(proof/(name+'.jpg')),scaled)
            (proof/(name+'.json')).write_text(json.dumps(dict(points=points.tolist(),
                decoded=bool(text),finder_match=bool(finder_match))))
        if text or finder_match:
            cap.release(); raise ValueError(f'成片第{i}个抽检帧存在二维码候选')
        from source_geometry import has_black_fill
        # Generated card margins are intentional typography space. Inspect
        # actual source pixels, so a light template cannot hide source bars
        # and a dark template cannot be mistaken for failed source framing.
        black+=int(has_black_fill(qr_frame))
    cap.release()
    if black>=max(2,samples//2):
        raise ValueError('成片存在持续黑色填充边')
    return {'live_region_verified':True,'no_qr_verified':True,'no_black_bars_verified':True,
            'render_checks':{'version':VERSION,'frames_checked':checked,
                             'dimensions_match':True,'qr_detected':False,'black_edge_hits':black,
                             'black_edge_scope':'source_window' if layout['mode']=='audio_card' or layout.get('live_region') else 'full_frame',
                             'qr_scope':'source_window' if layout['mode']=='audio_card' or layout.get('live_region') else 'full_frame'}}
