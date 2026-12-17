"""Two-line editorial cover from an already verified source frame.

This renderer never certifies identity or rewrites copy. The caller supplies the
verified face and reviewed headline; all geometry is recorded for inspection.
"""
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path


def font_path():
    candidates = [os.environ.get('COVER_FONT_PATH'),
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc',
        '/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf',
        '/System/Library/Fonts/PingFang.ttc',
        '/System/Library/Fonts/Hiragino Sans GB.ttc',
        '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc']
    for name in candidates:
        if name and Path(name).is_file():
            return name
    raise ValueError('缺少中文字体；设置 COVER_FONT_PATH 指向中文字体文件')


@lru_cache(maxsize=8)
def font_face_index(path):
    if not str(path).lower().endswith('.ttc'):
        return 0
    from fontTools.ttLib import TTCollection
    collection = TTCollection(path, lazy=True)
    try:
        choices = []
        for index, face in enumerate(collection.fonts):
            names = [n.toUnicode() for n in face['name'].names if n.nameID in (1,2,4,6)]
            name = ' '.join(names)
            simplified = 'PingFang SC' in name or 'Noto Sans CJK SC' in name or 'Hiragino Sans GB' in name
            weight = 2 if 'Bold' in name else 1 if 'Semibold' in name or 'Medium' in name else 0
            choices.append((simplified, weight, -index))
        return -max(choices)[2]
    finally:
        collection.close()


def portrait_crop(size, face, ratio=320/584):
    """Include face + headroom without distorting or guessing a cutout mask."""
    w, h = size
    x, y, fw, fh = map(float, face)
    if min(fw, fh) <= 0 or x < 0 or y < 0 or x+fw > w or y+fh > h:
        raise ValueError('封面人脸边界无效')
    # The narrow panel can show shoulders and context, with explicit headroom.
    cw = min(w, max(fw*1.6, fh*1.65*ratio))
    ch = cw/ratio
    if ch > h:
        ch = h
        cw = ch*ratio
    left = max(0, min(x+fw/2-cw/2, w-cw))
    top = max(0, min(y-fh*.30, h-ch))
    rect = (round(left), round(top), round(left+cw), round(top+ch))
    if (rect[0] > x or rect[1] > max(0, y-fh*.15)
            or rect[2] < x+fw or rect[3] < y+fh):
        # A close-up cannot fit a tall crop. Keep its natural aspect inside
        # the designed panel instead of cropping the face or stretching it.
        rect = (max(0, int(x-fw*.3)), max(0, int(y-fh*.3)),
                min(w, int(x+fw*1.3+.5)), min(h, int(y+fh*1.3+.5)))
    return rect


def lift_shadows(image, face):
    """Tone-map only the portrait, after identity and native sharpness checks."""
    from PIL import ImageStat
    x,y,w,h = map(int,face)
    region = (x,y,x+w,y+h)
    def median(frame):
        return ImageStat.Stat(frame.crop(region).convert('L')).median[0]
    before = median(image)
    # Bound the lift to 28 levels in the midtones. Preserve black and white
    # and apply one monotonic curve to the whole photo, never a face mask.
    lift = min(28, max(0, 124-before))
    if lift:
        curve = [round(v + lift*4*v*(255-v)/(255*255)) for v in range(256)]
        image = image.point(curve*3)
    return image, dict(median_before=before, median_after=median(image), max_lift=lift)


