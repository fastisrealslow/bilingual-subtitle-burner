"""Field dialogue selection for normal rendering and isolated private previews."""

import contextlib
import functools
import json
import hashlib
from urllib.parse import urlsplit
import os
from pathlib import Path
import re
import subprocess
import tempfile

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import produce_cn as pc
from presentation import wrap_words

yellow = "#ffcf46"
ink = "#101c2b"


def pcm(path, start, duration):
    return np.frombuffer(
        subprocess.check_output(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-ss",
                str(start),
                "-i",
                str(path),
                "-t",
                str(duration),
                "-vn",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "-",
            ]
        ),
        dtype="<i2",
    ).astype(np.float32)


def geometry(w, h, rows, faces):
    port = h > w
    W, H = (720, 1280) if port else (1280, 720)
    y0 = max(
        [0] + [f[5] + 0.009 for f in rows if f[5] < 0.08 and (f[4] < 0.5 or f[2] < 0.7)]
    )
    if faces:
        y0 = min(
            y0,
            max(
                0,
                (min(z[1] for z in faces) - 0.13 * np.median([z[3] for z in faces]))
                / h,
            ),
        )
    subs = [f[3] for f in rows if f[3] > 0.72 and f[2] < 0.64 and len(f[0]) >= 5]
    if y0 > 0:
        y0 = min(y0 + 0.026, 0.11)
    y1 = float(np.percentile(subs, 10)) - 0.015 if len(subs) > 3 else 1
    archive = (
        not port
        and bool(subs)
        and any(
            re.search(r"20[0-9]{2}年", f[0]) and f[2] < 0.16 and f[3] < 0.18
            for f in rows
        )
    )
    if archive:
        return W, H, [w, int(y1 * h) // 2 * 2, 0, 0], True
    height = min((y1 - y0) * h, w * H / W)
    width = height * W / H
    cx = w * 0.5
    if faces:
        cx = (min(z[0] for z in faces) + max(z[0] + z[2] for z in faces)) / 2
    left = np.clip(cx - width / 2, 0, max(0, w - width))
    if not port and len(subs) > 3 and any(f[2] > 0.8 and f[3] > 0.6 for f in rows):
        left = min(left, 0.05 * w)
    crop = [int(v) // 2 * 2 for v in (width, height, left, y0 * h)]
    return W, H, crop, False


def render(x, D, geometry, font_path, brand_path):
    brand = Image.open(brand_path).convert("RGBA")
    brand = brand.crop(brand.getbbox())
    index = pc._sc_face_index(str(font_path)) if str(font_path).endswith(".ttc") else 0

    @functools.lru_cache(None)
    def ft(n):
        return ImageFont.truetype(str(font_path), n, index=index)

    W, H, crop, archive = geometry
    w, h, left, top = crop
    P = W < H
    dur = x["b"] - x["a"]
    out = D / "dialogue-preview.mp4"
    fps = 25

    vh = int(h * W / w) // 2 * 2 if archive else H
    vf = f"crop={w}:{h}:{left}:{top},scale={W}:{vh}:flags=lanczos,fps=25"
    if archive:
        vf += f",pad={W}:{H}:0:0:color=0x101c2b"
    with contextlib.ExitStack() as stack:
        dec = stack.enter_context(
            subprocess.Popen(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-threads",
                    "1",
                    "-ss",
                    str(x["a"]),
                    "-i",
                    x["src"],
                    "-t",
                    str(dur + 0.1),
                    "-vf",
                    vf,
                    "-pix_fmt",
                    "rgb24",
                    "-f",
                    "rawvideo",
                    "-",
                ],
                stdout=subprocess.PIPE,
            )
        )
        enc = stack.enter_context(
            subprocess.Popen(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-s",
                    f"{W}x{H}",
                    "-r",
                    "25",
                    "-i",
                    "pipe:0",
                    "-ss",
                    str(x["a"]),
                    "-t",
                    str(dur),
                    "-i",
                    x["src"],
                    "-map",
                    "0:v",
                    "-map",
                    "1:a:0",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "17",
                    "-pix_fmt",
                    "yuv420p",
                    "-threads",
                    "2",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-movflags",
                    "+faststart",
                    str(out),
                ],
                stdin=subprocess.PIPE,
            )
        )
        layer = Image.new("RGBA", (W, H))
        d = ImageDraw.Draw(layer)
        for y in range(H):
            level = (
                max(0, 1 - y / (387 if P else 137)) ** 1.45 * 0.84
                + max(0, 1 - (H - y) / (430 if P else 238)) ** 1.18 * 0.95
            )
            if level:
                d.line((0, y, W, y), fill=(3, 12, 24, int(level * 255)))

        def text(X, Y, s, size, color="white", anchor="lm", shadow=False):
            if shadow:
                d.text(
                    (X + 1, Y + 2), s, fill=(0, 0, 0, 128), font=ft(size), anchor=anchor
                )
            d.text((X, Y), s, font=ft(size), fill=color, anchor=anchor)

        # Channel mark, source context and series signature
        x0 = 32 if P else 40
        y0 = 58 if P else 46
        if archive:
            y0 = (vh + H) // 2
        d.rounded_rectangle((x0, y0 - 22, x0 + 164, y0 + 22), 10, fill=ink)
        for j, l in enumerate([10, 22, 14, 26, 12]):
            X = x0 + 15 + j * 6
            d.rounded_rectangle((X, y0 - l / 2, X + 3, y0 + l / 2), 2, fill=yellow)
        text(x0 + 54, y0 - 1, "现场对话", 24)
        logo = brand.resize(
            (
                158 if P else 174,
                round(brand.height * (158 if P else 174) / brand.width),
            ),
            Image.Resampling.LANCZOS,
        )
        brand_y = H - 53 if not P and not archive and left == 0 else y0
        layer.alpha_composite(logo, (W - x0 - logo.width, brand_y - logo.height // 2))
        if not archive:
            text(x0 + 181, y0 - 1, x["event"][:12], 21, "#fff4db", shadow=True)
        if P:
            text(x0, 160, x["title"], min(51, 650 // len(x["title"])), shadow=True)
            d.rounded_rectangle((x0, 215, x0 + 67, 220), 2, yellow)
        ybase = H - (198 if P else 91)
        if archive:
            ybase = y0

        @functools.lru_cache(None)
        def caption(role, s):
            nonlocal d
            row = Image.new("RGBA", (W, 196))
            d = ImageDraw.Draw(row)
            if not s:
                return row
            tag = {"问": "提问", "追": "追问", "答": "回应", "林": "林园"}[role]
            ac = role in ("答", "林")
            size = 45 if P else 49
            if archive:
                size = min(size, 730 // len(s.replace("*", "")))
            lines = wrap_words(s.replace("*", ""), 13 if P else 21)
            hit = s.split("*")[1] if "*" in s else ""
            if P:
                d.rounded_rectangle((34, 3, 117, 43), 8, fill=yellow if ac else "white")
                text(75, 22, tag, 25, ink, "mm")
                for j, ln in enumerate(lines):
                    text(34, 87 + j * 61, ln, size, shadow=True)
                    if hit and hit in ln:
                        text(
                            34 + round(ft(size).getlength(ln[: ln.index(hit)])),
                            87 + j * 61,
                            hit,
                            size,
                            yellow,
                        )
            else:
                if len(lines) > 1:
                    raise ValueError("字幕超长")
                ln = lines[0]
                pos = round((W - ft(size).getlength(ln) - 112) / 2)
                d.rounded_rectangle(
                    (pos, 75, pos + 85, 121), 8, fill=yellow if ac else "white"
                )
                text(pos + 43, 97, tag, 27, ink, "mm")
                text(pos + 108, 96, ln, size, shadow=True)
                if hit and hit in ln:
                    text(
                        pos + 108 + round(ft(size).getlength(ln[: ln.index(hit)])),
                        96,
                        hit,
                        size,
                        yellow,
                    )
            return row

        c = x["cues"]
        j = 0
        for _, role, txt in c:
            caption(role, txt)
        for k in range(round(dur * fps)):
            buf = dec.stdout.read(W * H * 3)
            if len(buf) != W * H * 3:
                raise ValueError("画面提前结束")
            im = Image.frombytes("RGB", (W, H), buf)
            im.paste(layer, (0, 0), layer)
            t = k / fps
            while j + 1 < len(c) and t >= c[j + 1][0]:
                j += 1
            at, role, s = c[j]
            row = caption(role, s)
            im.paste(row, (0, ybase - 98 + int(max(0, 1 - (t - at) * 7) ** 2 * 6)), row)
            line = ImageDraw.Draw(im)
            line.rectangle((0, H - 5, int(W * (k + 1) / (dur * fps)), H), fill=yellow)
            enc.stdin.write(im.tobytes())
        dec.stdout.read()
        dec.stdout.close()
        enc.stdin.close()
        if dec.wait() or enc.wait():
            raise ValueError("编码失败")
    a = pcm(x["src"], x["a"], dur)
    b = pcm(out, 0, dur)
    m = min(len(a), len(b))
    corr = float(np.corrcoef(a[:m], b[:m])[0, 1])
    if not corr > 0.96 or abs(len(a) - len(b)) >= 1600:
        raise ValueError("原声不匹配")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "1",
            "-i",
            str(out),
            "-f",
            "null",
            "-",
        ],
        check=True,
    )
    return dict(
        layout_review_only=True,
        preview=out.name,
        sha256=pc._file_sha256(out),
        canvas=[W, H],
        crop=crop,
        audio_correlation=corr,
    )


def select(cues, minimum=18):
    """Find a self-contained question with a substantive reply. Times are absolute."""
    options = []
    for i, c in enumerate(cues):
        if not re.search("您|请问|你觉得|你认为|你怎么看", c["text"]):
            continue
        # ASR often puts the final "您怎么看" in a cue of its own.
        while (
            i
            and not cues[i - 1]["text"].endswith(("。", "？", "！", "老师，"))
            and c["start"] - cues[i - 1]["start"] <= 9
        ):
            i -= 1
        a = cues[i]["start"]
        text = ""
        for j in range(i, len(cues)):
            row = cues[j]
            text += row["text"]
            d = row["end"] - a
            if d > 46 or re.search("下一个问题|谢谢大家|欢迎收看", text):
                break
            q, mark, answer = text.partition("？")
            if (
                not mark
                or len(q) > 65
                or not re.search("您|请问|你觉得|你认为|你怎么看", q)
            ):
                continue
            if re.search(r"[。？！].{0,28}(?:请问|您|期许|如何看待).{0,20}？", answer):
                break
            if d < max(18, minimum) or len(answer) < 28 or not text.endswith(("。", "！", "？")):
                continue
            if text.endswith("？") and not re.search(
                "有多大|是不是|对不对|是吧|对吧", text[-8:]
            ):
                continue
            title = q + "？" if len(q) <= 14 else "林园答现场提问"
            score = (
                int(q.startswith(("您", "你觉得", "请问"))),
                -max(0, answer.count("？") - 1),
                -abs(26 - d),
                -i,
            )
            options.append((score, i, j, title))
    if not options:
        raise ValueError("没有找到完整的连续问答")
    _, i, j, title = max(options)
    seq = []
    from presentation import word_spans
    import jieba.posseg as pos

    chars = []
    for c in cues[i : j + 1]:
        marks = c.get("caption_chars") or []
        if not marks or "".join(z[0] for z in marks) != c["text"]:
            raise ValueError("缺少逐字时间码")
        chars.extend(marks)
    raw = "".join(z[0] for z in chars)
    if len(raw) != len(chars):
        raise ValueError("逐字时间码不完整")
    if title == "林园答现场提问":
        import jieba.analyse

        question = raw.partition("？")[0]
        words = jieba.analyse.extract_tags(
            question, topK=6, allowPOS=("n", "nz", "ns", "vn", "v")
        )
        focus = [
            k
            for k in words
            if len(k) >= 2
            and k
            not in (
                "建议",
                "想法",
                "认为",
                "看待",
                "状态",
                "觉得",
                "怎样",
                "请问",
                "怎么",
                "进行",
                "一些",
                "什么",
                "问题",
                "时候",
                "就是",
                "可能",
                "对于",
                "这个",
                "那个",
            )
        ]
        if focus:
            title = "林园谈" + focus[0]
    replied = False
    for m in re.finditer("[^。？！]+[。？！]?", raw):
        sentence = m[0]
        ask = sentence.endswith("？") and (
            not replied or re.search("您|请问", sentence)
        )
        role = ("追" if replied else "问") if ask else "答"
        if not ask:
            replied = True
        lo = 0
        bounds = [b for _, b in word_spans(sentence)]
        while lo < len(sentence):
            hi = max(b for b in bounds if lo < b <= lo + 18)
            if hi < len(sentence):
                hi = max(
                    [
                        b
                        for b in bounds
                        if lo + 6 <= b <= hi and sentence[b - 1] in "，："
                    ]
                    or [hi]
                )
            phrase = sentence[lo:hi].strip("，。 ")
            t = float(chars[m.start() + lo][1]) - cues[i]["start"]
            lo = hi
            phrase = re.sub(
                r"(这个|那个|我们|你们|就是|我|你|他|她|是)\1+", r"\1", phrase
            )
            phrase = phrase.replace("那个这个", "")
            if not phrase:
                continue
            term = max(
                (
                    w
                    for w, f in pos.cut(phrase)
                    if f in ("n", "vn", "nz")
                    and 2 <= len(w) <= 5
                    and w not in ("东西", "这个", "时候", "问题", "什么")
                ),
                key=len,
                default="",
            )
            if term and len(phrase) >= 6:
                phrase = phrase.replace(term, "*" + term + "*", 1)
            seq.append([round(max(t, 0), 3), role, phrase])
    if any(y[0] < x[0] for x, y in zip(seq, seq[1:])) or not seq or seq[0][1] != "问":
        raise ValueError("问答时序不完整")
    if not any(z[1] == "答" for z in seq):
        raise ValueError("缺少回应")
    end = cues[j]["end"]
    if j + 1 < len(cues):
        end += min(0.8, max(0, cues[j + 1]["start"] - end) * 0.85)
    return dict(a=cues[i]["start"], b=end, cues=seq, title=title, lo=i, hi=j)


def measure(src, plan):
    cap = cv2.VideoCapture(str(src))
    try:
        w, h = int(cap.get(3)), int(cap.get(4))
        if min(w, h) < 320:
            raise ValueError("对话原片尺寸不足")
        detector = cv2.FaceDetectorYN.create(
            str(pc._local_face_models()[0]), "", (w, h), score_threshold=0.8
        )
        faces = []
        rows = []
        for t in np.linspace(plan["a"] + 0.25, plan["b"] - 0.25, 7):
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, im = cap.read()
            if not ok:
                raise ValueError("采样失败")
            found = detector.detect(im)[1]
            if found is not None:
                faces.extend(z[:4] for z in found if z[2] > 0.052 * w)
            for pts, text, conf in pc._ocr()(im)[0] or []:
                if float(conf) < 0.45:
                    continue
                x, y = np.array(pts).T
                rows.append(
                    [text, float(conf), min(x) / w, min(y) / h, max(x) / w, max(y) / h]
                )
        if not faces:
            raise ValueError("无法确认取景范围")
        return geometry(w, h, rows, faces)
    finally:
        cap.release()


def validate_history(history, origin):
    from publication_history import validate
    from publication_fingerprints import iter_published_parts
    import editorial_policy as editorial

    validate(history)
    if not isinstance(origin, str):
        raise ValueError("缺少原片地址")
    parsed = urlsplit(origin)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or "." not in parsed.hostname
        or parsed.port == 0
        or parsed.username is not None
        or any(c.isspace() for c in origin)
        or parsed.path in ("", "/")
        or (
            parsed.hostname in {"www.bilibili.com", "bilibili.com", "m.bilibili.com"}
            and not re.fullmatch(
                r"BV[A-Za-z0-9]{10}:p[1-9][0-9]*", editorial.source_key(origin)
            )
        )
    ):
        raise ValueError("缺少有效的原片地址 SOURCE_ORIGIN_URL")
    for info in history["published"].values():
        if (
            not isinstance(info, dict)
            or not isinstance(info.get("parts", []), list)
            or any(not isinstance(p, dict) for p in info.get("parts", []))
        ):
            raise ValueError("发布历史格式错误")
    for _, part in iter_published_parts(history):
        fp = part["fingerprints"]
        if (
            re.fullmatch(r"BV[A-Za-z0-9]{10}", str(part["bvid"]))
            and isinstance(fp, dict)
            and any(
                isinstance(fp.get(k), list)
                and fp[k]
                and all(re.fullmatch("[0-9a-f]{16}", str(v)) for v in fp[k])
                for k in ("transcript_ngrams", "transcript_simhash")
            )
        ):
            return
    raise ValueError("发布历史缺少可查重的发布回执和转写指纹")


def validate_evidence(src, report, origin):
    import editorial_policy as editorial

    if re.fullmatch(r"BV[A-Za-z0-9]{10}", Path(src).stem) and not editorial.source_key(
        origin
    ).startswith(Path(src).stem + ":p"):
        raise ValueError("素材文件编号与原片地址不符")
    identity = report.get("visual_identity")
    resolution = report.get("resolution") or {}
    if (
        report.get("passed") is not True
        or report.get("speaker") != "林园"
        or report.get("quality_gate_version") != pc.QUALITY_GATE_VERSION
        or report.get("source_sha256") != pc._file_sha256(src)
        or (
            report.get("source_url")
            and editorial.source_key(report["source_url"])
            != editorial.source_key(origin)
        )
        or not isinstance(identity, dict)
        or identity.get("version") != pc.VISUAL_GATE_VERSION
        or identity.get("speaker") != "林园"
        or not pc.identity_verdict_passes(identity, pc.VISUAL_SAMPLE_COUNT)
        or report.get("clean_filter_verified") is not True
        or report.get("has_existing_subtitles") is not False
        or report.get("clean_strategy")
        not in {"direct", "delogo", "crop", "crop_delogo", "audio_card"}
        or (
            report["clean_strategy"] not in {"direct", "audio_card"}
            and not report.get("clean_video_filter")
        )
        or pc.video_size(src) != (resolution.get("width"), resolution.get("height"))
        or not report.get("duration_sec")
        or report["duration_sec"] != round(float(pc.probe(src, "format=duration")), 2)
    ):
        raise ValueError("素材与质检报告不符或缺少核验证据")


def preview(src, report, cues, occasion, output, history, origin):
    """Use only the private source report. Never construct a production delivery."""
    import editorial_policy as editorial

    validate_history(history, origin)
    validate_evidence(src, report, origin)
    x = select(cues)
    check = dict(
        source_sha256=report["source_sha256"], segments=[dict(start=x["a"], end=x["b"])]
    )
    error = (
        editorial.source_version_error(check, origin, history)
        or editorial.source_reuse_error(check, origin, history)
        or pc.published_transcript_error(
            cues, [dict(start=x["lo"], end=x["hi"])], history
        )
    )
    if error:
        raise ValueError(error)
    x.update(src=str(src), event=occasion or "访谈节选")
    path = next(
        (
            p
            for p in (
                os.getenv("AUDIO_CARD_FONT_FILE"),
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
            )
            if p and Path(p).is_file()
        ),
        None,
    )
    if not path:
        raise ValueError("缺少中文字体")
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        tmp = Path(tmp)
        info = render(x, tmp, measure(src, x), path, pc.brand_watermark_path())
        info.update(
            column="field-dialogue-v1",
            source_sha256=report["source_sha256"],
            start=x["a"],
            end=x["b"],
            roles="question-pattern-only",
            title=x["title"],
            captions=x["cues"],
            publishable=False,
            source_key=editorial.source_key(origin),
            source_strategy=report["clean_strategy"],
            final_clean_verified=False,
            history_batches=len(history["published"]),
            history_sha256=hashlib.sha256(
                json.dumps(history, sort_keys=True).encode()
            ).hexdigest(),
            report_sha256=hashlib.sha256(
                json.dumps(report, sort_keys=True).encode()
            ).hexdigest(),
        )
        (tmp / "review.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.rename(output / "review")
    return info


def production_picks(src, report, cues, picks, history, origin):
    """One independent complete exchange. Never publish the preview renderer."""
    import editorial_policy as policy
    from source_selection import boundary_error
    if urlsplit(origin).hostname in ('github.com','objects.githubusercontent.com'):
        raise ValueError('Original source URL required')
    validate_history(history, origin)
    validate_evidence(src, report, origin)
    x = select(cues, minimum=policy.MIN_SECONDS)
    a,b=x['lo'],x['hi']
    answer=next(t for t,role,_ in x['cues'] if role=='答')
    if not 0 < answer < cues[b]['end']-cues[a]['start']:
        raise ValueError('Question boundary missing')
    # Preserve longer approved answers and their surrounding context.
    same=next((p for p in picks if p.get('selection_method')=='source_question_answer_v2'
               and p['start']<=a and p['end']>=b
               and cues[a]['start']-cues[p['start']]['start']<=9
               and not any('？' in r['text'] for r in cues[p['start']:a])),None)
    if same:
        answer=round(answer+cues[a]['start']-cues[same['start']]['start'],3)
        a,b=same['start'],same['end']
    elif any(p['start']<=b and p['end']>=a for p in picks):
        return picks
    begin,end=cues[a]['start'],cues[b]['end']
    check=dict(source_sha256=report['source_sha256'],segments=[dict(start=begin,end=end)])
    part=dict(start=a,end=b)
    error=(boundary_error(cues,part)
           or policy.transcript_integrity_error(''.join(c['text'] for c in cues[a:b+1]))
           or policy.source_version_error(check,origin,history)
           or policy.source_reuse_error(check,origin,history)
           or pc.published_transcript_error(cues,[part],history))
    if error:raise ValueError(error)
    candidate=dict(same or dict(**part,score=7,selection_method='source_question_answer_v2',
                                 reason='现场对话，保留原始提问与连续回答'))
    candidate['field_dialogue']=dict(version=1,answer_sec=answer,source_sha256=report['source_sha256'])
    return [candidate if p is same else p for p in picks] if same else [*picks,candidate]


def accent_question(path, proof):
    """Tint only complete question captions, preserving every character and timestamp."""
    end=float(proof['answer_sec'])
    lines=Path(path).read_text(encoding='utf-8-sig').splitlines(keepends=True)
    tinted = False
    for i,line in enumerate(lines):
        if not line.startswith('Dialogue:'):continue
        h,m,s=line.split(',',3)[2].split(':')
        if int(h)*3600+int(m)*60+float(s)<=end+0.04:
            if ',,{' not in line or '}' not in line:
                return False
            lines[i]=line.replace('}',r'\1c&H46CFFF&}',1)
            tinted = True
    if tinted:
        Path(path).write_text(''.join(lines),encoding='utf-8-sig')
    return tinted


def _story_question(cues, pick, source_sha256):
    """Recognize one intact opening turn without selecting or shortening anything."""
    from publishing_experiment import VERSION, digest
    from source_selection import boundary_error, question_unit, sentence_units, STOP
    from speaker_attribution import named_handoffs

    story = pick.get('story_selection') or {}
    if (pick.get('selection_method') != 'source_question_answer_v2'
            or story.get('version') != VERSION or story.get('kind') not in ('company_case', 'personal_story')
            or not re.fullmatch('[a-f0-9]{64}', source_sha256 or '')
            or not 0 <= pick['start'] < pick['end'] < len(cues) or boundary_error(cues, pick)):
        return
    rows = cues[pick['start']:pick['end'] + 1]
    units = sentence_units(rows)
    if len(units) < 2 or units[-1]['end'] != len(rows) - 1:
        return
    from dialogue_policy import followup
    question = units[0]['text']
    split = 1
    while split < len(units) - 1:
        extra = units[split]['text']
        if (not re.fullmatch(r'[^。！？!?]{2,40}[？?]', extra) or not followup(extra)
                or rows[units[split]['start']]['start'] - rows[units[split-1]['end']]['end'] > 1.5):
            break
        split += 1
    # No intra-cue split, reported speech, guest self-question or later handoff.
    if (not re.fullmatch(r'[^。！？!?]{3,140}[？?]', question) or not question_unit(question)
            or re.search(r'别人问|有人问|问我|我说|自问|[“”「」]', question)
            or any(t['cue'] > units[split-1]['end'] or not t['target']
                   for t in named_handoffs([r['text'] for r in rows]))):
        return
    question = ''.join(u['text'] for u in units[:split])
    answer = ''.join(u['text'] for u in units[split:])
    text = question + answer
    if (digest(text) != story['transcript_sha256'] or not story['subject_quote']
            or story['subject_quote'] not in question or len(answer) < 28
            or not re.search('我', answer[:48]) or not STOP.search(answer)
            or any(question_unit(u['text']) for u in units[split:])
            or re.search('[？?]', re.sub(r'(?:是吧|对吧|对不对)[？?]', '', answer))
            or story['event_quote'] == story['detail_quote']
            or any(not story[k] or answer.count(story[k]) != 1 for k in ('event_quote', 'detail_quote'))):
        return
    first = units[split]['start']
    # Only use original aligned speech, never character-count interpolation.
    for row in rows[:first + 1]:
        marks = row['caption_chars']
        if not marks or ''.join(x[0] for x in marks) != row['text']:
            return
        previous = row['start'] - .04
        for _, start, end in marks:
            if not previous <= start <= end <= row['end'] + .04:
                return
            previous = end
    at = rows[first]['caption_chars'][0][1]
    if not rows[first - 1]['end'] <= at or not rows[first]['start'] <= at < rows[first]['end']:
        return
    offset = round(float(at - rows[0]['start']), 3)
    if not 1 <= offset <= rows[-1]['end'] - rows[0]['start'] - 5:
        return
    return question, dict(version=1, answer_sec=offset, source_sha256=source_sha256)


def accent_story(cues, pick, path, source_sha256):
    """A mixed question/answer screen or missing evidence keeps the original story."""
    from caption_readability import display_payload_text
    from landscape import read_captions

    try:
        found = _story_question(cues, pick, source_sha256)
        if not found:
            return
        question, proof = found
        captions = read_captions(Path(path).parent, [Path(path).name])
        prefix = [r for r in captions if r['end_sec'] <= proof['answer_sec'] + .04]
        if (not prefix or len(prefix) == len(captions)
                or display_payload_text(''.join(r['zh'] for r in prefix)) != display_payload_text(question)):
            return
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return
    if accent_question(path, proof):
        return proof