def render(image, path, face, headline, speaker, font, font_index=None):
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    from presentation import cover_headline, cover_proof, FEED_WIDE_CROP
    from fontTools.ttLib import TTFont
    if font_index is None:
        font_index = font_face_index(font)
    with TTFont(font, fontNumber=font_index, lazy=True) as face_font:
        cmap = face_font.getBestCmap() or {}
        if any(ord(ch) not in cmap for ch in headline+speaker+'访谈摘录原声观点' if not ch.isspace()):
            raise ValueError('封面字体缺少文案字形，不能输出方框字')
    path = Path(path)
    crop = portrait_crop(image.size, face)
    image, tone = lift_shadows(image.convert('RGB'), face)
    canvas = Image.new('RGB', (1280, 720), '#101c2b')
    draw = ImageDraw.Draw(canvas)
    # A large side-by-side composition like the Oct 5/6 covers. The face core
    # stays in the wider feed crop, without turning both sides into empty bars.
    draw.rectangle((176, 62, 192, 94), fill='#efbd58')
    panel = (832, 68, 1152, 652)
    portrait = ImageOps.contain(image.convert('RGB').crop(crop), (320, 584), Image.Resampling.LANCZOS)
    portrait_xy = (panel[0]+(320-portrait.width)//2, panel[1]+(584-portrait.height)//2)
    label = ImageFont.truetype(font, 36, index=font_index)
    small = ImageFont.truetype(font, 24, index=font_index)
    title_font = ImageFont.truetype(font, 112, index=font_index)
    draw.text((208, 42), speaker, font=label, fill='#efbd58')
    draw.text((208, 94), '观点摘录', font=small, fill='#adbac9')
    lines = cover_headline(headline, speaker, max_lines=3, line_capacity=6)
    boxes = []
    for i, line in enumerate(lines):
        xy = (176, 190+i*140) if len(lines)==3 else (176, 252+i*148)
        box = draw.textbbox(xy, line, font=title_font)
        if box[2] > 848:
            raise ValueError('封面文案超出信息流安全区；不能缩成小字或覆盖人脸')
        boxes.append(box)
    draw.line((176, 640, 248, 640), fill='#efbd58', width=4)
    draw.text((176, 666), speaker+' · 原声观点',
              font=small, fill='#adbac9')
    x, y, fw, fh = face
    sx, sy = portrait.width/(crop[2]-crop[0]), portrait.height/(crop[3]-crop[1])
    mapped_face = [portrait_xy[0]+(x-crop[0])*sx, portrait_xy[1]+(y-crop[1])*sy,
                   portrait_xy[0]+(x+fw-crop[0])*sx, portrait_xy[1]+(y+fh-crop[1])*sy]
    # Fit the original portrait between measured headline ink and the
    # feed inset. Keep the full face and headline, never clip either.
    from presentation import FEED_SAFE_INSET
    right = FEED_WIDE_CROP[2]-FEED_SAFE_INSET
    left = max(b[2] for b in boxes)+8
    if mapped_face[2]>right or mapped_face[0]<left:
        panel = (max(panel[0],left),panel[1],right,panel[3])
        if panel[2]-panel[0]<240:
            raise ValueError('封面人像可用宽度不足')
        portrait = ImageOps.contain(image.crop(crop),(panel[2]-panel[0],584),Image.Resampling.LANCZOS)
        portrait_xy = (panel[0]+(panel[2]-panel[0]-portrait.width)//2, panel[1]+(584-portrait.height)//2)
        sx,sy = portrait.width/(crop[2]-crop[0]),portrait.height/(crop[3]-crop[1])
        mapped_face = [portrait_xy[0]+(x-crop[0])*sx,portrait_xy[1]+(y-crop[1])*sy,
                       portrait_xy[0]+(x+fw-crop[0])*sx,portrait_xy[1]+(y+fh-crop[1])*sy]
    # Keep headline ink above the portrait's background on the original layout.
    canvas.paste(portrait,portrait_xy)
    for i,line in enumerate(lines):
        xy = (176, 190+i*140) if len(lines)==3 else (176, 252+i*148)
        draw.text(xy,line,font=title_font,fill='#f5f5f1' if i==0 else '#efbd58')
    canvas.save(path, quality=95)
    if any(not (box[2] <= mapped_face[0] or box[0] >= mapped_face[2]
                    or box[3] <= mapped_face[1] or box[1] >= mapped_face[3]) for box in boxes):
        raise ValueError('封面标题不得遮挡完整人物脸部')
    proof = cover_proof(canvas, path, lines, 112, boxes, style='editorial', face_box=mapped_face,
                        feed_crop=FEED_WIDE_CROP)
    proof.update(design_version=3, portrait_tone=tone, portrait_panel=list(panel), source_crop=list(crop),
                 face_box=mapped_face, face_fully_visible=True, text_face_overlap=False,
                 sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    Path(str(path)+'.proof.json').write_text(json.dumps(proof, ensure_ascii=False, indent=2))
    return proof
