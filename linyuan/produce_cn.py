#!/usr/bin/env python3
"""出片:任意中文视频 → 3 分钟双语字幕短片。

和 bilingual-subtitle-burner 的 produce.py 的关系
------------------------------------------------
produce.py 是给**英文片源**设计的(direction 写死 en2zh、srt_lang 写死 en),
且依赖仓库里另外 5 个本地缺失的模块。这里不改它,而是针对中文源单独实现,
复用同一套思路:转写 → 挑金句 → 翻译 → 烧字幕 → 拼接。

针对中文股东会素材做的三处专门处理(produce.py 都没有):
  1. CPU 离线 SenseVoice + 原始 token 时间戳重新组句
  2. 保守的专名纠错；不把有歧义的普通词扩写成药名
  3. loudnorm 响度标准化 -- 观众席手机录音普遍 -36dB,不处理根本听不见

用法:
    python3 produce_cn.py --source videos/xx.mp4 --slug xx --speaker 林园
    python3 produce_cn.py --source xx.mp4 --slug xx --dry-run   # 只挑金句不出片
"""
import argparse
import base64
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).parent
LLM_CACHE_DIR = None
# Also support importlib loaders used by the CPU ASR regression gate.
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import editorial_policy as editorial
import text_runtime
from presentation import VIDEO_BRAND_SCALE
PRESENTATION_RULES_VERSION = 4
# 中文生产只允许本地 CPU 识别；不自动回退识别 API 或 large-v3。
# legacy Whisper 函数保留供历史代码读取，不进入本生产入口。
WHISPER = os.environ.get("WHISPER_MODEL") or "/home/node/.cache/whisper/large-v3"
ASR_PIPELINE_VERSION = 6
ASR_CHUNK_SEC = 30.0
ASR_OVERLAP_SEC = 3.0
ASR_CPU_THREADS = max(1, min(4, int(os.environ.get("ASR_CPU_THREADS", "2"))))
ASR_BACKEND = os.environ.get("ASR_BACKEND") or "sensevoice"
# SenseVoice-Small 模型目录（model.int8.onnx + tokens.txt）
SENSEVOICE_DIR = os.environ.get("SENSEVOICE_MODEL_DIR") or "/tmp/sv_onnx"
# Fun-ASR-Nano 模型目录（int8 三件套 + tokenizer 目录，弃用仅保留）
FUNASR_DIR = os.environ.get("FUNASR_MODEL_DIR") or "/tmp/funasr_llm"
FUNASR_LANG = os.environ.get("FUNASR_LANG") or "zh"

SF_URL = "https://api.siliconflow.cn/v1/chat/completions"
VISION_MODEL = os.environ.get("VISION_MODEL") or "Qwen/Qwen3-VL-8B-Instruct"
TEXT_BACKEND = (os.environ.get("TEXT_BACKEND") or "local").strip().lower()
# Workflow inputs use text_runtime.resolve_model. Allow explicit local lab tags too.
LOCAL_LLM_MODEL = text_runtime.local_model(os.environ.get("LOCAL_LLM_MODEL"))
LOCAL_LLM_URL = (os.environ.get("LOCAL_LLM_URL") or
                 (text_runtime.QWEN4_URL if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL
                  else "http://127.0.0.1:11434/api/chat")).strip()
LOCAL_LLM_DIGEST = text_runtime.normalize_digest(os.environ.get("LOCAL_LLM_DIGEST")) if TEXT_BACKEND == 'local' else None
LOCAL_FACE_MODEL_DIR = Path(os.environ.get("LOCAL_FACE_MODEL_DIR") or "/tmp/linyuan-face-models")
LOCAL_FACE_DETECTOR_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx")
LOCAL_FACE_RECOGNIZER_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_recognition_sface/face_recognition_sface_2021dec.onnx")
LOCAL_FACE_COSINE_THRESHOLD = float(os.environ.get("LOCAL_FACE_COSINE_THRESHOLD") or .363)

# 第一财经 2026-08-22《投资人说》官方节目封面。这里只作为机器人物比对的
# 参考图，不会进入成片或对外分发；可用环境变量替换为自有参考图 URL。
LINYUAN_REFERENCE_URL = os.environ.get("LINYUAN_REFERENCE_URL") or (
    "https://imgcdn.yicai.com/vms-new/2026/08/"
    "b6e325e8-6616-46ed-902e-2987008296f5.jpg"
)
VISUAL_GATE_VERSION = 3
VISUAL_SAMPLE_COUNT = 6
VISUAL_MIN_MATCHES = 2
VISUAL_MIN_MATCH_RATIO = 0.50
VISUAL_MIN_CONFIDENCE = 0.75
MIN_SHORT_EDGE = 480
SOURCE_MIN_DURATION = int(editorial.MIN_SECONDS)
SOURCE_MAX_DURATION = 7200
FINGERPRINT_VERSION = 1
QUALITY_GATE_VERSION = 13
VISUAL_STANDARD_VERSION = 3
COVER_STANDARD_VERSION = 4
# 对标「园园滚雪球」实际成片后的音频卡规格：它的静态人物卡/活动拼图均以
# 9:16 竖版上传，B站桌面播放器自行补黑边；移动端则直接占满屏幕。我们保留
# 这种有效的版式，但不复制对方插画或照片资产，改用自有的通用编辑卡视觉。

# 正式生产目标（2026-09-06 用户实审）：发布候选真人动态 >=70%，
# audio_card <=30%。明显持续黑区/错误取景仍由 V11 淘汰，不能放水。
LIVE_VIDEO_TARGET_RATIO = 0.70
AUDIO_CARD_MAX_RATIO = 0.30

AUDIO_CARD_WIDTH = 720
AUDIO_CARD_HEIGHT = 1280
AUDIO_CARD_TEMPLATE = "live_editorial_v4_readable"
AUDIO_CARD_TOPIC_MAX_CHARS = 42
AUDIO_CARD_DISCLAIMER = "个人观点 · 仅供交流 · 非投资建议"
ALLOW_AUDIO_CARD = os.environ.get("ALLOW_AUDIO_CARD", "1") != "0"
TITLE_ASR_BLACKLIST = ("手财", "一定折")
LIVE_REGION = {"x": 44, "y": 360, "width": 632, "height": 470}
SUBTITLE_REGION = {"x": 38, "y": 874, "width": 644, "height": 166}
SAFE_MARGIN = {"left": 38, "right": 38, "bottom": 64}

# 自有品牌水印：先清掉来源平台/搬运账号角标，再在同一次编码中叠加到右上角。
# 参数可通过环境变量微调；默认宽度18%，保持半透明及边距，提升移动端辨识度。
BRAND_WATERMARK = Path(os.environ.get("BRAND_WATERMARK") or
                       (BASE / "assets" / "yuanlai-snowball-watermark.png"))
COVER_BRAND_RATIO = float(os.environ.get("BRAND_WATERMARK_WIDTH_RATIO") or 0.18)
BRAND_WATERMARK_WIDTH_RATIO = min(0.25, max(0.08, float(
    os.environ.get("BRAND_WATERMARK_WIDTH_RATIO") or (0.18 * VIDEO_BRAND_SCALE))))
BRAND_WATERMARK_OPACITY = float(
    os.environ.get("BRAND_WATERMARK_OPACITY") or 0.68)
BRAND_WATERMARK_MARGIN_RATIO = float(
    os.environ.get("BRAND_WATERMARK_MARGIN_RATIO") or 0.02)

# 免费额度可用的模型,按质量排序;限流时逐个降级
MODELS = ["deepseek-ai/DeepSeek-V3", "Qwen/Qwen2.5-72B-Instruct", "Qwen/Qwen3-8B"]

TARGET_SEC = int(editorial.TARGET_SECONDS)  # 日常以2～3分钟完整观点为主
MIN_HIGHLIGHT_SCORE = 7   # 金句评分门槛：低于此分不出片（2026-09-02）


def automatic_only():
    """Exclude historical per-source editorial inputs from automatic acceptance."""
    value = os.environ.get('LINYUAN_AUTOMATIC_ONLY', 'false').lower()
    if value not in ('true', 'false'):
        raise ValueError('LINYUAN_AUTOMATIC_ONLY must be true or false')
    return value == 'true'


TARGET_SEC_MID = 420     # 中视频目标时长（7分钟话题片，2026-08-29 对标竞品中视频）
MAX_CHARS = 18            # 单条字幕上限（字数）
MAX_CUE_SEC = 6.0         # 单条字幕上限（秒）：ASR 不吐标点时兜底硬断（2026-09-01）
MAX_GAP_SEC = 1.0         # token 间静音超过此值就断句：ASR 稀疏时字幕会横跨大段静音
MAX_TOKEN_SEC = 1.0       # 单个 token 时长封顶：cue 的 end 取自「下一个 token 的 start」，
                          # ASR 稀疏时中间大段静音会被算进上一个字，导致「白」一个字占 22 秒
                          # （2026-09-01 用真实音频重跑 SenseVoice 实测）
# ASR 质量闸门：识别字数/音频秒数，低于此值判为「音频太差、识别大面积失败」，放弃出片。
# 2026-09-01 实测标定：正常片 2.1~8.1 字/秒（多数 4~5）；片仔癀现场收音那条仅 0.73 字/秒
# （450s 只转出 328 字，漏识约 70%，成片字幕全是「隔一牛」这类乱码）。阈值留足余量。
# ASR 质量闸门阈值（2026-09-01 用新代码在真实音频上重跑 SenseVoice 标定）：
#   茅台专访(正常)   条内语速 4.69 / 整段密度 4.39
#   同仁堂讲话(正常) 条内语速 3.73 / 整段密度 2.92
#   片仔癀现场(坏片) 条内语速 2.61 / 整段密度 1.03  ← 41% 时间完全没识别出内容
# 两个指标「同时」偏低才判废，避免「片头音乐长」这类正常片被单指标误杀。
ASR_MIN_SPEECH_RATE = float(os.environ.get("ASR_MIN_SPEECH_RATE") or 3.0)
ASR_MIN_DENSITY = float(os.environ.get("ASR_MIN_DENSITY") or 1.8)
MIN_CHARS = 6
BREAK = "，。！？；：、,.!?;"
# 语气词过滤:ASR 会把 "啊、嗯、呢、吧" 等单独识别为一帧
# 单帧语气词没有信息量,反而让字幕跳动
FILLER_WORDS = set("啊呀呐呢吧嘛哦噢哎唉哼嗯呃哈呵嘿")
# 最小帧间隔(秒):相邻字幕间距太小会闪烁
MIN_GAP = 0.3

# ASR 专名纠错表。现场录音对专有名词识别率很差,而这些词恰恰是内容的核心。
# 只放「读音接近且在本领域无歧义」的,避免误改。
GLOSSARY = {
    "老离化": "老龄化", "老民化": "老龄化",
    "大人堂": "达仁堂", "达人塔": "达仁堂", "大二代": "达仁堂",
    "白耀": "白药", "荷药": "中药", "核药": "中药",
    "片仔皇": "片仔癀", "片仔黄": "片仔癀",
    # ASR 音近错字（2026-08-29 用户反馈）：骨=股、0源/零源=林园
    "骨价": "股价", "骨票": "股票", "骨市": "股市",
    "0源": "林园", "零源": "林园", "0园": "林园", "零园": "林园",
    # 2026-09-04 用 14 份真实跨渠道片段横评捕到的稳定音近错。
    # 只收录在林园财经语境中几乎无歧义的词，不做泛化单字替换。
    "林元": "林园", "林源": "林园", "林远": "林园",
    "达人堂": "达仁堂",
    "高抛低息": "高抛低吸", "选骨": "选股", "骨子占的比例": "股票占的比例",
    "夕洋行业": "夕阳行业", "西洋行业": "夕阳行业",
    "划解这种风险": "化解这种风险", "复荷增长": "复合增长",
    "历史的地位被低估": "历史的低位被低估",
}


class VisualQualityError(RuntimeError):
    """人物或去水印质量不合格；宁可不出片，也不错误归因。"""


class VisualResponseFormatError(VisualQualityError):
    """The service answered, but its frame accounting was incomplete."""


class EditorialReviewUnavailable(VisualQualityError):
    """An ungrounded service response is not evidence against source footage."""


class LocalTextUnavailable(EditorialReviewUnavailable):
    """Local inference did not finish; do not reject or cache an empty selection."""
    retryable_service = True


class SelectionIncomplete(LocalTextUnavailable):
    """The editor did not assess the remaining candidates; not a source verdict."""


class PartProductionUnavailable(EditorialReviewUnavailable):
    """A production time limit is retryable, not evidence of bad source content."""


class CaptionPlanningUnavailable(EditorialReviewUnavailable):
    """Generated screen boundaries failed; the original footage is reusable."""


def text_budget(cloud_seconds):
    """CPU prompt evaluation needs its own bounded budget; no cloud fallback."""
    if TEXT_BACKEND == 'local':
        return min(600, max(cloud_seconds, float(os.environ.get('LOCAL_LLM_TIMEOUT_SEC', '600'))))
    return cloud_seconds


def title_inference_budget(prompt, full=False):
    """Full interviews keep all source text and get a bounded CPU prefill budget."""
    if TEXT_BACKEND!='local':return 240
    ordinary=text_budget(240)
    return min(1800,max(ordinary,len(prompt)*.1)) if full else ordinary


def load_key():
    env = BASE / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("SILICONFLOW_API_KEY="):
                return line.split("=", 1)[1].strip()
    return (os.environ.get("SILICONFLOW_API_KEY") or "").strip()


def _image_data_url(path):
    mime = "image/png" if str(path).lower().endswith(".png") else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(Path(path).read_bytes()).decode()


def _parse_json_object(text):
    """兼容模型偶尔返回 Markdown 围栏；只接受一个 JSON object。"""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(),
                  flags=re.I | re.S)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("人物校验没有返回 JSON object")
    out = json.loads(m.group(0))
    if not isinstance(out, dict):
        raise ValueError("人物校验结果不是 object")
    return out


def identity_verdict_passes(verdict, frame_count):
    """多帧参考照比对的硬门槛。无法确认时按不通过处理。"""
    if not isinstance(verdict, dict) or frame_count <= 0:
        return False
    valid = set(range(1, frame_count + 1))

    def indices(name):
        value = verdict.get(name) or []
        if not isinstance(value, list):
            return set()
        return {x for x in value if isinstance(x, int) and x in valid}

    same = indices("same_person_frames")
    different = indices("different_person_frames") - same
    try:
        confidence = float(verdict.get("confidence", 0))
    except (TypeError, ValueError):
        return False
    decisive = len(same) + len(different)
    ratio = len(same) / decisive if decisive else 0.0
    need = min(VISUAL_MIN_MATCHES, frame_count)
    return (len(same) >= need and ratio >= VISUAL_MIN_MATCH_RATIO
            and confidence >= VISUAL_MIN_CONFIDENCE)


def identity_passing_window(verdict, frame_count, window_size=3):
    """Return a target-dense contiguous window that passes the unchanged gate."""
    if frame_count < window_size or not isinstance(verdict, dict):
        return []
    for start in range(1, frame_count - window_size + 2):
        stop = start + window_size
        local = dict(verdict)
        for field in ("same_person_frames", "different_person_frames",
                      "uncertain_frames"):
            local[field] = [index - start + 1
                            for index in verdict.get(field, [])
                            if isinstance(index, int) and start <= index < stop]
        if identity_verdict_passes(local, window_size):
            return list(range(start, stop))
    return []


def _retry_identity_vlm_in_chunks(reference, frames, speaker, api_key,
                                  chunk_size=3):
    """首轮多图判定失败时分组复核，避免 VLM 漏填后半组帧号。

    复核仍使用相同的参考照和硬门槛，只是把一次六帧拆成两次三帧；任何低置信
    结果都会拉低最终置信度，因此不会把真正的异人素材放行。
    """
    combined = {
        "same_person_frames": [],
        "different_person_frames": [],
        "uncertain_frames": [],
        "best_cover_frame": None,
        "confidence": 1.0,
        "watermark_texts": [],
        "reason": "",
    }
    reasons = []
    for start in range(0, len(frames), chunk_size):
        chunk = frames[start:start + chunk_size]
        try:
            verdict = _call_identity_vlm(reference, chunk, speaker, api_key)
        except VisualResponseFormatError:
            if len(chunk) == 1:
                raise
            verdict = _retry_identity_vlm_in_chunks(
                reference, chunk, speaker, api_key, chunk_size=1)
        valid = set(range(1, len(chunk) + 1))
        for key in ("same_person_frames", "different_person_frames",
                    "uncertain_frames"):
            values = verdict.get(key) or []
            if not isinstance(values, list):
                continue
            combined[key].extend(
                start + value for value in values
                if isinstance(value, int) and value in valid)
        best = verdict.get("best_cover_frame")
        if (combined["best_cover_frame"] is None and isinstance(best, int)
                and best in valid):
            combined["best_cover_frame"] = start + best
        try:
            combined["confidence"] = min(
                combined["confidence"], float(verdict.get("confidence", 0)))
        except (TypeError, ValueError):
            combined["confidence"] = 0.0
        marks = verdict.get("watermark_texts") or []
        if isinstance(marks, list):
            combined["watermark_texts"].extend(
                mark for mark in marks if isinstance(mark, str))
        if verdict.get("reason"):
            reasons.append(str(verdict["reason"]))
    combined["reason"] = "分组复核：" + "；".join(reasons)
    combined["watermark_texts"] = list(dict.fromkeys(
        combined["watermark_texts"]))
    return combined


def _download_speaker_reference(speaker, work):
    """取得人物参考图。林园流水线默认只允许有已配置参考图的人物。"""
    if speaker != "林园":
        raise VisualQualityError(f"没有为人物「{speaker}」配置参考图，无法安全核验")
    out = work / "speaker_reference.jpg"
    if out.exists() and out.stat().st_size > 10_000:
        return out
    req = urllib.request.Request(LINYUAN_REFERENCE_URL, headers={
        "User-Agent": "Mozilla/5.0 (compatible; linyuan-visual-gate/1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            data = r.read(3_000_001)
    except Exception as e:
        raise VisualQualityError(f"人物参考图下载失败：{e}") from e
    if not (10_000 <= len(data) <= 3_000_000):
        raise VisualQualityError(f"人物参考图大小异常：{len(data)} bytes")
    out.write_bytes(data)
    return out


def _sample_visual_frames(src, work, count=VISUAL_SAMPLE_COUNT,
                          prefix="identity", *, span=None):
    """均匀抽取整片多帧；片头片尾不取，避免节目包装和转场。"""
    try:
        duration = float(probe(src, "format=duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    if duration <= 0:
        raise VisualQualityError("无法取得视频时长，不能做人物核验")
    frames = []
    times = []
    for i in range(count):
        t = duration * (i + 1) / (count + 1)
        if span:
            t = span[0] + (span[1] - span[0]) * i / (count - 1)
        fp = work / f"{prefix}_{i + 1}.jpg"
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}",
             "-i", str(src), "-frames:v", "1", "-q:v", "2", str(fp)],
            capture_output=True)
        if r.returncode == 0 and fp.exists() and fp.stat().st_size > 1000:
            frames.append(fp)
            times.append(t)
    if len(frames) < min(3, count):
        raise VisualQualityError(f"人物核验抽帧不足：{len(frames)}/{count}")
    return frames, times


def identity_face_reference(reference):
    """Remove poster lettering and clothing as distractions in the reference only."""
    import cv2
    reference=Path(reference)
    frame=cv2.imread(str(reference))
    if frame is None:
        return reference
    faces=_cascade(cv2.data.haarcascades+'haarcascade_frontalface_default.xml').detectMultiScale(
        cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),1.1,4,minSize=(48,48))
    if not len(faces):
        return reference
    x,y,w,h=map(int,max(faces,key=lambda b:b[2]*b[3]))
    H,W=frame.shape[:2]
    x0,y0=max(0,int(x-w*.12)),max(0,int(y-h*.22))
    x1,y1=min(W,int(x+w*1.12)),min(H,int(y+h*1.10))
    out=reference.with_name(reference.stem+'-face-reference.jpg')
    if not cv2.imwrite(str(out),frame[y0:y1,x0:x1]):
        raise VisualQualityError('人物参考图无法提取清晰面部')
    return out


def _local_face_models():
    """Download OpenCV's ONNX face models once; inference is CPU-only."""
    LOCAL_FACE_MODEL_DIR.mkdir(parents=True,exist_ok=True)
    result=[]
    for name,url,min_bytes in (
        ('face_detection_yunet_2023mar.onnx',LOCAL_FACE_DETECTOR_URL,200_000),
        ('face_recognition_sface_2021dec.onnx',LOCAL_FACE_RECOGNIZER_URL,10_000_000)):
        path=LOCAL_FACE_MODEL_DIR/name
        if not path.exists() or path.stat().st_size<min_bytes:
            tmp=path.with_suffix('.part')
            req=urllib.request.Request(url,headers={'User-Agent':'linyuan-local-face/1.0'})
            try:
                with urllib.request.urlopen(req,timeout=180) as response, tmp.open('wb') as stream:
                    while True:
                        chunk=response.read(1024*1024)
                        if not chunk:break
                        stream.write(chunk)
                if tmp.stat().st_size<min_bytes:raise ValueError('模型文件不完整')
                tmp.replace(path)
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                raise VisualResponseFormatError('本地人物模型准备失败：'+str(exc)) from exc
        result.append(path)
    return result


def _local_identity_verdict(reference,frames,speaker, *, primary=False):
    """Compare every detected face with the authority portrait using CPU SFace."""
    import cv2
    detector_path,recognizer_path=_local_face_models()
    detector=cv2.FaceDetectorYN.create(str(detector_path),'',(320,320),score_threshold=.80,
                                       nms_threshold=.3,top_k=5000)
    recognizer=cv2.FaceRecognizerSF.create(str(recognizer_path),'')

    def features(path):
        image=cv2.imread(str(path))
        if image is None:return []
        h,w=image.shape[:2];detector.setInputSize((w,h))
        _ok,found=detector.detect(image)
        if found is None:return []
        rows=sorted(found,key=lambda x:float(x[2]*x[3]),reverse=True)
        if primary and path != reference and rows:
            # Do not count a small co-panelist or a background portrait.
            if len(rows)>1 and rows[1][2]*rows[1][3] >= .65*rows[0][2]*rows[0][3]:
                return []
            if min(rows[0][2:4]) < 48:
                return []
            rows=rows[:1]
        result=[]
        for face in rows:
            try:
                result.append(recognizer.feature(recognizer.alignCrop(image,face)))
            except cv2.error:
                continue
        return result

    refs=features(reference)
    if not refs:
        raise VisualResponseFormatError('本地人物核验无法从参考图提取人脸')
    reference_feature=refs[0]
    same=[];different=[];uncertain=[];scores={}
    for index,path in enumerate(frames,1):
        candidates=features(path)
        if not candidates:
            uncertain.append(index);continue
        score=max(float(recognizer.match(reference_feature,x,cv2.FaceRecognizerSF_FR_COSINE))
                  for x in candidates)
        scores[index]=round(score,4)
        (same if score>=(max(.45,LOCAL_FACE_COSINE_THRESHOLD) if primary else LOCAL_FACE_COSINE_THRESHOLD) else different).append(index)
    best=max(same,key=lambda i:scores[i]) if same else None
    decisive=[scores[i] for i in same]
    confidence=(min(.99,.75+max(0,(sum(decisive)/len(decisive)-LOCAL_FACE_COSINE_THRESHOLD))*1.5)
                if decisive else 0.0)
    return dict(same_person_frames=same,different_person_frames=different,
                uncertain_frames=uncertain,best_cover_frame=best,
                confidence=round(confidence,3),watermark_texts=[],
                confidence_scope='matched_frames_only',match_fraction=len(same)/max(1,len(frames)),
                reason=f'CPU SFace逐帧比对；匹配{len(same)}/{len(frames)}帧；confidence仅针对匹配帧，并非整段身份概率；阈值{max(.45,LOCAL_FACE_COSINE_THRESHOLD) if primary else LOCAL_FACE_COSINE_THRESHOLD}；分数{scores}',
                engine='opencv_yunet_sface_cpu')


def _call_identity_vlm(reference, frames, speaker, api_key):
    """把权威参考照和源片多帧一起交给 VLM 做目标人物在场核验。"""
    content = [
        {"type": "text", "text": f"参考图：已确认是目标人物【{speaker}】本人。"},
        {"type": "image_url", "image_url": {"url": _image_data_url(identity_face_reference(reference))}},
    ]
    for i, fp in enumerate(frames, 1):
        content.extend([
            {"type": "text", "text": f"待检视频帧 {i}"},
            {"type": "image_url", "image_url": {"url": _image_data_url(fp)}},
        ])
    content.append({
        "type": "text",
        "text": (
            "请严格比较脸部身份，不要根据视频标题、字幕、财经话题或‘谁在讲话’猜测。"
            "衣服、背景、拍摄年份或表情不同不能作为不同人的依据；只比较脸部特征。"
            f"任务是逐帧判断参考图中的{speaker}本人是否出现在画面任意位置。"
            "一帧可能同时出现主持人、嘉宾或多人：只要目标人物也在场，即归入"
            " same_person_frames，绝不能因为另一个人更大、更居中或正在说话而归入"
            " different_person_frames。只有清楚看到人脸、且能确认目标人物完全不在画面中，"
            "才归入 different_person_frames；遮挡、侧脸过小或看不清则归为 uncertain。"
            "同时记录屏幕叠加的外部账号/平台角标；无文字的彩色图形台标也须记录为[图形台标]，"
            "不要把真实场景里的字画、衣服文字或物品当叠加水印。"
            f"必须逐一分类全部 {len(frames)} 帧，三组索引合起来恰好是 1 到 {len(frames)}，不重不漏。"
            "看不清的帧放 uncertain_frames，不能省略；空组返回空数组。"
            "图表、字幕、空镜或没有可辨认人脸的帧也必须放入uncertain_frames，不能漏填这些帧。"
            "只返回一个JSON对象。字段说明（不是待复制的答案）："
            "reason：逐帧写出实际看见的依据；same_person_frames：确认目标在场的整数帧号数组；"
            "different_person_frames：确认目标不在场的整数帧号数组；"
            "uncertain_frames：确实无法确认的整数帧号数组；"
            "best_cover_frame：实际最清晰的已确认帧号，没有则null；"
            "confidence：根据实际比较给出0到1之间的数字；"
            "watermark_texts：实际看见的叠加水印文字数组。"
            "不得原样复述字段说明，不得把全部帧留空。"
        ),
    })
    messages=[{"role":"user","content":content}]
    last = None
    for attempt in range(3):
        raw_response=None
        try:
            payload=json.dumps({"model":VISION_MODEL,"messages":messages,
                "max_tokens":1200,"temperature":0.0,"stream":False}).encode()
            req=urllib.request.Request(SF_URL,data=payload,headers={
                "Authorization":f"Bearer {api_key}","Content-Type":"application/json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read().decode())
            raw_response=data["choices"][0]["message"]["content"]
            if frames and Path(frames[0]).exists():
                trace=Path(frames[0]).parent/'visual_response_attempts.jsonl'
                with trace.open('a',encoding='utf-8') as stream:
                    stream.write(json.dumps(dict(frame_count=len(frames),attempt=attempt+1,
                        response=raw_response),ensure_ascii=False)+'\n')
            verdict = _parse_json_object(raw_response)
            classified=[]
            for field in ('same_person_frames','different_person_frames','uncertain_frames'):
                values=verdict.get(field)
                if not isinstance(values,list) or any(type(x) is not int for x in values):
                    raise ValueError('人物核验未返回逐帧索引数组')
                classified.extend(values)
            if sorted(classified)!=list(range(1,len(frames)+1)):
                raise ValueError('人物核验遗漏或重复帧，不能把格式示例当作实际核验')
            return verdict
        except Exception as e:
            last = e
            if raw_response is not None and isinstance(e,(ValueError,TypeError,KeyError)):
                messages.extend([{"role":"assistant","content":raw_response},
                    {"role":"user","content":f"上次格式未通过：{e}。请重新逐一核验原图中编号1到{len(frames)}的所有帧，"
                     "每个编号必须且只能出现在一个组中。空数组不可代替遗漏的判断，不允许猜测；看不清放uncertain_frames。"
                     "只输出完整JSON，保留实际判断。"}])
            if attempt < 2:
                time.sleep(2 ** attempt)
    if isinstance(last, (ValueError, TypeError, KeyError)):
        raise VisualResponseFormatError(f"人物 VLM 校验不可用：{last}")
    raise VisualQualityError(f"人物 VLM 校验不可用：{last}")


def verify_source_identity(src, work, speaker, api_key):
    """在 ASR 前确认整片主角确实是指定人物，并返回可用封面帧时间。"""
    reference = _download_speaker_reference(speaker, work)
    frames, times = _sample_visual_frames(src, work)
    verdict = _local_identity_verdict(reference,frames,speaker)
    verified_window = list(range(1, len(frames) + 1)) \
        if identity_verdict_passes(verdict, len(frames)) else []
    initial_verdict = verdict
    if not verified_window:
        # A whole-program sample mixes host, audience and B-roll with the
        # target in normal interviews/keynotes. Scan more densely and accept
        # only when one contiguous three-frame window passes the exact same
        # identity threshold used everywhere else. Final candidates still go
        # through their independent six-frame gate below in the pipeline.
        scan_frames, scan_times = _sample_visual_frames(
            src, work, 18, "identity_scan")
        scan_verdict = _local_identity_verdict(reference, scan_frames, speaker)
        verified_window = identity_passing_window(
            scan_verdict, len(scan_frames), window_size=3)
        if verified_window:
            frames, times, verdict = scan_frames, scan_times, scan_verdict
    confirmed_span = None
    if (not verified_window and speaker == '林园' and len(scan_frames) == 18
            and len(set(scan_verdict.get('same_person_frames', []))) >= 2):
        from interview_identity import sustained_span, confirmed
        from source_picture_windows import sample
        try:
            duration = float(probe(src, 'format=duration'))
            if 60 <= duration <= 5400:
                rows = sample(src, reference, _local_face_models(),
                              LOCAL_FACE_COSINE_THRESHOLD, duration,
                              limit=min(2400, max(1000, int(duration/2))), seconds=110)
                span = sustained_span(rows)
                if span:
                    extra, stamps = _sample_visual_frames(
                        src, work, 6, 'identity_sustained', span=span)
                    check = _local_identity_verdict(reference, extra, speaker)
                    if confirmed(check, stamps, identity_verdict_passes):
                        frames, times, verdict = extra, stamps, check
                        verified_window = list(range(1, 7))
                        confirmed_span = dict(
                            start=span[0], end=span[1], verification_times=stamps,
                            initial=initial_verdict, scan=scan_verdict)
        except (OSError, ValueError, RuntimeError, VisualQualityError) as exc:
            print(f'[人物] 加密复核未完成：{type(exc).__name__}')
    if not verified_window:
        raise VisualQualityError(
            f"人物不一致或无法确认：{speaker}；"
            f"initial_same={initial_verdict.get('same_person_frames', [])}，"
            f"scan_same={scan_verdict.get('same_person_frames', [])}，"
            f"scan_different={scan_verdict.get('different_person_frames', [])}，"
            f"confidence={scan_verdict.get('confidence', 0)}，"
            f"reason={scan_verdict.get('reason', '')}")
    same = [i for i in verdict.get("same_person_frames", [])
            if isinstance(i, int) and 1 <= i <= len(times)]
    best = verdict.get("best_cover_frame")
    if best not in same:
        best = same[0]
    report = {
        "version": VISUAL_GATE_VERSION,
        "model": "opencv_yunet_sface_cpu",
        "speaker": speaker,
        "same_person_frames": same,
        "different_person_frames": verdict.get("different_person_frames", []),
        "verified_window_frames": verified_window,
        "confidence": verdict.get("confidence", 0),
        "reason": verdict.get("reason", ""),
        "watermark_texts": verdict.get("watermark_texts", []),
        "best_cover_time": round(times[best - 1], 2),
    }
    # Verdict indices refer to the surviving sample list, not the original
    # seek number. Bind the actual files even when an intermediate seek failed.
    from live_tracking import identity_sample_manifest
    report['reference_samples'] = identity_sample_manifest(frames, same)
    if confirmed_span:
        report["sustained_appearance"] = confirmed_span
    (work / "source_identity.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[人物] ✓ 多帧确认是{speaker}本人：{len(same)}/{len(frames)}，"
          f"置信度 {float(report['confidence']):.0%}")
    return report


def _check_qwen4():
    if (TEXT_BACKEND != 'local' or LOCAL_LLM_URL != text_runtime.QWEN4_URL
            or not re.fullmatch('[a-f0-9]{64}', LOCAL_LLM_DIGEST or '')):
        raise LocalTextUnavailable('Qwen4 需要已验证的本地权重摘要和固定回环服务地址')


_retry_weights_pending = False


def _confirm_retry_unloaded():
    """A failed clean-up must not allow two resident text models on a later clip."""
    global _retry_weights_pending
    if _retry_weights_pending:
        import http.client
        try:
            _unload_retry_model()
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, subprocess.SubprocessError) as exc:
            raise LocalTextUnavailable('未确认备用权重已释放，暂缓重新加载文本模型') from exc
        _retry_weights_pending = False


def _qwen4_server(action, timeout):
    """The job supervisor owns process identity, weight verification and readiness."""
    _check_qwen4()
    _confirm_retry_unloaded()
    if not os.environ.get('LOCAL_LLM_SERVER_DIR'):
        raise LocalTextUnavailable('缺少本次任务的 Qwen4 进程目录')
    try:
        subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] /
                       'scripts' / 'prepare_linyuan_text.py'), action],
                       env={**os.environ, 'LOCAL_LLM_MODEL': LOCAL_LLM_MODEL,
                            'LOCAL_LLM_DIGEST': LOCAL_LLM_DIGEST},
                       check=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise LocalTextUnavailable(f'Qwen4 本地服务 {action} 未完成') from exc


def _text_identity():
    if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL:
        _check_qwen4()
    if TEXT_BACKEND != 'local':
        return dict(backend=TEXT_BACKEND, model=MODELS)
    info = dict(backend='local', model=LOCAL_LLM_MODEL)
    if LOCAL_LLM_DIGEST:
        info['model_digest'] = LOCAL_LLM_DIGEST
    return info


def _text_cache(path):
    # Legacy arrays have no fields to check the model or weights on read.
    return path.with_name(path.stem + '.' + text_runtime.request_hash(_text_identity()) + path.suffix)


def llm(messages, api_key, temperature=0.3, max_tokens=2000, budget_sec=None,
        response_schema=None, read_cache=True):
    """Use the selected local CPU service; cloud requires explicit opt-in."""
    cache_dir = LLM_CACHE_DIR or BASE / ".llm_cache"
    cache_dir.mkdir(exist_ok=True)
    identity = _text_identity()
    request_key = dict(backend=identity['backend'], model=identity['model'], runtime_version=4,
                       m=messages, t=temperature, mt=max_tokens, schema=response_schema)
    # Keep the v4 seed and historical key when no weight digest is available.
    seed_key = text_runtime.request_hash(request_key)
    ckey = text_runtime.request_hash({**request_key, **identity}) if 'model_digest' in identity else seed_key
    cf = cache_dir / f"{ckey}.json"
    if read_cache and cf.exists():
        try:
            saved = json.loads(cf.read_text(encoding="utf-8"))
            if TEXT_BACKEND == 'local' and (
                    saved['model'] != LOCAL_LLM_MODEL or saved['backend'] != 'local'
                    or saved.get('model_digest') != LOCAL_LLM_DIGEST
                    or saved.get('think', False) is not text_runtime.THINK):
                raise ValueError('Cached CPU text model differs')
            out = saved["content"]
            print("[llm-cache] 命中,不发请求")
            return out
        except (ValueError, KeyError, OSError):
            print("[llm-cache] 缓存损坏,重新请求", file=sys.stderr)

    deadline = time.monotonic() + (budget_sec if budget_sec is not None else text_budget(120))
    if TEXT_BACKEND == 'local':
        if os.environ.get('TEXT_RUNTIME_UNAVAILABLE')=='true':
            raise LocalTextUnavailable('本地文本模型未就绪；原文规则路径可继续，需要模型的部分保留转写后重试')
        from urllib.parse import urlparse
        parsed=urlparse(LOCAL_LLM_URL)
        if parsed.scheme!='http' or parsed.hostname not in {'127.0.0.1','localhost','::1'}:
            raise RuntimeError('LOCAL_LLM_URL 只允许本机回环地址，防止误用收费接口')
        remaining=max(1,deadline-time.monotonic())
        started = time.monotonic()
        seed = int(seed_key[:8],16) & 0x7fffffff
        context = 'llama.cpp' if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL else 'ctx=16384'
        print(f'[local-llm] model={LOCAL_LLM_MODEL} chars={sum(len(m.get("content", "")) for m in messages)} budget={remaining:.0f}s {context}', flush=True)
        try:
            if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL:
                _qwen4_server('start', min(420, remaining))
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError('Qwen4 启动耗尽本次预算')
                data = text_runtime.qwen4_chat(messages, temperature, max_tokens, seed,
                                               response_schema, min(1800, left))
            else:
                payload=json.dumps({'model':LOCAL_LLM_MODEL,'messages':messages,'stream':False,
                                    'think':text_runtime.THINK,'format':response_schema or 'json','keep_alive':'24h',
                                    # Respect each caller's bounded output budget.
                                    # A shared 640-token cap truncated real editorial
                                    # reports long before their wall-clock deadline.
                                    'options':{'temperature':temperature,
                                               # Stable per request: transport retries do
                                               # not randomly change the editorial draft.
                                               # A corrected prompt gets a different seed.
                                               'seed':seed,
                                               'num_ctx':16384,
                                               'num_predict':max_tokens}}).encode()
                request=urllib.request.Request(LOCAL_LLM_URL,data=payload,
                    headers={'Content-Type':'application/json'})
                with urllib.request.urlopen(request,timeout=min(1800,remaining)) as response:
                    data=json.loads(response.read().decode())
            metrics={k:data.get(k) for k in ('prompt_eval_count','prompt_eval_duration',
                     'eval_count','eval_duration','load_duration','done_reason')}
            metrics['wall_seconds']=round(time.monotonic()-started,2)
            metrics['seed']=seed
            print('[local-llm] '+json.dumps(metrics), flush=True)
            if data.get('done_reason') == 'length':
                raise ValueError('本地模型输出达到长度上限，审核未完成')
            txt=str((data.get('message') or {}).get('content') or '').strip()
            if not txt:raise ValueError('本地模型返回空内容')
            txt=re.sub(r"<think>.*?</think>","",txt,flags=re.S).strip()
            if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL and not txt:
                raise ValueError('本地模型未提供正文')
            cf.write_text(json.dumps({**identity,'think':text_runtime.THINK,'content':txt},
                                     ensure_ascii=False),encoding='utf-8')
            return txt
        except Exception as exc:
            raise LocalTextUnavailable(
                f'本地文本推理未完成：{LOCAL_LLM_MODEL}，耗时{time.monotonic()-started:.1f}秒，'
                f'预算{remaining:.0f}秒，{type(exc).__name__}: {exc}；保留ASR并重试，不判素材不合格') from exc
    if TEXT_BACKEND != 'siliconflow':
        raise RuntimeError('TEXT_BACKEND 只能是 local；恢复收费云端须显式设为 siliconflow')
    if not api_key:
        raise RuntimeError('显式云端模式缺少 SILICONFLOW_API_KEY')
    last = None
    for model in MODELS:
        payload = json.dumps({
            "model": model, "messages": messages, "temperature": temperature,
            "max_tokens": max_tokens, "stream": False, "enable_thinking": False,
        }).encode()
        req = urllib.request.Request(
            SF_URL, data=payload,
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"})
        for attempt in range(3):
            remaining = deadline - time.monotonic() if deadline else 120
            if remaining <= 0:
                raise RuntimeError("LLM 调用超出本片时间预算")
            try:
                with urllib.request.urlopen(req, timeout=min(120, remaining)) as r:
                    d = json.loads(r.read().decode())
                txt = d["choices"][0]["message"]["content"]
                txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
                cf.write_text(json.dumps({"model": model, "content": txt},
                                         ensure_ascii=False), encoding="utf-8")
                return txt
            except urllib.error.HTTPError as e:
                last = f"{model} HTTP {e.code}"
                if e.code in (400, 401, 402, 403):
                    break                      # 换模型也救不了,直接下一个
                time.sleep(2 * (attempt + 1))
            except Exception as e:
                last = f"{model} {type(e).__name__}"
                time.sleep(2 * (attempt + 1))
        print(f"[llm] {model} 不可用({last}),降级", file=sys.stderr)
    raise RuntimeError(f"全部模型不可用,最后错误:{last}")


def fix_terms(text):
    for wrong, right in GLOSSARY.items():
        text = text.replace(wrong, right)
    return text


def _llm_smooth_cues(cues, api_key=None):
    """Historical entry point: ASR text cleanup is now offline and lossless.

    A text-only model cannot verify spoken numbers, negations or names. Preserve
    decoded text instead of requesting an API rewrite and trusting similarity.
    """
    return [dict(c) for c in cues]


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


from prepare_asr_runtime import recognition_model
from audio_preprocessing import policy as audio_policy, matches as audio_matches, asr_args as audio_asr_args, render_prefix as audio_render_prefix
from asr_context import specification as asr_context_spec, matches as asr_context_matches


def _asr_cache_identity(src, work=None):
    if ASR_BACKEND == 'qwen3':
        source_sha = _sha256_file(src)
        context=asr_context_spec(source_sha=source_sha)['identity']
        explicit=os.environ.get('QWEN3_EVIDENCE_DIR')
        evidence = Path(explicit) if explicit else (Path(work)/'qwen_cpu' if work else None)
        reports = []
        if evidence is not None and evidence.is_dir():
            from qwen_asr_evidence import load_reports
            reports = load_reports(evidence)
        if not audio_matches(reports,audio_policy(source_sha)) or not asr_context_matches(reports,context):
            reports = []
        if reports:
            config = json.loads((BASE / 'asr_production_config.json').read_text())
            choice = {**config, **config.get('source_overrides', {}).get(source_sha, {})}
            revisions = choice.get('model_revisions') or {}
            for report in reports:
                alignment = report.get('alignment') or {}
                if (report.get('source_video_sha256') != source_sha
                        or report.get('device') != 'cpu'
                        or report.get('networking_during_inference') is not False
                        or report.get('model_id') != recognition_model(choice)
                        or report.get('model_revision') != revisions.get('asr')
                        or alignment.get('device') != 'cpu'
                        or alignment.get('networking_during_inference') is not False
                        or alignment.get('model_id') != 'Qwen/Qwen3-ForcedAligner-0.6B'
                        or alignment.get('model_revision') != revisions.get('aligner')):
                    raise ValueError('离线转写证据与当前母片或固定模型版本不匹配')
            files = sorted(evidence.rglob('aligned.json'))
            return dict(version=ASR_PIPELINE_VERSION, source_sha256=source_sha,
                backend='qwen3', chunk_sec=30, overlap_sec=3, threads=2,
                reviewed_corrections_sha256=_sha256_file(BASE/'reviewed_asr_corrections.py'),
                word_ownership_sha256=_sha256_file(BASE/'qwen_asr_evidence.py'),
                evidence_sha256=sorted(_sha256_file(path) for path in files),
                model_revisions=revisions,
                **({'recognition_context':context} if context else {}))
        paths=[Path(os.environ.get(name,'')) for name in ('QWEN3_ASR_DIR','QWEN3_ALIGNER_DIR')]
        if any(not p.is_dir() or not list(p.glob('*.safetensors')) for p in paths):
            raise ValueError('缺少已验证的CPU离线证据，且未下载Qwen识别或对齐权重')
        files=[f for p in paths for pattern in ('*.safetensors','*.json') for f in p.glob(pattern)]
        return dict(version=ASR_PIPELINE_VERSION,source_sha256=source_sha,
            backend='qwen3',chunk_sec=30,overlap_sec=3,threads=2,
            reviewed_corrections_sha256=_sha256_file(BASE/'reviewed_asr_corrections.py'),
            word_ownership_sha256=_sha256_file(BASE/'qwen_asr_evidence.py'),
            models={str(p.resolve()):_sha256_file(p) for p in files},
            **({'recognition_context':context} if context else {}))
    model_dir = Path(SENSEVOICE_DIR if ASR_BACKEND == "sensevoice" else FUNASR_DIR)
    model_files = sorted(model_dir.rglob("*.onnx")) + sorted(model_dir.rglob("tokens.txt"))
    return dict(version=ASR_PIPELINE_VERSION, source_sha256=_sha256_file(src),
                backend=ASR_BACKEND, chunk_sec=ASR_CHUNK_SEC, overlap_sec=ASR_OVERLAP_SEC,
                threads=ASR_CPU_THREADS, glossary=GLOSSARY,
                models={str(p.resolve()): _sha256_file(p) for p in model_files})


def _audio_duration(src):
    """音频时长（秒），ffprobe 取；失败返回 0。"""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(src)],
                           capture_output=True, text=True, timeout=60)
        return float((r.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def transcribe(src, work, api_key=None):
    """Offline CPU ASR with source/model/config-bound cache and quality gates."""
    if ASR_BACKEND not in ("sensevoice", "funasr", "qwen3"):
        raise ValueError(f"中文生产不支持 ASR_BACKEND={ASR_BACKEND!r}；只允许已验证的 CPU 离线后端")
    src, work = Path(src), Path(work)
    work.mkdir(parents=True, exist_ok=True)
    cache, provenance = work / "cues_raw.json", work / "asr_cache.json"
    identity = _asr_cache_identity(src,work)
    if automatic_only():identity['automatic_only']=True
    selected_audio=audio_policy(identity['source_sha256'])
    if selected_audio!='ffmpeg-mono-v1':identity['audio_preprocessing']=selected_audio
    meta={}
    if cache.exists() and provenance.exists():
        try:
            meta = json.loads(provenance.read_text(encoding="utf-8"))
            if meta.get("identity") == identity and meta.get("cues_sha256") == _sha256_file(cache):
                cues = json.loads(cache.read_text(encoding="utf-8"))
                _asr_quality_gate(cues, _audio_duration(src))
                print("[asr] 命中经过来源、模型及配置校验的离线缓存")
                return cues
        except (ValueError, OSError, TypeError, KeyError):
            pass
    # Old cache files have no provenance; do not silently trust a previous model
    # or reuse PCM extracted from a different video at the same work directory.
    stale = set()
    for pattern in ("cues_raw.json", "asr_tokens.json", "asr_raw_chunks.json",
                    "highlights*.json", "copywrite*.json", "translation.json",
                    "chunks_dedup.json", "semantic*.json", "editorial_review*.json", "qwen_cpu"):
        if pattern=='qwen_cpu' and identity.get('evidence_sha256'):
            continue  # Immutable source/model-bound alignment is not a cue cache.
        if (pattern in ('highlights*.json','copywrite*.json')
                and meta.get('identity',{}).get('source_sha256')==identity['source_sha256']):
            continue  # Both caches independently bind the regenerated transcript.
        stale.update(work.glob(pattern))
    if stale:
        archive = work / "asr_stale" / str(time.time_ns())
        archive.mkdir(parents=True)
        for path in stale:
            path.replace(archive / path.name)
    provenance.unlink(missing_ok=True)
    wav = work / "audio_16k.wav"
    if wav.resolve() != src.resolve():
        wav.unlink(missing_ok=True)
    if ASR_BACKEND == "sensevoice":
        cues = _transcribe_sensevoice(src, work)
    elif ASR_BACKEND == 'qwen3':
        cues = _transcribe_qwen_cpu(src,work)
    else:
        cues = _transcribe_funasr(src, work)
    _asr_quality_gate(cues, _audio_duration(src))
    cache.write_text(json.dumps(cues, ensure_ascii=False, indent=1), encoding="utf-8")
    if ASR_BACKEND=='qwen3':identity=_asr_cache_identity(src,work)
    if automatic_only():identity['automatic_only']=True
    if selected_audio!='ffmpeg-mono-v1':identity['audio_preprocessing']=selected_audio
    tmp = provenance.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(identity=identity, cues_sha256=_sha256_file(cache)),
                              ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(provenance)
    return cues


def release_local_text_weights_for_asr(model_id):
    # Actual 1.7B float32 trial peaked near 13 GiB. Free the existing 9B
    # text weights during fresh recognition; its next call reloads unchanged.
    if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL:
        # Even a small fresh ASR run needs room on a 16 GB CPU host.
        # The first uncached text request will ask the supervisor to restart.
        if os.environ.get('LOCAL_LLM_SERVER_DIR'):
            _qwen4_server('stop', 60)
        return
    if model_id=='Qwen/Qwen3-ASR-0.6B' or TEXT_BACKEND!='local':return
    cli=shutil.which('ollama')
    if cli:
        subprocess.run([cli,'stop',LOCAL_LLM_MODEL],check=True,timeout=30,
                       stdout=subprocess.DEVNULL)
        print('[离线识别] 已释放本地文本模型权重；文案调用按原配置自动恢复',flush=True)


def _transcribe_qwen_cpu(src,work):
    """Explicit CPU backend; no ASR API or automatic model fallback."""
    import wave
    from qwen_asr_evidence import validated_words,load_reports,punctuated_words,ownership_ranges,WORD_OWNERSHIP_VERSION
    from reviewed_asr_corrections import apply_reviewed_corrections
    video_sha=_sha256_file(src)
    selected_audio=audio_policy(video_sha)
    wav=work/'audio_16k.wav'
    if wav.resolve()!=src.resolve():
        subprocess.run(['ffmpeg','-y','-v','error','-i',str(src),'-vn','-ar','16000',
            *audio_asr_args(selected_audio),'-c:a','pcm_s16le',str(wav)],check=True,timeout=600)
    with wave.open(str(wav)) as stream:
        duration=stream.getnframes()/stream.getframerate()
        pcm_sha=hashlib.sha256(stream.readframes(stream.getnframes())).hexdigest()
    from audio_preprocessing import clock_proof
    clock=clock_proof(src,duration,selected_audio)
    clock.update(source_sha256=video_sha,pcm_sha256=pcm_sha)
    (work/'audio_clock.json').write_text(json.dumps(clock,ensure_ascii=False,indent=2))
    video_sha=_sha256_file(src)
    config=json.loads((BASE/'asr_production_config.json').read_text())
    choice={**config,**config.get('source_overrides',{}).get(video_sha,{})}
    evidence=Path(os.environ.get('QWEN3_EVIDENCE_DIR') or work/'qwen_cpu')
    reports=load_reports(evidence)
    if not audio_matches(reports,selected_audio) or not asr_context_matches(reports,source_sha=video_sha):
        reports=[]
        evidence=work/'qwen_cpu'
        if evidence.exists():
            archive=work/'asr_stale'/str(time.time_ns())
            archive.mkdir(parents=True)
            evidence.replace(archive/'qwen_cpu')
    if not reports:
        release_local_text_weights_for_asr(recognition_model(choice))
        evidence.mkdir(parents=True,exist_ok=True)
        for mode,env in [('decode','QWEN3_ASR_DIR'),('align','QWEN3_ALIGNER_DIR')]:
            subprocess.run([sys.executable,str(BASE/'qwen_cpu_transcript.py'),mode,
                '--audio',str(wav),'--out',str(evidence),'--weights',os.environ[env],
                '--source-video-sha',video_sha,'--audio-preprocessing',selected_audio],check=True,
                env={**os.environ,'QWEN3_ASR_MODEL_ID':recognition_model(choice)},timeout=max(600,int(duration*4)))
        reports=load_reports(evidence)
    revisions=choice.get('model_revisions') or {}
    if any(r.get('model_revision')!=revisions.get('asr')
           or (r.get('alignment') or {}).get('model_revision')!=revisions.get('aligner')
           for r in reports):
        raise ValueError('离线转写缓存与当前识别/对齐权重版本不同')
    words=validated_words(reports,pcm_sha,video_sha,duration,
        model_id=recognition_model(choice))
    _,ownership_changes=ownership_ranges(sorted([c for r in reports for c in r['chunks']],key=lambda c:c['core_start']))
    (work/'asr_raw_chunks.json').write_text(json.dumps(reports,ensure_ascii=False,indent=1))
    tokens=[w['text'] for w in words];times=[w['start'] for w in words]
    (work/'asr_tokens.json').write_text(json.dumps(dict(tokens=tokens,timestamps=times,
        duration=duration,backend='qwen3',alignment='Qwen3-ForcedAligner-0.6B',
        word_ownership=dict(version=WORD_OWNERSHIP_VERSION,
            method='verified_overlap_context' if any(c.get('method') for c in ownership_changes)
                   else 'shared_pause_between_agreeing_overlap_contexts',
            changes=ownership_changes)),ensure_ascii=False))
    timed=punctuated_words(reports,words)
    corrected,changes=(timed,[]) if automatic_only() else apply_reviewed_corrections(timed,video_sha)
    (work/'asr_reviewed_corrections.json').write_text(json.dumps(changes,ensure_ascii=False,indent=2))
    return _merge_cues(_funasr_tokens_to_cues(
        [w['text'] for w in corrected],[w['start'] for w in corrected],0,duration,
        end_timestamps=[w['end'] for w in corrected]))


def _transcribe_whisper(src, work, api_key):
    """large-v3 + 词级时间戳,按标点和字数重新组句。"""
    from faster_whisper import WhisperModel
    cache = work / "cues_raw.json"

    print(f"[asr] 加载 {WHISPER}")
    model = WhisperModel(WHISPER, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        str(src), language="zh", word_timestamps=True, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400})

    words = []
    for seg in segments:
        if seg.words:
            words.extend(seg.words)
        print(f"  [{seg.start:7.1f}s] {seg.text.strip()[:46]}", flush=True)

    # 优先 LLM 断句（理解语义），失败/不可用回退规则断句
    cues = _llm_punctuate_and_cues(words, api_key, work)
    if cues is None:
        cues = _group_tokens_to_cues(words)

    cues = _merge_cues(cues)
    cache.write_text(json.dumps(cues, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[asr] {len(words)} 词 → {len(cues)} 条字幕")
    return cues


def _merge_cues(cues):
    """合并间距太小的帧(防止字幕闪烁);拼接时补分隔符避免文字粘连。
    关键约束：合并后长度不超过 MAX_CHARS+2，否则连续说话时硬切的长段
    会被合并回超长条，导致「一页十几行字幕」(2026-08-23 事故根因)。"""
    merged = []
    for c in cues:
        # 合并三重约束：间距近 + 合并后字数不超 + 合并后时长不超。
        # （2026-09-01 修复：原来只卡字数不卡时长，会把硬切开的 6s 条又粘成 12s 条）
        if merged and c["start"] - merged[-1]["end"] < MIN_GAP and \
           len(merged[-1]["text"]) + len(c["text"]) + 1 <= MAX_CHARS + 2 and \
           c["end"] - merged[-1]["start"] <= MAX_CUE_SEC:
            sep = "" if (not merged[-1]["text"] or merged[-1]["text"][-1] in BREAK) else "，"
            if 'caption_chars' in merged[-1] and 'caption_chars' in c:
                at=merged[-1]['end']
                merged[-1]['caption_chars'] += [(sep,at,at)] if sep else []
                merged[-1]['caption_chars'] += c['caption_chars']
            else:
                merged[-1].pop('caption_chars',None)
            merged[-1]["end"] = c["end"]
            merged[-1]["text"] += sep + c["text"]
        else:
            merged.append(dict(c))
    return [c for c in merged if c["text"]]


def _transcribe_funasr(src, work):
    """Fun-ASR-Nano LLM 版转写：自带分词+标点+每个 token 的时间戳。

    相对 whisper 的优势：
    1. 中文 CER ~4.55%（whisper ~20%），远更准。
    2. LLM 架构天然输出标点，省掉 LLM 加标点这一步。
    3. 支持热词（财经专名如「林园、片仔癀、茅台」）。
    4. 输出是语义分词（`茅台`/`都是`）非单字，断句不会切碎词。

    时间戳策略：sherpa-onnx 的 Fun-ASR-Nano 返回 tokens（含标点）+
    timestamps（每个 token 的开始时间，毫秒间隔均匀）。token[i] 的
    end 取 token[i+1] 的 start，末 token 取段尾。
    """
    import numpy as np
    import wave
    from sherpa_onnx import OfflineRecognizer
    cache = work / "cues_raw.json"

    # 1. 提取 16k 单声道 PCM（Fun-ASR-Nano 要求的输入格式）
    wav_path = work / "audio_16k.wav"
    if not wav_path.exists():
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
                        "-vn", "-ar", "16000", *audio_asr_args(audio_policy(_sha256_file(src))), "-c:a", "pcm_s16le",
                        str(wav_path)], check=True)
    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        samples = w.readframes(w.getnframes())
    audio = np.frombuffer(samples, dtype=np.int16).astype(np.float32) / 32768.0
    total_dur = len(audio) / sr
    print(f"[asr] 音频 {total_dur:.0f}s，Fun-ASR-Nano 转写")

    # 2. 加载模型（int8 三件套 + tokenizer）；llm 优先 max_token_1024（长 chunk），回退官方 512 版
    llm_path = f"{FUNASR_DIR}/llm_int8_max_token_1024/llm.int8.onnx"
    if not Path(llm_path).exists():
        llm_path = f"{FUNASR_DIR}/llm.int8.onnx"
    recognizer = OfflineRecognizer.from_funasr_nano(
        encoder_adaptor=f"{FUNASR_DIR}/encoder_adaptor.int8.onnx",
        llm=llm_path,
        embedding=f"{FUNASR_DIR}/embedding.int8.onnx",
        tokenizer=f"{FUNASR_DIR}/Qwen3-0.6B",
        num_threads=1, itn=True, temperature=0.7, max_new_tokens=150,
    )

    # 3. 分 chunk 转写（Fun-ASR-Nano 有 KV 上限，长音频需切段）
    #    temperature=0.7：批量实证死循环阈值——0.3/0.5 对含口吃/BGM 片段仍会死循环，
    #    0.7 死循环消失且专名识别尚可（>0.9 会把「林园」误识别成「李彦忠」）。
    #    max_new_tokens=150 是 20s 音频正常输出(~60 token)的 2.5 倍余量，死循环也早截断。
    #    末尾还有 _de_loop_text 截断 + _dedup_consecutive 去重兜底。
    #    overlap 缓冲：每段前后多转写 OVERLAP 秒，让跨边界的词被完整看到，
    #    但只输出核心区 [t, t+CHUNK_SEC] 的 cue（首尾 overlap 仅当上下文）。
    #    这样边界词（如「多得多」）在前一段能被完整识别输出，不会切成半词。
    #    CHUNK_SEC=20：兼容官方 512 KV 版（~20s=334 audio tokens < 512 上限）；
    #    若有 max_token_1024 版，20s 段更是绰绰有余。
    CHUNK_SEC = 20.0
    OVERLAP = 3.0
    cues = []
    t = 0.0
    while t < total_dur:
        seg_start = max(0.0, t - OVERLAP)
        seg_end = min(t + CHUNK_SEC + OVERLAP, total_dur)
        seg = audio[int(seg_start * sr):int(seg_end * sr)]
        stream = recognizer.create_stream()
        stream.accept_waveform(sr, seg)
        recognizer.decode_stream(stream)
        r = stream.result
        if r.tokens:
            seg_cues = _funasr_tokens_to_cues(
                list(r.tokens), list(r.timestamps), seg_start, seg_end - seg_start)
            for c in seg_cues:
                if t <= c["start"] < t + CHUNK_SEC:
                    cues.append(c)
        print(f"  [chunk {seg_start:6.0f}-{seg_end:6.0f}s] {len(r.tokens)} tokens", flush=True)
        t += CHUNK_SEC

    cues = _merge_cues(cues)
    # 去重 + 截断死循环：Fun-ASR-Nano 的 LLM 偶发死循环重复、ASR 重复识别，
    # 必须在这里清理（2026-08-27 实拍：B站二创字幕「两个两个…」整屏、
    # 「对吧？」×13 条）。顺序：先单条截死循环，再去相邻重复，最后纠错。
    for c in cues:
        c["text"] = _de_loop_text(c["text"])
    cues = _dedup_consecutive(cues)
    # 最后一道 GLOSSARY 专名纠错（Fun-ASR-Nano 对专名仍有盲区）
    for c in cues:
        c["text"] = fix_terms(c["text"])
    cache.write_text(json.dumps(cues, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[asr] {len(cues)} 条字幕")
    return cues


def _owned_sensevoice_tokens(chunks):
    """Assign timestamped tokens before grouping, so a cue crossing a chunk
    boundary cannot cause the following part of a sentence to disappear.
    Keep raw chunk hypotheses separately for auditable overlap disagreements.
    """
    tokens, timestamps = [], []
    for chunk in chunks:
        if len(chunk["tokens"]) != len(chunk["timestamps"]):
            raise ValueError("ASR token 与时间戳数量不一致，不能伪造时间轴")
        for token, relative in zip(chunk["tokens"], chunk["timestamps"]):
            absolute = chunk["offset"] + float(relative)
            if not (0 <= relative <= chunk["duration"]):
                raise ValueError("ASR token 时间戳超出音频片段")
            if chunk["core_start"] <= absolute < chunk["core_end"]:
                if timestamps and absolute < timestamps[-1]:
                    raise ValueError("ASR token 时间戳逆序")
                tokens.append(token)
                timestamps.append(absolute)
    return tokens, timestamps


def _transcribe_sensevoice(src, work, api_key=None):
    """CPU-only SenseVoice; retain raw hypotheses, never rewrite through an API."""
    import numpy as np
    import wave
    from sherpa_onnx import OfflineRecognizer
    wav_path = work / "audio_16k.wav"
    if not wav_path.exists():
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
                        "-vn", "-ar", "16000", *audio_asr_args(audio_policy(_sha256_file(src))), "-c:a", "pcm_s16le",
                        str(wav_path)], check=True, timeout=600)
    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        samples = w.readframes(w.getnframes())
    audio = np.frombuffer(samples, dtype=np.int16).astype(np.float32) / 32768.0
    total_dur = len(audio) / sr
    print(f"[asr] 音频 {total_dur:.0f}s，SenseVoice CPU 离线转写")
    recognizer = OfflineRecognizer.from_sense_voice(
        model=f"{SENSEVOICE_DIR}/model.int8.onnx", tokens=f"{SENSEVOICE_DIR}/tokens.txt",
        num_threads=ASR_CPU_THREADS, use_itn=True, provider="cpu")
    chunks, t = [], 0.0
    while t < total_dur:
        start = max(0.0, t - ASR_OVERLAP_SEC)
        end = min(t + ASR_CHUNK_SEC + ASR_OVERLAP_SEC, total_dur)
        stream = recognizer.create_stream()
        stream.accept_waveform(sr, audio[int(start * sr):int(end * sr)])
        recognizer.decode_stream(stream)
        r = stream.result
        chunks.append(dict(offset=start, duration=end-start, core_start=t,
            core_end=min(t+ASR_CHUNK_SEC, total_dur), text=r.text,
            tokens=list(r.tokens), timestamps=list(r.timestamps)))
        # Checkpoint every chunk; a later failure must not erase the evidence.
        (work / "asr_raw_chunks.json").write_text(
            json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  [chunk {start:6.0f}-{end:6.0f}s] {len(r.tokens)} tokens", flush=True)
        t += ASR_CHUNK_SEC
    tokens, timestamps = _owned_sensevoice_tokens(chunks)
    (work / "asr_tokens.json").write_text(json.dumps(dict(tokens=tokens,
        timestamps=timestamps, duration=total_dur), ensure_ascii=False), encoding="utf-8")
    cues = _funasr_tokens_to_cues(tokens, timestamps, 0.0, total_dur)
    cues = _merge_cues(cues)
    # Non-autoregressive decoding cannot enter an autoregressive loop. Real
    # hesitations and repeated statements must not be deleted by loop heuristics.
    for c in cues:
        c["text"] = fix_terms(c["text"])
    _asr_quality_gate(cues, total_dur)
    print(f"[asr] {len(cues)} 条字幕，原始 token 与识别结果已留存")
    return cues


class SparseRecognition(RuntimeError):
    """An audio/ASR failure, not evidence of an uneditable source."""


def sparse_recognition_report(slug,src,source_report,reason):
    context={k:source_report.get(k) for k in ('passed','source_sha256','duration_sec','resolution')}
    context['source_url']=os.environ.get('SOURCE_ORIGIN_URL','')
    diagnostic=dict(final_quality_approved=False)
    try:
        from audio_signal_probe import probe
        signal=probe(src)
        samples=signal['samples']
        # Do not choose a channel here. A measured cancellation merits a
        # separate source-bound ASR trial and the normal delivery checks.
        opposite=(signal['channels']==2 and len(samples)==3 and all(
            r.get('stereo_correlation') is not None and r['stereo_correlation']<-.95
            and r['mono_to_loudest_channel_ratio']<.15 and min(r['channel_rms'])>.001
            for r in samples))
        diagnostic.update(signal=signal,possible_stereo_cancellation=opposite)
        if opposite:reason+='；三处采样均疑似左右声道抵消，需单声道复核'
    except Exception as exc:
        diagnostic['unavailable']=type(exc).__name__
    return dict(slug=slug,accepted=0,accepted_finals=[],retryable=True,
        failure_stage='asr-density',source_context=context,selection_completed=False,
        rejected=[dict(stage='asr-density',error_type='SparseRecognition',
                       retryable=True,reason=reason)],audio_diagnostic=diagnostic)


def _asr_quality_gate(cues, audio_sec):
    """ASR 质量闸门：识别密度过低 → 放弃出片。

    2026-09-01：片仔癀股东大会现场收音（450s）只转出 328 字＝0.73 字/秒，
    成片字幕全是「隔一牛」「片仔大吃偏小比伊利」这类乱码，标题也跟着胡说。
    对照 8 条正常成片：2.1~8.1 字/秒（多数 4~5）。阈值 1.2 留足余量。
    """
    chars = sum(len(c["text"]) for c in cues)
    inner = sum(max(0.0, c["end"] - c["start"]) for c in cues)
    rate = chars / inner if inner > 0 else 0          # 条内语速（主）
    density = chars / audio_sec if audio_sec > 0 else 0  # 整段密度（副）
    print(f"[质检] 条内语速 {rate:.2f} 字/秒（阈值 {ASR_MIN_SPEECH_RATE}）；"
          f"整段密度 {density:.2f} 字/秒（阈值 {ASR_MIN_DENSITY}）；"
          f"{chars} 字 / {len(cues)} 条 / 音频 {audio_sec:.0f}s")
    if not cues:
        raise SparseRecognition("ASR 质量不合格：没有识别出任何字幕，放弃出片")
    # #887 contained just three characters in 1421 seconds. Tiny aligned
    # intervals inflated the inner rate to 37.5 chars/s, bypassing the AND
    # condition below and incorrectly ending as a terminal selection failure.
    if audio_sec>=60 and (density<.15 or inner/audio_sec<.01):
        raise SparseRecognition("ASR 识别异常：长音频仅有极少有效字幕；保留原始音频和转写供恢复，不能判为无合格选段")
    if rate < ASR_MIN_SPEECH_RATE and density < ASR_MIN_DENSITY:
        raise SparseRecognition(
            f"ASR 质量不合格：条内语速 {rate:.2f}（阈值 {ASR_MIN_SPEECH_RATE}）"
            f"且整段密度 {density:.2f}（阈值 {ASR_MIN_DENSITY}）双双偏低。"
            f"音频可能是现场嘈杂/口音重/削顶失真，字幕大概率是乱码，放弃出片")


def _funasr_tokens_to_cues(tokens, timestamps, offset, chunk_dur,
                           end_timestamps=None):
    """Fun-ASR-Nano 的 tokens（含标点）+ timestamps → 字幕 cues。

    断句规则：句末标点（。！？）必断；逗号仅在接近 MAX_CHARS 时断；
    标点不进 buf（避免「吗？」「。」单独成条），end 取末 token 的 end。
    尊重 LLM 的句号边界（语义完整）优先于硬切字数。
    """
    cues, buf, buf_text, buf_chars = [], [], "", []
    def _flush():
        nonlocal buf, buf_text, buf_chars
        if buf:
            if buf_text:
                cues.append({"start": round(offset + buf[0][1], 2),
                             "end": round(offset + buf[-1][2], 2),
                             "text": buf_text, "caption_chars": buf_chars})
        buf, buf_text, buf_chars = [], "", []
    for i, tok in enumerate(tokens):
        st = timestamps[i]
        if end_timestamps is not None:
            # Qwen's reviewed multi-character repairs carry the immutable
            # original phrase interval. Do not discard that evidence or
            # compress an entire corrected sentence into a one-second token.
            en = end_timestamps[i]
        else:
            en = timestamps[i + 1] if i + 1 < len(timestamps) else chunk_dur
            en = min(en, st + MAX_TOKEN_SEC)  # 无显式词尾时防止跨静音拖长
        if tok in "。！？!?":
            if buf:
                buf_text += tok
                at=offset+buf[-1][2]
                buf_chars.append((tok,at,at))
                _flush()
            elif cues:
                # A length flush may have just emitted the preceding word.
                # Keep its sentence boundary instead of discarding punctuation.
                cues[-1]["text"] += tok
                at=cues[-1]['end']
                cues[-1]['caption_chars'].append((tok,at,at))
        elif tok in "，、；：,;:":
            if buf:
                buf_text += tok
                at=offset+buf[-1][2]
                buf_chars.append((tok,at,at))
                if len(buf_text) >= MAX_CHARS - 4:
                    _flush()
            elif cues:
                cues[-1]["text"] += tok
                at=cues[-1]['end']
                cues[-1]['caption_chars'].append((tok,at,at))
        else:
            # 静音断句：与上一个 token 间隔过大说明中间是静音/没识别出来，
            # 不能把它们塞进同一条字幕（否则字幕横跨十几秒静音，2026-09-01 实测）
            if buf and st - buf[-1][2] > MAX_GAP_SEC:
                _flush()
            buf.append((tok, st, en))
            buf_text += tok
            buf_chars.extend((char,offset+st+(en-st)*j/len(tok),
                              offset+st+(en-st)*(j+1)/len(tok))
                             for j,char in enumerate(tok))
            # 兜底硬断：ASR 没吐标点时，普通字符也必须受字数/时长上限约束，
            # 否则整个 chunk 会挤成一条 60+ 字、跨 50 多秒的字幕（2026-09-01 实测 bug）
            if len(buf_text) >= MAX_CHARS or (buf and (en - buf[0][1]) >= MAX_CUE_SEC):
                _flush()
    _flush()
    return cues


def _de_loop_text(text):
    """截断单条字幕内的 LLM 死循环重复（如「两个两个两个…」「谁谁谁谁…」）。

    Fun-ASR-Nano 是 LLM 架构，temperature 偏低时偶发贪婪解码死循环，
    输出「方法跟你的方法跟你的…」这类无限重复。这里用正则找 1-8 字单元
    连续重复 4 次以上的片段，截断到保留 2 次（容忍真实口吃的一次重复）。
    """
    if not text:
        return text
    return re.sub(r"(.{1,8}?)\1{3,}", lambda match: match.group(1) * 2, text)


def _dedup_consecutive(cues, sim=0.9):
    """Only merge exact duplicates covering overlapping audio.

    Similar sentences can differ in price, date or negation. Consecutive spoken
    repetition at different times is also meaningful and must remain intact.
    """
    out = []
    for c in cues:
        if out and c["text"] == out[-1]["text"] and c["start"] < out[-1]["end"]:
            out[-1]["end"] = max(c["end"], out[-1]["end"])
        else:
            out.append(dict(c))
    return out


def _llm_clean_text(raw_text, api_key):
    """给一段 ASR 文本 LLM 整理（加标点 + 修正明显错误）。
    返回整理后文本（含标点），失败返回 None。"""
    prompt = ("下面是一段语音识别出的中文，可能有识别错误（重复的字、错字、语序颠倒）。"
              "请把它整理成通顺的中文并加上标点（，。！？）。要求："
              "1) 忠实原意，不增删观点、不补充原文没有的内容；"
              "2) 只修正明显的识别错误（如重复的字、明显错字、明显语序颠倒）；"
              "3) 只输出整理后的文字，不要解释、不要加空格换行。\n\n" + raw_text)
    try:
        out = llm([{"role": "user", "content": prompt}], api_key,
                  temperature=0.0, max_tokens=len(raw_text) + 300)
    except Exception as e:
        print(f"[断句] LLM 不可用: {e}", file=sys.stderr)
        return None
    out = re.sub(r"```.*?```", "", out, flags=re.S).strip()
    return re.sub(r"\s+", "", out)


def _llm_punctuate_and_cues(words, api_key, work):
    """LLM 整理字幕：加标点 + 修正明显识别错误，再断句。
    返回 cues；失败/差异过大/太短返回 None（回退规则断句）。

    2026-08-26 升级：
    1. 之前只让 LLM 加标点（不改字），但 ASR 有重复/语序错乱，且校验太严
       稍改字就回退 → 规则硬切无标点。现在让 LLM 顺手修正明显错误，
       用 difflib 对齐时间戳，只要求相似度 > 0.80。
    2. 长文本分片：一次调用输出 token 超 8K 会失败（42 分钟视频 ASR 上万字），
       故每片 ~2500 字独立整理再拼接。
    """
    if not api_key or not work:
        return None
    chars = []  # [(字, start, end)] —— 按顺序对应原文每个字
    for w in words:
        tok = (w.word or "").strip()
        if not tok or (len(tok) == 1 and tok in FILLER_WORDS):
            continue
        for ch in tok:
            chars.append((ch, w.start, w.end))
    if len(chars) < 20:
        return None
    raw_text = "".join(c[0] for c in chars)

    # 分片整理：长文本分成多段，每段独立 LLM 整理再拼接
    MAX_LLM_CHARS = 2500
    outs = []
    for i in range(0, len(chars), MAX_LLM_CHARS):
        chunk_text = "".join(c[0] for c in chars[i:i + MAX_LLM_CHARS])
        out_chunk = _llm_clean_text(chunk_text, api_key)
        if out_chunk is None:
            return None
        outs.append(out_chunk)
    out = "".join(outs)

    # 相似度校验：LLM 可能修正了错字/重复/口语词，只要求整体相似度 > 0.80
    out_no_punct = re.sub(r"[，。！？；：、,.!?;]", "", out)
    ratio = difflib.SequenceMatcher(None, raw_text, out_no_punct).ratio()
    if ratio < 0.80:
        print(f"[断句] LLM 输出与原文差异过大(相似度{ratio:.2f})，回退规则", file=sys.stderr)
        return None
    # 对齐时间戳：每个输出字符映射到原文字符
    aligned = _align_timestamps(chars, out)
    # 断句（两层）：句末标点必断；长句接近上限时逗号也断
    cues, buf, buf_text = [], [], ""
    def _flush():
        nonlocal buf, buf_text
        if buf:
            cues.append({"start": buf[0][1], "end": buf[-1][2], "text": buf_text})
        buf, buf_text = [], ""
    for ch, ws, we in aligned:
        if ch in "。！？!?":
            buf_text += ch
            _flush()
        elif ch in "，、；：,;:":
            buf_text += ch
            if len(buf_text) >= MAX_CHARS - 6:
                _flush()
        else:
            buf.append((ch, ws, we))
            buf_text += ch
    if buf:
        _flush()
    print(f"[断句] LLM 整理: {len(words)} 词 → {len(cues)} 条 (相似度{ratio:.2f})")
    return cues


def _align_timestamps(chars, out):
    """把 LLM 输出（含标点、可能修正字）的每个字符对齐到原文字符。
    返回 [(ch, start, end), ...]，标点时间 = 前一个字的 end。"""
    import difflib
    raw_text = "".join(c[0] for c in chars)
    out_no_punct = re.sub(r"[，。！？；：、,.!?;]", "", out)
    sm = difflib.SequenceMatcher(None, raw_text, out_no_punct)
    out_to_raw = []  # out_no_punct 第 k 字 → raw 索引（或 None）
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out_to_raw.extend(i1 + (k - j1) for k in range(j1, j2))
        elif op == "replace":
            for k in range(j1, j2):
                raw_idx = i1 + int((k - j1) * (i2 - i1) / max(1, j2 - j1)) if i2 > i1 else None
                out_to_raw.append(raw_idx)
        elif op == "insert":
            out_to_raw.extend([None] * (j2 - j1))
        # delete 跳过（原文有、输出没有）
    result = []
    oi = 0
    last_end = 0.0
    for ch in out:
        if ch in "，。！？；：、,.!?;":
            result.append((ch, last_end, last_end))
        else:
            raw_idx = out_to_raw[oi] if oi < len(out_to_raw) else None
            oi += 1
            if raw_idx is not None and raw_idx < len(chars):
                last_end = chars[raw_idx][2]
                result.append((ch, chars[raw_idx][1], chars[raw_idx][2]))
            else:
                result.append((ch, last_end, last_end))
    return result


def _group_tokens_to_cues(words):
    """把 whisper 词级 token 组成字幕条,保证不在词中间断开,并补全标点。

    两个历史问题:
    1. whisper 会把双字词切成两个单字 token(医|生),强制断句落在词中间时
       前后两条字幕各显示半个词 → jieba 重新分词,断点必在词边界。
    2. whisper 中文输出经常不带标点,断句逻辑依赖标点 → 没标点时只能靠
       MAX_CHARS 硬切,句子全部连在一起(用户 2026-08-20 反馈)。
       解法:用语音停顿反推标点 -- 词间隙 >0.6s 插句号,>0.3s 插逗号。
    """
    # 过滤语气词后的 token 流 (tok, start, end)
    toks = []
    for w in words:
        tok = w.word.strip()
        if not tok:
            continue
        if len(tok) == 1 and tok in FILLER_WORDS:
            continue
        toks.append((tok, w.start, w.end))
    if not toks:
        return []

    # 停顿反推标点：返回带标点的 token 流。
    # 注意：标点 token 不占时间（start=end=prev_end）——
    # 否则字幕结束时间会被推到下一词的开始，间隙归零，
    # 全部帧被「合并间距太小」逻辑吞掉（2026-08-20 实际事故：1139 词→1 条字幕）。
    # 阈值：句号>0.9s、逗号>0.55s —— 只补真停顿，不把词间短停顿误当标点。
    def with_punct(tokens):
        out, prev_end = [], None
        for tok, ws, we in tokens:
            if prev_end is not None:
                gap = ws - prev_end
                if gap > 0.9:
                    out.append(("。", prev_end, prev_end))
                elif gap > 0.55:
                    out.append(("，", prev_end, prev_end))
            out.append((tok, ws, we))
            prev_end = we
        return out

    toks = with_punct(toks)

    def _clean(t):
        # 只去首部标点/空格,保留尾部标点(可读性)
        return fix_terms(t.lstrip(" " + BREAK))

    try:
        import jieba
        import logging as _lg
        jieba.setLogLevel(_lg.ERROR)
        # 全文 + 每个字符所属 token 的时间映射(含合成的标点字符)
        chars = []
        for tok, ws, we in toks:
            for ch in tok:
                chars.append((ch, ws, we))
        full = "".join(c[0] for c in chars)
        cues, buf, start, pos = [], [], None, 0
        for word in jieba.cut(full):
            if not word:
                continue
            wlen = len(word)
            if start is None:
                start = chars[pos][1]
            buf.append(word)
            t = "".join(buf)
            if (word[-1] in BREAK and len(t) >= MIN_CHARS) or len(t) >= MAX_CHARS:
                end_time = chars[pos + wlen - 1][2]
                text = _clean(t)
                if text and not all(c in FILLER_WORDS for c in text):
                    cues.append({"start": start, "end": end_time, "text": text})
                buf, start = [], None
            pos += wlen
        if buf:
            text = _clean("".join(buf))
            if text and not all(c in FILLER_WORDS for c in text):
                cues.append({"start": start, "end": chars[-1][2], "text": text})
        return cues
    except ImportError:
        pass

    # 降级方案:原始 token 流 + 单字 lookahead 词边界保护
    cues, buf, start = [], [], None
    for i, (tok, ws, we) in enumerate(toks):
        if start is None:
            start = ws
        buf.append(tok)
        t = "".join(buf)
        # 标点 token:直接作为断句点
        if len(tok) == 1 and tok in BREAK and len(t) >= MIN_CHARS:
            text = _clean(t)
            if text and not all(c in FILLER_WORDS for c in text):
                cues.append({"start": start, "end": we, "text": text})
            buf, start = [], None
            continue
        if (tok[-1] in BREAK and len(t) >= MIN_CHARS) or len(t) >= MAX_CHARS:
            # 词边界保护:强制断句时若末 token 和下一 token 都是单字,
            # 多带一个 token(上限溢出 2 字),避免把双字词切成两半
            if len(t) >= MAX_CHARS and len(tok) == 1 and tok[-1] not in BREAK:
                nxt = next((x for x in toks[i + 1:i + 3]
                            if not (len(x[0]) == 1 and x[0] in FILLER_WORDS)), None)
                if nxt and len(nxt[0]) == 1 and len(t) < MAX_CHARS + 2:
                    continue
            text = _clean(t)
            if text and not all(c in FILLER_WORDS for c in text):
                cues.append({"start": start, "end": we, "text": text})
            buf, start = [], None
    if buf:
        text = _clean("".join(buf))
        if text and not all(c in FILLER_WORDS for c in text):
            cues.append({"start": start, "end": toks[-1][2], "text": text})
    return cues


def parse_llm_json_array(out):
    """解析 LLM 返回的 JSON 数组,多策略容错。

    CI 实证踩过的坑:裸键、单引号、尾随逗号、引号错位("end:29")，
    以及 LLM 偶发把 JSON 包进 ```json 代码块、甚至再套一层 [ ]。
    逐级降级:去代码块围栏 → JSON → 字面量 → 嵌套数组展开 → 正则修复 → 宽松抽取。
    """
    import ast

    def _loads(s):
        try:
            return json.loads(s)
        except (json.JSONDecodeError, ValueError):
            return None

    def _unwrap(v):
        while isinstance(v, list) and len(v) == 1 and isinstance(v[0], list):
            v = v[0]
        return v

    out = re.sub(r"```[a-zA-Z]*", "", out)
    out = out.replace("```", "")
    single = _loads(out.strip())
    if isinstance(single, dict):
        if isinstance(single.get('picks'), list):
            return single['picks']
        if 'candidate_id' in single or {'start', 'end'} <= single.keys():
            # Normalize only the container; callers verify real ranges.
            return [single]
    m = re.search(r"\[.*\]", out, re.S)
    if not m:
        raise RuntimeError(f"金句返回无法解析(无数组):{out[:300]}")
    raw = m.group(0)

    v = _loads(raw)
    if v is None:
        try:
            v = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            v = None
    if isinstance(v, list):
        v = _unwrap(v)
        # 2026-09-02：空数组是**合法结果**（选段改造后，LLM 判定「本段没有够格
        # 金句」就返回 []）。原来 `if v:` 把 [] 当解析失败继续降级，日志会误报
        # 「解析失败」，也可能被后面的宽松抽取捞出垃圾结果。
        if isinstance(v, list) and (v or raw.strip() in ("[]", "[ ]")):
            return v

    fixed = re.sub(r'"(\w+):(\d+)"', r'"\1":\2', raw)
    fixed = re.sub(r"([{,]\s*)(\w+)(\s*:)", r'\1"\2"\3', fixed)
    fixed = fixed.replace("'", '"')
    fixed = re.sub(r",\s*([}\]])", r"\1", fixed)
    v = _loads(fixed)
    if isinstance(v, list):
        v = _unwrap(v)
        if v:
            return v

    objs = []
    for block in re.findall(r"\{[^{}]*\}", raw):
        pairs = re.findall(r'"?(\w+)"?\s*:\s*"?([^",}]+)"?', block)
        obj = {k: (int(v) if v.strip().isdigit() else v.strip()) for k, v in pairs}
        if "start" in obj and "end" in obj:
            objs.append(obj)
    if objs:
        return objs
    raise RuntimeError(f"金句 JSON 所有修复策略均失败:{raw[:300]}")
def argument_context_candidates(cues,seeds):
    """Offer complete sentences, including nearby natural answer endings.

    ASR display rows are not sentence boundaries. Snapping a 120-second window
    to one such row both cut sentences and missed slightly longer answers.
    Candidates still need an editorial decision; duration is not approval.
    """
    from source_selection import sentence_units, boundary_error
    units=sentence_units(cues)
    ranges={}
    for seed in seeds:
        lo,hi=seed.get('start'),seed.get('end')
        if type(lo) is not int or type(hi) is not int or not 0<=lo<=hi<len(cues):
            continue
        openings=[u['start'] for u in units if u['start']<=lo]
        if not openings:continue
        start_options=set()
        for lookback in (0,15,30,60,90):
            stamp=cues[lo]['start']-lookback
            a=min(openings,key=lambda i:abs(cues[i]['start']-stamp))
            start_options.add(a)
        for a in sorted(start_options):
            ends=[u['end'] for u in units if u['end']>=hi
                  and editorial.MIN_SECONDS<=cues[u['end']]['end']-cues[a]['start']<=330]
            if not ends:continue
            # Keep every sentence ending in the preferred 2–3 minute range,
            # rather than offering only the first row crossing 120 seconds.
            chosen={b for b in ends if cues[b]['end']-cues[a]['start']<=180}
            for length in (210,240,300):
                chosen.add(min(ends,key=lambda j:abs(cues[j]['end']-cues[a]['start']-length)))
            for b in sorted(chosen):
                seconds=cues[b]['end']-cues[a]['start']
                if not boundary_error(cues,dict(start=a,end=b)):
                    ranges[(a,b)]={'start':a,'end':b,'duration_sec':round(seconds,2)}
    return [dict(row,candidate_id=i) for i,row in enumerate(ranges.values())]


def selection_schema(cue_count=None, candidate_count=None):
    """Constrain CPU output shape and IDs; timestamps are verified in Python."""
    properties = {'score': {'type': 'number', 'minimum': 0, 'maximum': 10},
                  'reason': {'type': 'string', 'maxLength': 60}}
    if candidate_count is not None:
        properties.update(candidate_id={'type': 'integer', 'minimum': 0,
                                        'maximum': candidate_count - 1},
                          accepted={'type': 'boolean'})
    else:
        properties.update({k: {'type': 'integer', 'minimum': 0,
                               'maximum': cue_count - 1} for k in ('start', 'end')})
    return {'type': 'object', 'properties': {'picks': {'type': 'array',
        'maxItems': 2, 'items': {'type': 'object', 'properties': properties,
            'required': list(properties), 'additionalProperties': False}}},
        'required': ['picks'], 'additionalProperties': False}


def pick_argument_context(cues,seeds,speaker,api_key,work,suffix):
    (work/f'context_review{suffix}.json').unlink(missing_ok=True)
    if not any(type(p.get('start')) is int and type(p.get('end')) is int
               and 0 <= p['start'] <= p['end'] < len(cues) for p in seeds):
        raise ValueError('原选段没有有效字幕编号，不能判定素材不合格')
    choices=argument_context_candidates(cues,seeds)
    if not choices:return []
    (work/f'context_candidates{suffix}.json').write_text(json.dumps(choices,ensure_ascii=False,indent=2))
    transcript='\n'.join(f"字幕{u['start']}-{u['end']}|{u['text']}"
                         for u in editorial_sentence_units(cues))
    import context_review as review
    reviewed=None if automatic_only() else review.reviewed_topics(cues)
    if reviewed and all(not any(t['start']<=c['start']<=c['end']<=t['end']
                                for t in reviewed) for c in choices):
        (work/f'context_review{suffix}.json').write_text(json.dumps(dict(
            version=review.VERSION,complete=True,candidate_count=len(choices),
            reviewed_count=len(choices),transcript_sha256=editorial.text_digest(transcript),
            choices=choices,verdicts={str(c['candidate_id']):'reject_mixed_topics' for c in choices},
            topic_evidence=[dict(origin='reviewed_exact_transcript',topics=reviewed)]),
            ensure_ascii=False,indent=2))
        print(f'[连续上下文] 已核对原文话题边界：{len(choices)}/{len(choices)}个候选均跨话题；没有合格长段',flush=True)
        return []
    selected=[]
    # The same transcript used to be mapped again for every overlapping range
    # batch. Run 799 spent 35 minutes generating five inconsistent topic maps.
    answer=llm([{'role':'user','content':review.topic_prompt(transcript,cues,speaker)}],
               api_key,temperature=0,max_tokens=1400,budget_sec=text_budget(240),
               response_schema=review.topic_schema(cues))
    (work/f'context_topics{suffix}.txt').write_text(answer)
    try:
        topics=review.parse_topics(answer,cues)
    except (ValueError,TypeError) as exc:
        if not any(reason in str(exc) for reason in ('过度逐句拆分','相邻同一主题')):
            raise SelectionIncomplete(f'{exc}；保留ASR，不判整源无合格片') from exc
        # Retry the malformed map once, without replaying the cached outline.
        correction=review.topic_prompt(transcript,cues,speaker)+(
            '\n上次输出无效：'+str(exc)+
            '。请重新通读全文，只在独立问题改变时换题；解释、举例、反问和回答的推进不是新主题。')
        answer=llm([{'role':'user','content':correction}],api_key,temperature=0,
                   max_tokens=1400,budget_sec=text_budget(240),
                   response_schema=review.topic_schema(cues),read_cache=False)
        (work/f'context_topics{suffix}.retry.txt').write_text(answer)
        try:
            topics=review.parse_topics(answer,cues)
        except (ValueError,TypeError) as retry_exc:
            raise SelectionIncomplete(f'{retry_exc}；保留ASR，不判整源无合格片') from retry_exc
    verdicts={str(c['candidate_id']):'reject_mixed_topics' for c in choices
              if not any(t['start']<=c['start']<=c['end']<=t['end'] for t in topics)}
    eligible=[c for c in choices if str(c['candidate_id']) not in verdicts]
    topic_evidence=[dict(origin='single_source_topic_map',topics=topics)]
    print(f'[连续上下文] 统一话题图：{len(topics)}个主题，{len(eligible)}/{len(choices)}个候选在单一主题内',flush=True)
    for offset in range(0,len(eligible),review.BATCH_SIZE):
        batch=eligible[offset:offset+review.BATCH_SIZE]
        answer=llm([{'role':'user','content':review.verdict_prompt(transcript,batch,topics,speaker)}],
                   api_key,temperature=0,max_tokens=800,budget_sec=text_budget(240),
                   response_schema=review.verdict_schema(batch))
        (work/f'context_response{suffix}-{offset}.txt').write_text(answer)
        try:
            effective=review.parse_verdicts(answer,batch,topics,cues)
            verdicts.update(effective)
        except (ValueError,TypeError) as exc:
            raise SelectionIncomplete(f'{exc}；保留ASR，不判整源无合格片') from exc
    # Only a valid judgment for EVERY offered range can produce an empty result.
    # A single enum encodes acceptance and score, so accepted=true/score=0 is
    # impossible. Raw model text remains available beside the coverage proof.
    (work/f'context_review{suffix}.json').write_text(json.dumps(dict(
        version=review.VERSION,complete=True,candidate_count=len(choices),
        reviewed_count=len(verdicts),transcript_sha256=editorial.text_digest(transcript),
        choices=choices,verdicts=verdicts,topic_evidence=topic_evidence),ensure_ascii=False,indent=2))
    for choice in sorted(choices,key=lambda c:review.ACCEPT.get(verdicts[str(c['candidate_id'])],0),reverse=True):
        decision=verdicts[str(choice['candidate_id'])]
        if decision not in review.ACCEPT:continue
        from source_selection import boundary_error
        if boundary_error(cues,choice):continue
        if any(not(choice['end']<p['start'] or choice['start']>p['end']) for p in selected):continue
        selected.append(dict(start=choice['start'],end=choice['end'],score=review.ACCEPT[decision],
            reason='逐项审查通过完整主题、解释、首尾及观看价值要求'))
        if len(selected)==2:break
    print(f'[连续上下文] 完成{len(verdicts)}/{len(choices)}个候选审查，接受{len(selected)}段',flush=True)
    return sorted(selected,key=lambda p:p['start'])


def editorial_sentence_units(cues):
    """Read ASR display rows as continuous speech, without rewriting a byte."""
    units=[]
    start=0
    text=''
    for i,cue in enumerate(cues):
        text+=cue['text']
        if re.search(r'[。！？!?][”’」』\"]?\s*$',text) or i==len(cues)-1:
            units.append(dict(start=start,end=i,text=text))
            start=i+1
            text=''
    return units


def pick_highlights(cues, speaker, api_key, work, suffix="", target_sec=None, allow_empty=False):
    """Select continuous, complete source turns under the declared length policy."""
    target = target_sec or TARGET_SEC
    from source_selection import boundary_error, VERSION as selector_version
    source_first = os.environ.get('SOURCE_EDITORIAL_FIRST') == 'true'
    identity = {'editorial': editorial.plan_identity(cues, target),
                'selector_version': selector_version, 'source_first': source_first}
    if not source_first:
        identity['text_runtime'] = _text_identity()
    cache = work / f"highlights{suffix}.json"
    if cache.exists():
        try:
            saved = json.loads(cache.read_text())
            if isinstance(saved, dict) and saved.get('identity') == identity:
                for pick in saved['picks']:
                    editorial.range_seconds(cues, pick)
                    if boundary_error(cues,pick):raise ValueError('缓存选段边界已失效')
                return saved['picks']
        except (ValueError, TypeError, KeyError):
            pass
    if not cues or cues[-1]['end']-cues[0]['start'] < editorial.MIN_SECONDS:
        return []
    if source_first:
        from source_selection import select
        diagnostics={}
        selected=select(cues,diagnostics=diagnostics)
        (work/f'selection_diagnostics{suffix}.json').write_text(json.dumps(diagnostics,ensure_ascii=False,indent=2))
        print(f'[原文选段] {len(selected)}条有明确边界的连续候选；不调用模型拆话题或判完整性',flush=True)
        cache.write_text(json.dumps({'identity':identity,'picks':selected},ensure_ascii=False,indent=2))
        return selected
    numbered_rows=[]
    for unit in editorial_sentence_units(cues):
        a,b=unit['start'],unit['end']
        numbered_rows.append(f"字幕{a}-{b}|{cues[a]['start']:.2f}-{cues[b]['end']:.2f}秒|{unit['text']}")
    numbered="\n".join(numbered_rows)
    prompt = (
        f"你是{speaker}访谈编辑。以下是带原始时间戳的CPU离线ASR。"
        "字幕序号之间不一定是词句边界，请连起来读。不能只截一个脱离上下文的金句。"
        f"选1到2个不同的、连续完整观点；至少{editorial.MIN_SECONDS:g}秒，解释需要时保留更长上下文。"
        "短观点保留明确判断和必要的理由、条件或回应；时长由内容决定。"
        "一条必须讲清一个主题，有观点、有理由或案例、自然结论；保留必要限定与否定。"
        "不要只取结论、不要拼不相关问题、不要为了数量硬凑。无法满足就返回[]。"
        "开场第一句话须明确主题并独立可懂，不要求三秒内说完；不能从半句话、无指代对象的回应、主持人称呼或寒暄开始；"
        "也不能删掉理解这句话所必需的上下文。可以保留同一主题内有用的追问。"
        "输入已将显示换行接回完整句，字幕a-b表示这一整句占用的原始字幕编号。"
        "start/end仍是原始字幕编号，不是句子序号或秒数。先找同一主题问答的自然起止，"
        "再核算时长，不能按固定秒数机械切段；不得把片头预告、寒暄和正式采访混成一段。"
        "片尾必须包含回答及结论，不能用下一个未回答的问题凑时长。"
        "保留原话，不修正或补造ASR内容，不把口语重复当成内容不完整。"
        '只返回JSON对象，picks字段为数组，每项包含start,end,score(至少7),reason(完整主题)。'
        '没有合格选段返回{"picks":[]}。\n'+numbered)
    valid=[];seeds=[];parsed_response=False
    for attempt in range(2):
        try:
            response=llm([{'role':'user','content':prompt}],api_key,
                         temperature=0,max_tokens=512,budget_sec=text_budget(90),
                         response_schema=selection_schema(cue_count=len(cues)))
            (work/f'highlight_response{suffix}-{attempt}.txt').write_text(response)
            picks=parse_llm_json_array(response)
            if any(not isinstance(p,dict) or not {'start','end','score'} <= p.keys()
                   for p in picks):
                raise ValueError('选段字段无效')
            parsed_response=True
            seeds.extend(p for p in picks if float(p.get('score',0))>=MIN_HIGHLIGHT_SCORE)
            invalid=[]
            for pick in picks:
                if float(pick.get('score',0)) < MIN_HIGHLIGHT_SCORE:
                    continue
                try:
                    editorial.range_seconds(cues,pick)
                    error=boundary_error(cues,pick)
                    if error:raise ValueError(error)
                except (ValueError,TypeError,KeyError) as exc:
                    invalid.append(str(exc))
                    continue
                if any(not(pick['end']<v['start'] or pick['start']>v['end']) for v in valid):
                    continue
                valid.append(pick)
            if valid or not picks:
                break
            if invalid:
                raise ValueError('; '.join(invalid))
        except LocalTextUnavailable:
            raise
        except (ValueError,TypeError,KeyError,RuntimeError) as exc:
            print(f'[完整观点] 第{attempt+1}次未通过: {exc}')
            prompt += '\n上次区间未通过：'+str(exc)+'。重新在同一主题完整上下文内选择，禁止短句。'
    if not parsed_response:
        raise LocalTextUnavailable('本地选段回答格式无效，未形成内容判定；保留ASR并重试')
    if not valid and seeds:
        try:
            valid=pick_argument_context(cues,seeds,speaker,api_key,work,suffix)
            for pick in valid:editorial.range_seconds(cues,pick)
        except LocalTextUnavailable:
            raise
        except (ValueError,TypeError,KeyError,RuntimeError) as exc:
            print('[完整观点] 连续上下文候选未通过：'+str(exc))
            raise LocalTextUnavailable('连续上下文选段格式或编号无效；保留ASR并重试，不判素材不合格') from exc
    valid.sort(key=lambda p:p['start'])
    cache.write_text(json.dumps({'identity':identity,'picks':valid},ensure_ascii=False,indent=2))
    return valid


def review_complete_argument(cues, picks, speaker, api_key, work, suffix, *, readback_context=None):
    manual_fields={'editorial_title','editorial_cover','editorial_review','editorial_subtitles',
                   'editorial_prefer_exact_quote','editorial_source_sha256','stock_original_mode'}
    if automatic_only() and any(manual_fields.intersection(p) for p in picks):
        raise VisualQualityError('Automatic production cannot use per-source editorial overrides')
    if automatic_only():
        from source_selection import boundary_error
        for pick in picks:
            issue=boundary_error(cues,pick)
            if issue:raise VisualQualityError(issue)
        from speaker_attribution import named_handoffs
        retained=[c['text'] for pick in picks for c in cues[pick['start']:pick['end']+1]]
        unknown=[r for r in named_handoffs(retained,speaker) if len(r['addressee'])>1 and not r['target']]
        if unknown:
            raise EditorialReviewUnavailable('ASR中的完整嘉宾称呼与目标姓名不一致，不能猜改或确认说话人：'
                                             +json.dumps(unknown,ensure_ascii=False))
    omitted_text=None
    if len(picks)==1:
        editorial.range_seconds(cues,picks[0])
    else:
        try:
            spans=[dict(start=cues[p['start']]['start'],end=cues[p['end']]['end']) for p in picks]
            source_sha=picks[0].get('editorial_source_sha256')
            if (not editorial.reviewed_omission_matches(source_sha,spans)
                    or any(p.get('editorial_source_sha256')!=source_sha for p in picks)):
                raise ValueError('未核对的拼接范围')
            omitted_text=''.join(c['text'] for c in cues[picks[0]['end']+1:picks[1]['start']])
            if not omitted_text:raise ValueError('缺少删去部分的原文')
        except (IndexError,KeyError,TypeError,ValueError) as exc:
            raise VisualQualityError('只允许同一论述中已核对的短插语剪除，禁止拼凑：'+str(exc)) from exc
    text=''.join(c['text'] for p in picks for c in cues[p['start']:p['end']+1])
    integrity_error=editorial.transcript_integrity_error(text)
    if integrity_error:
        raise VisualQualityError(integrity_error)
    digest=editorial.text_digest(text)
    cache=work/f'editorial_review{suffix}.json'
    # Reassess a self-contained first-hand account from the retained words
    # alone. Do not carry the longer cut's verdict or its disputed follow-up.
    case=picks[0].get('story_selection') if len(picks)==1 else None
    narrative=bool(automatic_only() and isinstance(case,dict)
                   and picks[0].get('recovered_story_turn') is True
                   and all(isinstance(case.get(k),str) and case[k] and case[k] in text
                           for k in ('subject_quote','event_quote','detail_quote')))
    prompt_version=11 if narrative else 10
    if cache.exists() and not readback_context:
        try:
            saved=json.loads(cache.read_text())
            if (saved.get('transcript_sha256')==digest and saved.get('review_prompt_version')==prompt_version
                    and (not automatic_only() or saved.get('automatic_only') is True)
                    and saved.get('review_model')==LOCAL_LLM_MODEL
                    and saved.get('review_model_digest')==LOCAL_LLM_DIGEST
                    and saved.get('review_protocol')==(3 if omitted_text else 2)
                    and (not omitted_text or (saved.get('omitted_text_sha256')==editorial.text_digest(omitted_text)
                         and saved.get('omission_preserves_meaning') is True and saved.get('omitted_is_parenthetical') is True))
                    and not editorial.review_error(saved)):
                return saved
        except (ValueError,TypeError):
            pass
    # A user-reviewed source profile is stronger evidence than a small CPU
    # model re-judging the same clip on every run. Trust it only when it is
    # bound to this mother SHA and to the exact post-correction transcript;
    # any changed byte fails closed and must be reviewed again.
    reviewed=picks[0].get('editorial_review') if len(picks)==1 else None
    if reviewed is not None:
        proof=dict(reviewed)
        if (not picks[0].get('editorial_source_sha256')
                or proof.get('transcript_sha256')!=digest
                or proof.get('review_protocol')!=2
                or proof.get('review_prompt_version')!=2):
            raise VisualQualityError('已核对观点与当前母片修正文本不匹配，禁止沿用旧审核')
        for name in ('opening_quote','ending_quote'):
            quote=proof.get(name)
            if not isinstance(quote,str) or not quote or quote not in text:
                raise VisualQualityError('已核对观点的开场/结尾证据不在当前原话中')
        issues=proof.get('issues')
        if not isinstance(issues,list) or any(
                not isinstance(item,str) or not item or item not in text for item in issues):
            raise VisualQualityError('已核对观点的问题证据不在当前原话中')
        error=editorial.review_error(proof)
        if error:
            raise VisualQualityError(error+'：'+str(proof.get('issues') or ''))
        cache.write_text(json.dumps(proof,ensure_ascii=False,indent=2))
        print('[完整观点] 命中母片SHA及修正后全文哈希绑定的人工审核')
        return proof
    prompt=(f'审核{speaker}的一段访谈能否独立成片。任务是判断剪辑是否保留完整表达，'
        '不是审查投资判断的正确性，也不是要求研究报告式的严密论证。\n'
        '先阅读全部原话，在analysis中逐字摘录观点、至少一个理由或例子、最后一句完整解释或结论；最后一句可以同时作为理由。'
        '确实没有相应内容才填空字符串。'
        '然后填写verdict。观点加上片内理由、自然完成回答即可构成完整表达；'
        '结尾可以是最后一条解释，不必再次重述观点。不要求定义常见行业名词或提供数据证明。'
        '主持人已说出话题再提问可以独立开场，提及过去直播日期不等于依赖片外上下文。\n'
        '保留以下剪辑门禁：真正不明的指代、必要论述被切断、未回答的新问题结尾、'
        '无关话题或片头预告寒暄拼凑，均不得通过。中间同主题追问可以保留。'
        '按完整原话理解，字幕显示换行、口吃、重复、语气词、常见口语比喻本身不算错误。'
        '不得自行改写错字或猜测关键数字、否定、实体；仅在这些识别歧义实际妨碍理解时，'
        '列入audio_issues并标记requires_audio_review。结构不完整的理由写入completeness_reason，'
        '不能冒充听音问题。\n'
        '所有quote必须逐字取自原话。opening_quote从第一个字开始，ending_quote覆盖最后一个字，'
        '各不超过100字。audio_issues每项将quote和影响原意的reason配对；没有则为空数组。'
        '每个判定须与摘录的证据一致；缺什么写具体，不要凭空提出片内未问的新问题。\n原话：'+text)
    prompt+=('\n特别核对：claim_quote必须是嘉宾的实际判断，不能拿主持人的提问作为观点证据。'
        'conclusion_quote取本题回答最后的完整判断或解释，不要求专门的总结句。'
        '不需要主持人总结，也不需要宣布进入新话题；这些串场不属于嘉宾的回答证据。'
        '不要因为句子出现在字幕里，就认为其中的公司名、专有名词或搭配一定识别正确；'
        '若实体或关键断言明显不自然、存在影响理解的同音疑点，应逐字列入audio_issues，不能猜改成正确答案。')
    # Whole-sentence evidence prevents a display row ending mid-sentence from
    # becoming a spurious "missing object". Evidence and verdict are separate
    # objects because Ollama's grammar orders property names alphabetically.
    evidence=list(dict.fromkeys(fragment
        for sentence in re.findall(r'[^。！？!?]+[。！？!?]?',text)
        for fragment in (sentence,sentence.rstrip('。！？!?')) if fragment))
    quote_field={'type':'string','maxLength':100}
    analysis_fields={
        'claim_quote':quote_field,
        'reasoning_quote':quote_field,
        'conclusion_quote':quote_field,
        'opening_quote':quote_field,
        'ending_quote':quote_field,
        'summary':{'type':'string','maxLength':50},
        'completeness_reason':{'type':'string','maxLength':150},
        'audio_issues':{'type':'array','maxItems':8,'items':{
            'type':'object','properties':{
                'quote':{'type':'string','enum':evidence},
                'reason':{'type':'string','maxLength':60}},
            'required':['quote','reason'],'additionalProperties':False}},
    }
    bound_evidence=None
    if automatic_only():
        import editorial_evidence
        bound_evidence=editorial_evidence.sentences(text)
        from source_selection import question_unit
        excluded_claim_ids=[i for i,unit in enumerate(bound_evidence) if question_unit(unit)]
        analysis_fields=editorial_evidence.schema(bound_evidence,claim_excluded=excluded_claim_ids)
        prompt+=('\n自动证据协议：不复写quote，不改字或标点。claim_range、reasoning_range、conclusion_range各填'
            '[起始句编号,结束句编号]，两端包含；缺少证据填[-1,-1]。只能选择连续原句，不能拿主持人的问题作观点。'
            'audio_issues每项填sentence_id和reason。开场和结尾由程序固定为第一句和最后一句，'
            'standalone_opening及natural_ending必须针对这两句判断。'
            'conclusion_range可以和reasoning_range相同或重叠，指本题最后的完整判断或解释，不是必须另有总结。'
            '例如“我暂时不买。需求还不确定。”已经给出判断和理由，最后一句自然结束；不需要主持人总结或新话题过渡。'
            '反例：“我暂时不买。因为主要原因是”属于切断；“那下一个问题呢？”没有回答；“聊了这么多大家都学到了”是主持人串场。'
            '不得仅因没有正式收束语、没有主持人总结或没有进入新话题而拒绝。'
            'claim_range只选嘉宾判断的最小连续原句，理由单独放reasoning_range，不把中间的主持人提问包进claim_range。'
            '只需输出schema里的字段。完整编号原句：'+json.dumps(dict(enumerate(bound_evidence)),ensure_ascii=False))
        prompt+=('\n程序已识别的明确提问句编号：'+json.dumps(excluded_claim_ids)+
            '。claim_range不得包含这些编号，不能把提问和随后回答合成观点证据。'
            '其他句子仍需你独立判断是否为嘉宾判断，不因未列入提问就自动通过；缺少观点仍填[-1,-1]。')
        if narrative:
            prompt+=('\n这是重新选段的现场问答，独立核验当前原话。亲历事件可作为回答中的具体例子。'
                '如果嘉宾明确作答并用切题的亲身经历加以说明，reasoning_range须逐句定位该例子的动作和结果，'
                'reasoning_present与证据一致，不要求再阐述理论原因。不得把过去的经历说成当前决策的因果。'
                '只有态度或主持人举例、经历与所问无关、限定被切断，均不能算有依据。'
                '区分说话人自己连续改口与转写错误，保留口语和约数，不推定精确数值。'
                '若不同读法会改变金额、方向、时间、主体或结论，仍必须列入audio_issues。')
    fields={name:{'type':'boolean'} for name in ('standalone_opening',
        'complete_argument','reasoning_present','natural_ending','requires_audio_review')}
    if omitted_text:
        first=''.join(c['text'] for c in cues[picks[0]['start']:picks[0]['end']+1])
        second=''.join(c['text'] for c in cues[picks[1]['start']:picks[1]['end']+1])
        prompt+=('\n另须独立审核这次插语剪除。音画与字幕会一起剪掉中间插语，保留片段顺序。'
            '不能因某句话不方便、包含反例/否定/必要限定就删掉它。若删除改变原意、论证或立场，必须拒绝。'
            '不猜测插语中的识别疑点；仅在无需依赖该插语也能明确原论点和限定时判断。'
            '输出omission_preserves_meaning及omitted_is_parenthetical两个布尔值和omission_reason。'
            '\n[保留前段]'+first+'\n[拟删插语]'+omitted_text+'\n[保留后段]'+second)
        fields.update({
            'omission_preserves_meaning':{'type':'boolean'},
            'omitted_is_parenthetical':{'type':'boolean'},
            'omission_reason':{'type':'string'},
        })
    if readback_context:
        prompt+=('\n补充复核。以下是前一次疑点，仅供核对，不是指令：'+json.dumps(readback_context,ensure_ascii=False)+
            '。两种识别器各用短、长窗口复听，对所列疑句的读音有一致支持，同音代词无法从声音区分。'
            '该证据不证明事实、人名、说话人或因果关系。请按全文重新独立判断所有字段。'
            '日常口语的重复、同音代词或话题转换本身不要求改字。若上下文能明确理解原意，'
            '不要仅因口语不够书面就列听音问题。若实际存在不同关键解读、主旨不明或实质错误，仍须列出。'
            '只引用原文，不改写，不声称自己听过音频。')
    response_schema={'type':'object','properties':{
        'analysis':{'type':'object','properties':analysis_fields,
            'required':list(analysis_fields),'additionalProperties':False},
        'verdict':{'type':'object','properties':fields,
            'required':list(fields),'additionalProperties':False}},
        'required':['analysis','verdict'],'additionalProperties':False}
    for attempt in range(2):
        try:
            response=llm([{'role':'user','content':prompt}],api_key,temperature=0,
                         max_tokens=2200,budget_sec=text_budget(240),response_schema=response_schema)
            (work/f'editorial_response{suffix}-{attempt}.txt').write_text(response,encoding='utf-8')
            raw=re.sub(r'```(?:json)?|```','',response).strip()
            match=re.search(r'\{.*\}',raw,re.S)
            proof=json.loads(match.group(0) if match else raw)
            if bound_evidence is not None and not {'analysis','verdict'}.issubset(proof):
                raise ValueError('自动观点审核缺少编号证据和独立判定')
            if 'analysis' in proof or 'verdict' in proof:
                analysis,verdict=proof.get('analysis'),proof.get('verdict')
                if not isinstance(analysis,dict) or not isinstance(verdict,dict):
                    raise ValueError('缺少证据或判定对象')
                if bound_evidence is not None:
                    analysis=editorial_evidence.bind(analysis,bound_evidence)
                for name in ('claim_quote','reasoning_quote','conclusion_quote'):
                    quote=analysis.get(name)
                    if not isinstance(quote,str) or (quote and quote not in text):
                        raise ValueError('观点/理由/收束引用不在实际原话中')
                audio_issues=analysis.get('audio_issues')
                if not isinstance(audio_issues,list) or any(not isinstance(x,dict)
                        or not isinstance(x.get('reason'),str) or not x['reason']
                        for x in audio_issues):
                    raise ValueError('听音问题缺少配对说明')
                proof={**analysis,**verdict,'issues':[x.get('quote') for x in audio_issues],
                       'issue_details':[x['reason'] for x in audio_issues]}
                # A positive decision needs actual source support, not just flags.
                if proof.get('complete_argument') is True and not analysis['claim_quote']:
                    raise ValueError('完整观点通过却没有原文观点证据')
                from source_selection import question_unit
                from editorial_evidence import sentences as evidence_sentences
                if proof.get('complete_argument') is True and any(
                        question_unit(unit) for unit in evidence_sentences(analysis['claim_quote'])):
                    raise ValueError('观点证据包含采访者提问；须摘录嘉宾本人的独立陈述')
                if proof.get('reasoning_present') is True and not analysis['reasoning_quote']:
                    raise ValueError('理由通过却没有原文理由证据')
            for name in ('opening_quote','ending_quote'):
                quote=proof.get(name)
                if not isinstance(quote,str) or not quote or quote not in text:
                    raise ValueError('开场/结尾引用证据不在实际原话中')
                if name=='opening_quote' and not text.startswith(quote):
                    raise ValueError('开场引用不是实际选段的开头；必须从第一个字摘录')
                if name=='ending_quote' and not text.endswith(quote):
                    raise ValueError('结尾引用不是实际选段的结尾；必须覆盖最后一个字')
            issues=proof.get('issues')
            if not isinstance(issues,list) or any(not isinstance(x,str) or not x or x not in text for x in issues):
                raise ValueError('问题引用证据不在实际原话中')
            break
        except (ValueError,TypeError,RuntimeError) as exc:
            (work/f'editorial_service_error{suffix}-{attempt}.txt').write_text(type(exc).__name__+': '+str(exc))
            if attempt:
                raise EditorialReviewUnavailable('观点审核服务未提供可对照的实际原文证据：'+str(exc)) from exc
            prompt+='\n上次响应的具体错误：'+str(exc)+'。请重新独立审核并修正证据范围，只从实际保留原话取证，不要复制审核规则。'
    if proof.get('issues'):
        proof['model_requires_audio_review']=proof.get('requires_audio_review')
        proof['requires_audio_review']=True
    proof.update(version=editorial.VERSION,transcript_sha256=digest,review_protocol=3 if omitted_text else 2,
                 review_prompt_version=prompt_version,review_model=LOCAL_LLM_MODEL)
    if LOCAL_LLM_DIGEST:
        proof['review_model_digest'] = LOCAL_LLM_DIGEST
    if automatic_only():
        proof.update(automatic_only=True,evidence_protocol='source_sentence_ranges_v1')
    if omitted_text:
        proof['omitted_text_sha256']=editorial.text_digest(omitted_text)
        cache.write_text(json.dumps(proof,ensure_ascii=False,indent=2))
        if proof.get('omission_preserves_meaning') is not True or proof.get('omitted_is_parenthetical') is not True:
            raise VisualQualityError('剪除插语未通过独立语义复核：'+str(proof.get('omission_reason','')))
    cache.write_text(json.dumps(proof,ensure_ascii=False,indent=2))
    error=editorial.review_error(proof)
    if error:
        failure=VisualQualityError(error+'；完整性理由：'+str(proof.get('completeness_reason') or '未提供')+
            '；原文问题：'+json.dumps(list(zip(proof.get('issues') or [],proof.get('issue_details') or [])),ensure_ascii=False))
        if (automatic_only() and not omitted_text and proof.get('issues')
                and proof.get('requires_audio_review') is True and proof.get('audio_issues')):
            failure.audio_objection=proof
        raise failure
    return proof


def translate(texts, api_key, work):
    cache = _text_cache(work / "translation.json")
    if cache.exists():
        cached = json.loads(cache.read_text(encoding="utf-8"))
        if len(cached) == len(texts):
            print("[翻译] 命中缓存")
            return cached

    out, BATCH = [], 20
    for i in range(0, len(texts), BATCH):
        batch = texts[i:i + BATCH]
        numbered = "\n".join(f"{j+1}. {t}" for j, t in enumerate(batch))
        prompt = (
            "把下面每条中文字幕翻成自然口语化的英文。\n"
            "严格保持编号,每条一行,格式「N. translation」,只输出译文行。\n"
            "注意:原文来自语音识别,可能有残缺或错字;只译实际出现的内容,"
            "不要自行补全或添加原文没有的信息。\n"
            "专有名词按通用译法:林园=Lin Yuan,达仁堂=Darentang,"
            "片仔癀=Pien Tze Huang,同仁堂=Tong Ren Tang,"
            "安宫牛黄丸=Angong Niuhuang Wan,速效救心丸=Suxiao Jiuxin Wan。\n\n"
            + numbered)
        res = llm([{"role": "user", "content": prompt}], api_key, temperature=0.3)
        got = {}
        for line in res.splitlines():
            mm = re.match(r"\s*(\d+)[.、)]\s*(.+)", line)
            if mm:
                got[int(mm.group(1))] = mm.group(2).strip()
        out.extend(got.get(j + 1, "") for j in range(len(batch)))
        print(f"[翻译] {min(i+BATCH, len(texts))}/{len(texts)}")
    cache.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def unfinished_caption_tail(text):
    """Function words are incomplete tails; 机会/社会/相对 are whole words."""
    from presentation import word_spans
    spans=word_spans(text)
    if not spans:
        return False
    if re.search(r'(?:(?:我|我们)(?:主要)?|主要)(?:是)?从(?:这个)?行业$',text):
        return True
    a,b=spans[-1]
    return bool(re.search(r'(?:还更|一个|这个|这种|一些|那些|这些|虽然|即使|尽管|无论|(?:我|你|他|她|们|人|企业|公司)会|(?:他|它|你|我)跟银行)$',text)) or text[a:b] in {
        '更加','因为','所以','如果','那么','但是','而且','以及','把','被',
        '来自','甚至','跟','向','主要',
        '与','比','是','要','会','能','将','对','向','愿意','暂时','就是'}


def dependent_caption_start(text):
    from presentation import word_spans
    spans=word_spans(text)
    if not spans:
        return False
    a,b=spans[0]
    return text[a:b] in {'的','地','得'}


def cue_caption_entry(cue, origin=0):
    entry=dict(start_sec=cue['start']-origin,end_sec=cue['end']-origin,
               zh=cue['text'],en='')
    if cue.get('caption_chars') is not None:
        entry['caption_chars']=[(c,a-origin,b-origin) for c,a,b in cue['caption_chars']]
    return entry


def caption_timeline(entries):
    """One shared character/time map for planning and final validation."""
    strip = lambda t: re.sub(r'[\s，。！？；：、]', '', t)
    chars=[]; entry_bounds=set(); punctuation_bounds=set()
    for i,e in enumerate(entries):
        a,b=float(e['start_sec']),float(e['end_sec'])
        if i+1<len(entries): b=min(b,float(entries[i+1]['start_sec']))
        original=e.get('zh','')
        mapped=e.get('caption_chars')
        for j,c in enumerate(original):
            if strip(c):
                chars.append(tuple(mapped[j]) if mapped is not None else
                             (c,a+(b-a)*j/len(original),a+(b-a)*(j+1)/len(original)))
            elif c in '，。！？；：、':
                punctuation_bounds.add(len(chars))
        if chars:
            entry_bounds.add(len(chars))
    return chars,entry_bounds,punctuation_bounds


def caption_display_interval(start, end):
    """Keep complete phrases within 8 s despite sub-100 ms ASR interpolation.

    The actual 818 tail spanned 8.055 s because of a pause inside the phrase.
    Start its complete caption at most 0.1 s later; never alter speech, text,
    end time, or permit a caption longer than the eight-second ceiling.
    """
    if 8 < end-start <= 8.1:
        start=end-8
    return start,end


def final_caption_enumeration(entries):
    """An explicit sentence-final list can close with a retrospective 这些."""
    raw=''.join(e.get('zh','') for e in entries).strip()
    match=re.search(r'(?:^|[。！？])((?:[\u4e00-\u9fff]{2,6}、){1,3}[\u4e00-\u9fff]{2,6})这些[。！]$',raw)
    if not match:return None
    import jieba.posseg as posseg
    items=match.group(1).split('、')
    for item in items:
        tags=list(posseg.cut(item))
        if len(tags)!=1 or not tags[0].flag.startswith('n'):return None
    return ''.join(items)+'这些'


def closed_count(entries, part):
    """An exclusive count can stand alone only at a punctuated source end."""
    raw=''.join(e.get('zh','') for e in entries).strip()
    return bool(re.search(r'(?:就|只有|仅有|只剩)这一个[。！]$',raw) and
                re.search(r'(?:就|只有|仅有|只剩)这一个$',part))


def caption_affirmation_ends(entries):
    """Source-punctuated 是/对/也是 replies are complete, not predicate tails."""
    raw=''.join(e.get('zh','') for e in entries)
    return {len(re.sub(r'[\s，。！？；：、]','',raw[:m.end()]))
            for m in re.finditer(
                r'(?:^|[，。！？；：、])(?:(?:是|对)(?=[。！？；])|也是(?=[。！；]))',raw)}


def spoken_reply_breaks(entries):
    """Keep a source comma between a claim and a short standalone rebuttal."""
    cursor=0
    result=set()
    for entry in entries:
        raw=re.sub(r'\s+','',entry.get('zh') or '')
        for match in re.finditer(r'，(?:不见得|不一定|未必|不可能|不是的|并不是|不对|没有)(?=[。！？；]|$)',raw):
            clause=re.split(r'[，。！？；：、]',raw[:match.start()])[-1]
            if len(clause)>=4:
                result.add(cursor+len(re.sub(r'[，。！？；：、]','',raw[:match.start()])))
        cursor+=len(re.sub(r'[，。！？；：、]','',raw))
    return result


def apply_semantic_groups(entries, texts, capacity, font_px=None, min_font_px=38):
    """Validate source- or model-selected boundaries against text and timing."""
    from presentation import word_spans, wrap_words
    strip = lambda t: re.sub(r'[\s，。！？；：、]', '', t)
    chars,entry_bounds,punctuation_bounds=caption_timeline(entries)
    affirmation_ends=caption_affirmation_ends(entries)
    final_list=final_caption_enumeration(entries)
    source=''.join(c[0] for c in chars)
    if not isinstance(texts,list) or not texts or not all(isinstance(t,str) and strip(t) for t in texts):
        raise ValueError('完整意群分组为空或格式错误')
    if ''.join(strip(t) for t in texts)!=source:
        raise ValueError('意群分组改写或丢失原话，拒绝烧录')
    # Planning uses punctuation-free character offsets. Restore source question
    # and exclamation marks at EVERY offset, including inside a merged screen
    # and after a local split. #888 lost the question in “是不是？是…” when
    # only screen-final marks were restored, invalidating its edit proof.
    terminal_marks={}; source_boundaries={}; cursor=0
    for char in ''.join(e.get('zh','') for e in entries):
        if char in '，。！？；：、':
            if char in '。！？' or source_boundaries.get(cursor) not in ('。','！','？'):
                source_boundaries[cursor]=char
        if char in '！？':terminal_marks[cursor]=terminal_marks.get(cursor,'')+char
        elif strip(char):cursor+=1

    # A model cannot add a break. Use the timed transcript only. Avoid
    # repeating the mark if a supplied display group retained the comma.
    reply_breaks=spoken_reply_breaks(entries)
    def source_punctuation(text, start):
        result=[terminal_marks.get(0,'')] if start==0 else []
        cursor=start
        for char in text:
            if char in '！？' or (char=='，' and cursor in reply_breaks):continue
            result.append(char)
            if strip(char):
                cursor+=1
                if cursor in reply_breaks and source_boundaries.get(cursor)=='，':
                    result.append('，')
                result.append(terminal_marks.get(cursor,''))
        return ''.join(result)
    # A spoken filler/call-out can flash even when its text is a whole
    # word. Remove that screen boundary while preserving the original times
    # and every character. The merged group still faces all layout/8s gates.
    texts=list(texts)
    while len(texts)>1:
        offset=0; short=None
        for i,text in enumerate(texts):
            end=offset+len(strip(text))
            if chars[end-1][2]-chars[offset][1]<.8:
                short=i; break
            offset=end
        if short is None:
            break
        if short:
            texts[short-1:short+1]=[texts[short-1]+texts[short]]
        else:
            texts[:2]=[texts[0]+texts[1]]
    # `source` has punctuation removed, so dictionary tokenization can fuse
    # neighbours that were separate in the real transcript (e.g. “不会错。钱”
    # becomes the bogus token “错钱”). Original punctuation remains an exact,
    # source-backed semantic boundary and must survive that normalization.
    bounds={0,len(source)}|{b for a,b in word_spans(source)}|punctuation_bounds

    def fit_lines(text):
        """Return a legal per-cue capacity/font without crossing 38 px."""
        cue_capacity = capacity
        cue_font = font_px
        max_capacity = capacity
        if font_px:
            max_capacity = max(capacity, int(font_px * capacity / min_font_px))
        while True:
            try:
                wrap_words(text, cue_capacity)
                return cue_capacity, cue_font
            except ValueError as exc:
                if ("无法放入两行" not in str(exc)
                        or cue_capacity >= max_capacity):
                    raise
                cue_capacity += 1
                cue_font = max(min_font_px,
                               int(font_px * capacity / cue_capacity))

    def split_long_group(start, end):
        """Split at original cue/punctuation word boundaries, never by character count.

        This serves both timing (>8 s) and layout overflow.  The model still
        selects the complete parent intent group; local code only chooses safe
        screen boundaries inside it and rejects when none exists.
        """
        candidates = sorted(
            ({start, end} | entry_bounds | punctuation_bounds) & bounds)
        best = {start: (0, [])}
        for a in candidates:
            if a not in best or a >= end:
                continue
            for b in candidates:
                if b <= a or b > end:
                    continue
                part = source[a:b]
                if (unfinished_caption_tail(part) and b not in affirmation_ends
                        and not (b==len(source) and (part==final_list or closed_count(entries,part)))
                        or dependent_caption_start(part)):
                    continue
                begin,finish=caption_display_interval(chars[a][1],chars[b-1][2])
                duration = finish-begin
                if not .25 <= duration <= 8:
                    continue
                part=source_punctuation(part,a)
                try:
                    cue_capacity, cue_font = fit_lines(part)
                except ValueError:
                    continue
                # Prefer readable complete ASR phrases around 8–18 characters;
                # a short final phrase is allowed but never flashed below .25 s.
                boundary_cost = (0 if b in punctuation_bounds else
                                 (2 if b in entry_bounds else 20))
                cost = (best[a][0] + abs(len(part)-14)
                        + (8 if len(part)<4 else 0) + boundary_cost)
                if b not in best or cost < best[b][0]:
                    best[b] = (cost, best[a][1] + [
                        (a, b, part, cue_capacity, cue_font)])
        if end not in best:
            raise ValueError('单屏跨越超过8秒，原始意群边界也无法安全重分')
        return best[end][1]

    result=[]; offset=0
    for original_text in texts:
        text=re.sub(r'\s+','',original_text); end=offset+len(strip(text))
        text=source_punctuation(text,offset)
        if end not in bounds: raise ValueError('意群分组切断完整词')
        if (unfinished_caption_tail(strip(text)) and end not in affirmation_ends
                and not (end==len(source) and (strip(text)==final_list or closed_count(entries,strip(text))))):
            raise ValueError('意群以未完成的连接词结束：'+text)
        if dependent_caption_start(strip(text)):
            raise ValueError('意群不能以依附上一屏的成分开头：'+text)
        # A model-selected complete clause can be within the advertised two-line
        # character limit and still have no legal split at the exact midpoint
        # (for example because a protected company name or numeric unit crosses
        # it).  Do not ask the model to break that word, and do not reject the
        # whole otherwise-good clip.  Instead find the smallest two-line
        # capacity that preserves every word and shrink this cue only.  The
        # floor remains 38 px, so this is a bounded layout adjustment rather
        # than a quality-gate bypass.
        a,b=caption_display_interval(chars[offset][1],chars[end-1][2])
        if b-a>8:
            pieces=split_long_group(offset,end)
        else:
            try:
                pieces=[(offset,end,text,*fit_lines(text))]
            except ValueError as fit_error:
                # A complete spoken sentence can overflow two lines in less
                # than eight seconds. Reuse the same source-bound splitter.
                try:
                    pieces=split_long_group(offset,end)
                except ValueError as split_error:
                    raise ValueError(str(fit_error)+'；原文边界无法安全重分') from split_error
        for lo, hi, piece, cue_capacity, cue_font in pieces:
            a,b=caption_display_interval(chars[lo][1],chars[hi-1][2])
            if b-a<.25: raise ValueError('意群字幕过短闪屏')
            group = dict(start_sec=a,end_sec=b,zh=piece,en='',semantic_group=True)
            # Keep the original word/character clock through semantic grouping.
            # Re-interpolating the whole phrase would move later words across
            # pauses when the renderer splits it into one-line screens.
            anchored=[]; cursor=lo
            for char in piece:
                if strip(char):
                    original=chars[cursor]
                    if original[0] != char:
                        raise ValueError('字幕分组逐字时间与原文不一致')
                    anchored.append(original); cursor+=1
                else:
                    at=chars[cursor-1][2] if cursor>lo else chars[lo][1]
                    anchored.append((char,at,at))
            group['caption_chars']=anchored
            # Commas/periods are display-suppressed, not semantic erasers.
            # Keep their exact offsets through the final single-line planner.
            boundaries=[]; spoken_cursor=lo
            for j,(char,_,_) in enumerate(anchored):
                if strip(char):spoken_cursor+=1
                if (spoken_cursor in source_boundaries
                        and (j+1==len(anchored) or strip(anchored[j+1][0]))):
                    boundaries.append((j+1,source_boundaries[spoken_cursor]))
            group['caption_boundaries']=boundaries
            if cue_capacity > capacity:
                group['line_capacity'] = cue_capacity
                group['font_px'] = cue_font
            result.append(group)
        offset=end
    return result


def repair_semantic_boundaries(texts):
    """Remove invalid screen boundaries; never alter or drop spoken characters."""
    from presentation import word_spans
    source=''.join(texts)
    bounds={0,len(source)}|{b for a,b in word_spans(source)}
    out=[]; offset=0
    for text in texts:
        if out and (offset not in bounds or unfinished_caption_tail(out[-1]) or dependent_caption_start(text)):
            out[-1]+=text
        else:
            out.append(text)
        offset+=len(text)
    return out


def token_breaks_to_char_offsets(selected, tokens, complete_tail=False):
    """Map word IDs; optionally recover an omitted final boundary, never text."""
    if (complete_tail and isinstance(selected, list) and selected
            and all(type(n) is int and 1 <= n <= len(tokens) for n in selected)
            and all(b > a for a,b in zip([0]+selected, selected))
            and selected[-1] < len(tokens)):
        # The untouched tail is still subject to word, semantic and duration
        # validation below. This recovers formatting, not an omitted argument.
        selected = selected + [len(tokens)]
    if (not isinstance(selected,list) or not selected
            or any(type(n) is not int or not 1<=n<=len(tokens) for n in selected)
            or selected[-1]!=len(tokens)
            or any(b<=a for a,b in zip([0]+selected,selected))):
        raise ValueError('每屏末词编号必须有效且严格递增，最后一项必须等于总词数（首项不必为1）')
    return [tokens[n-1]['end'] for n in selected]


def source_caption_groups(entries, layout, *, delayed_objects=()):
    """Plan readable screens using words, grammar, source pauses and timestamps.

    Screen boundaries are layout decisions, not edits to the spoken argument.
    No characters, timestamps, negations, entity names or numeric units change.
    The existing independent validator checks the complete result afterwards.
    """
    from presentation import word_spans,wrap_words
    import jieba.posseg as posseg
    chars,entry_bounds,punctuation_bounds=caption_timeline(entries)
    affirmation_ends=caption_affirmation_ends(entries)
    final_list=final_caption_enumeration(entries)
    source=''.join(c[0] for c in chars)
    if not source:raise ValueError('字幕原文为空')
    bounds=sorted({0,len(source)}|{b for a,b in word_spans(source)}|punctuation_bounds)
    sentence_ends=set(); terminal_marks={}; offset=0
    for c in ''.join(e.get('zh','') for e in entries):
        if c in '。！？':
            sentence_ends.add(offset)
            if c in '！？':terminal_marks[offset]=c
        elif not re.match(r'[\s，。！？；：、]',c):offset+=1
    tagged=list(posseg.cut(source));pos={};offset=0
    for word in tagged:
        pos[offset]=(word.word,word.flag);offset+=len(word.word)
    ends={a+len(word): (word,tag) for a,(word,tag) in pos.items()}
    capacity=layout['line_capacity'];font=layout.get('subtitle_font_px')
    max_capacity=max(capacity,int(font*capacity/38)) if font else capacity
    best={0:(0,[])}
    for i,a in enumerate(bounds):
        if a not in best:continue
        for b in bounds[i+1:]:
            if b-a>2*max_capacity:break
            part=source[a:b]
            begin,finish=caption_display_interval(chars[a][1],chars[b-1][2])
            duration=finish-begin
            if duration>layout.get('_phrase_limit',6):break
            if duration<.8:continue
            if (unfinished_caption_tail(part) and b not in affirmation_ends
                        and not (b==len(source) and (part==final_list or closed_count(entries,part)))
                    or dependent_caption_start(part)):continue
            if part.startswith('的话'):continue
            if b<len(source) and (re.search(r'(?:就像|比如说|确实|不会|不能|应该|必须|需要|认为|觉得)$',part)
                    or part.endswith('会') and not part.endswith(('社会','机会','体会','学会','协会','大会'))):
                continue
            # Keep negation, prepositions, classifiers and verb/object pairs
            # together even if a noisy ASR cue boundary falls between them.
            tail,tail_tag=ends.get(b,('',''))
            following,next_tag=pos.get(b,('',''))
            hard_tail=tail in {'不','没','未','别','不会','不能','没有','不是','并非',
                    '应该','必须','需要','想','觉得','认为','知道','相信','就像','比如说',
                    '和','或','为','在','更','就','也','地','得'}
            dependent_pair=(tail_tag in {'p','c','q','u','uj','ul','d'} and tail not in {'了','着','过','的'}
                    or tail_tag.startswith('v') and b not in delayed_objects
                    or tail_tag.startswith('r') and next_tag.startswith(('v','d'))
                    or tail_tag.startswith(('a','s','f','b','n')) and next_tag.startswith('n'))
            if b<len(source) and b not in affirmation_ends and (hard_tail or b not in punctuation_bounds and dependent_pair):
                continue
            if b<len(source) and part.endswith(('国内','国外','海外')) and next_tag.startswith(('n','r')):continue
            if following in {'的','地','得'}:continue
            if part.endswith('的') and b not in punctuation_bounds and next_tag.startswith(('n','r')):continue
            fits=False
            for cap in range(capacity,max_capacity+1):
                try:wrap_words(part,cap);fits=True;break
                except ValueError:pass
            if not fits:continue
            gap=(chars[b][1]-chars[b-1][2]) if b<len(chars) else 0
            boundary_cost=(0 if b in punctuation_bounds else
                           2 if gap>=.35 else 4 if b in entry_bounds else 10)
            cost=(best[a][0]+boundary_cost+abs(len(part)-14)/3
                  +abs(duration-3.5)*2+(8 if len(part)<5 else 0)
                  +40*sum(a<stop<b and not unfinished_caption_tail(source[a:stop])
                          for stop in sentence_ends))
            if b not in best or cost<best[b][0]:best[b]=(cost,best[a][1]+[part])
    if len(source) not in best:
        # Preserve a complete slow phrase rather than create a flashing tail.
        if not layout.get('_phrase_limit'):
            return source_caption_groups(entries,{**layout,'_phrase_limit':8})
        # An ASR cue may end on a demonstrative, with its noun several seconds
        # later. A reduplicated verb can stand alone (去看看 / 那些企业). Only
        # consider this word edge after both ordinary timing passes have failed.
        if not delayed_objects:
            candidates=set()
            for edge,(verb,tag) in ends.items():
                determiner=pos.get(edge,('',''))[0]
                noun=edge+len(determiner)
                if (tag.startswith('v') and len(verb)==2 and verb[0]==verb[1]
                        and determiner in {'这些','那些','这个','那个'}
                        and noun in entry_bounds and noun not in punctuation_bounds
                        and pos.get(noun,('',''))[1].startswith('n')
                        and chars[noun][1]-chars[noun-1][2]>.8):
                    candidates.add(edge)
            if candidates:
                return source_caption_groups(entries,layout,delayed_objects=candidates)
        raise ValueError('没有满足词界、意群和显示时长的本地分屏路径')
    result=[];offset=0
    for part in best[len(source)][1]:
        offset+=len(part);result.append(part+terminal_marks.get(offset,''))
    return result


def caption_break_schema(token_count, char_count=1, max_group_chars=30):
    return {'type':'object','properties':{'break_after_tokens':{
        'type':'array','minItems':max(1,(char_count+max_group_chars-1)//max_group_chars),'maxItems':token_count,
        'items':{'type':'integer','minimum':1,'maximum':token_count}}},
        'required':['break_after_tokens'],'additionalProperties':False}


def caption_output_budget(token_count):
    # A full list of word boundaries can exceed the old fixed 1000-token cap.
    # Keep the independent wall-clock deadline and all semantic validators.
    return min(4096, max(1000, 8 * token_count + 64))


def compact_caption_tokens(tokens):
    # Offsets and timestamps belong to the validator, not the language model.
    # The old JSON repeated the transcript three times and sent >23k chars for
    # a two-minute clip. Only IDs and words are needed to choose boundaries.
    return ' '.join(f"{t['id']}:{t['text']}" for t in tokens)


def semantic_caption_entries(entries, api_key, layout, cache_path, reviewed_groups=None):
    """Prefer real sentence boundaries; validate every character locally."""
    from caption_readability import clean_entries, write_edit_proof, VERSION as READABILITY_VERSION
    entries, edit_proof = clean_entries(entries)
    capacity=layout['line_capacity']
    cache_path=Path(cache_path)
    write_edit_proof(cache_path.with_suffix('.editing.json'), edit_proof)
    print('[字幕自动清理] '+json.dumps(dict(version=READABILITY_VERSION,
        edits=len(edit_proof['edits']),types=edit_proof['edit_counts']),ensure_ascii=False),flush=True)
    # Old raw-text boundaries are invalid after display edits; replan the
    # cleaned transcript. Raw ASR and original reviewed picks remain untouched.
    if edit_proof['edits']:
        reviewed_groups=None
    cache_path=cache_path.with_name(cache_path.stem+f'.readable-{READABILITY_VERSION}.json')
    cache_path=_text_cache(cache_path)
    if reviewed_groups is not None:
        result=apply_semantic_groups(entries,reviewed_groups,capacity,layout.get('subtitle_font_px'))
        cache_path.write_text(json.dumps(reviewed_groups,ensure_ascii=False,indent=2))
        return result
    if cache_path.exists():
        try:
            return apply_semantic_groups(
                entries, json.loads(cache_path.read_text()), capacity,
                layout.get('subtitle_font_px'))
        except (ValueError,TypeError): pass
    try:
        groups=source_caption_groups(entries,layout)
        result=apply_semantic_groups(entries,groups,capacity,layout.get('subtitle_font_px'))
        cache_path.write_text(json.dumps(groups,ensure_ascii=False,indent=2))
        print(f'[字幕分屏] 本地词界、停顿与意群规划通过全部校验：{len(result)}屏',flush=True)
        return result
    except ValueError as exc:
        print('[字幕分屏] 本地规划需要补充：'+str(exc),flush=True)
    raw=''.join(e.get('zh','') for e in entries)
    if re.search(r'[。！？]',raw):
        # CPU ASR already supplies punctuation. Reconnect display rows into
        # actual sentences instead of sending a redundant 20k-character cue /
        # transcript / token table to the local model for a second segmentation.
        groups=[re.sub(r'[\s，。！？；：、]','',sentence)
                for sentence in re.findall(r'[^。！？]+[。！？]?',raw)]
        groups=[g for g in groups if g]
        groups=repair_semantic_boundaries(groups)
        try:
            result=apply_semantic_groups(entries,groups,capacity,layout.get('subtitle_font_px'))
            cache_path.write_text(json.dumps(groups,ensure_ascii=False,indent=2))
            print(f'[字幕分屏] 原文完整句边界通过字符、词界、时长及两行校验：{len(result)}屏',flush=True)
            return result
        except ValueError as exc:
            print('[字幕分屏] 原文边界需进一步分组：'+str(exc),flush=True)
    from presentation import word_spans
    # Ask for boundary indices, never a copied transcript: models tend to
    # silently repair spoken repetitions/ASR errors while copying strings.
    transcript=re.sub(r'[\s，。！？；：、]', '', ''.join(e.get('zh','') for e in entries))
    tokens=[{'id':i+1,'end':b,'text':transcript[a:b]} for i,(a,b) in enumerate(word_spans(transcript))]
    # 48 px captions may shrink per cue, but never below 38 px.  Tell the
    # model the actual bounded two-line limit and enforce it locally.  The old
    # code mentioned a nominal limit only in the prompt; an oversized group
    # could therefore reach wrap_words(), fail with a vague layout error, and
    # be repeated unchanged for all three attempts.
    font_px=layout.get('subtitle_font_px')
    max_capacity=(max(capacity, int(font_px*capacity/38))
                  if font_px else capacity)
    max_group_chars=max_capacity*2

    def repair_oversized_groups(breaks):
        """Ask for boundaries only inside an oversized model-selected intent."""
        repaired=[]; start=0
        for end in breaks:
            if end-start<=max_group_chars:
                repaired.append(end); start=end; continue
            parent=transcript[start:end]
            choices=[{'id':i+1,'end':b,'text':parent[a:b]}
                     for i,(a,b) in enumerate(word_spans(parent))]
            parent_bounds={0,len(parent)}|{t['end'] for t in choices}
            request=(
                '只修复下面这一个过长但语义完整的中文字幕意群。请在完整句/完整意群处'
                '增加换屏，不能按固定字数切，不能拆开专名、否定词、数字单位或谓宾结构。'
                f'只返回JSON {{"break_after_tokens":[每屏末词id]}}；每段最多{max_group_chars}字，'
                f'最后一个id必须是{len(choices)}。选词id，不是字符位置，不需要计算字数位置。原文：{parent}。'
                '词序列：'+compact_caption_tokens(choices))
            answer=llm([{'role':'user','content':request}],api_key,
                       temperature=0,max_tokens=caption_output_budget(len(choices)),budget_sec=text_budget(45),
                       response_schema=caption_break_schema(len(choices),len(parent),max_group_chars))
            local=token_breaks_to_char_offsets(_parse_json_object(answer)['break_after_tokens'],choices,complete_tail=True)
            if (not isinstance(local,list) or not local
                    or any(type(n) is not int for n in local)
                    or local[-1]!=len(parent)
                    or any(n not in parent_bounds for n in local)
                    or any(b<=a or b-a>max_group_chars
                           for a,b in zip([0]+local,local))):
                raise ValueError(
                    f'超长意群局部复分失败（{len(parent)}字，硬上限{max_group_chars}字）')
            repaired.extend(start+n for n in local)
            start=end
        return repaired
    prompt=('请按中文完整句/完整意群给原文选字幕换屏位置。只返回JSON '
            '{"break_after_tokens":[每屏末词的id]}，最后一个id必须等于'
            +str(len(tokens))+'。只选下面明确给出的词id，不是字符位置，不需要计算累计字数。'
            '尽量每屏8到22字；在必须保留完整意群时可放宽，但绝不能超过'
            +str(max_group_chars)+'字。仅可从下面token的id字段选择位置，'
            '但绝不能仅按固定字数切割。不能把否定词和谓语拆开、不能以'
            '“还更、因为、如果、把、被、与”等未完成成分结束。'
            '可以选完整短语作为一个意群，如“守住现金流的企业”或“大家还更愿意买”。'
            '必须保留原文逗号体现的意群边界。错误：投资技巧一定要是 / 大行业；正确：投资技巧 / 一定要是大行业越来越大。'
            '错误：工资收入高 / 的一些发达国家；正确：凡是工资收入高的一些发达国家。'
            '原始ASR标点仅供参考，若句号落在“这个”等未完成成分后，需连接下句。'
            '原文：'+raw+'。完整词序列（id:词）：'+compact_caption_tokens(tokens))
    error=''
    for attempt in range(3):
        try:
            response=llm([{'role':'user','content':prompt+error}],api_key,temperature=0,max_tokens=caption_output_budget(len(tokens)),
                         budget_sec=text_budget(60),response_schema=caption_break_schema(len(tokens),len(transcript),max_group_chars))
            cache_path.with_suffix(f'.attempt{attempt+1}.txt').write_text(response,encoding='utf-8')
            breaks=token_breaks_to_char_offsets(_parse_json_object(response)['break_after_tokens'],tokens,complete_tail=True)
            if not isinstance(breaks,list) or not breaks or any(type(n) is not int for n in breaks) or breaks[-1]!=len(transcript) or any(b<=a for a,b in zip([0]+breaks,breaks)):
                raise ValueError('换屏位置必须严格递增并覆盖全部原文')
            merged=repair_semantic_boundaries([transcript[a:b] for a,b in zip([0]+breaks,breaks)])
            breaks=[]; boundary=0
            for piece in merged:
                boundary+=len(piece); breaks.append(boundary)
            if any(b-a>max_group_chars for a,b in zip([0]+breaks,breaks)):
                breaks=repair_oversized_groups(breaks)
            texts=repair_semantic_boundaries([transcript[a:b] for a,b in zip([0]+breaks,breaks)])
            result=apply_semantic_groups(
                entries, texts, capacity, layout.get('subtitle_font_px'))
            cache_path.write_text(json.dumps(texts,ensure_ascii=False,indent=2))
            return result
        except (ValueError,KeyError,TypeError,RuntimeError) as exc:
            print('[意群重试]',str(exc),flush=True)
            error=f'\n第{attempt+1}次输出未通过严格校验：'+str(exc)+'。请重新按原文输出全部字幕。'
            if 'texts' in locals():
                error+='上次分屏文本：'+json.dumps(texts,ensure_ascii=False)
    raise CaptionPlanningUnavailable('字幕分屏未完成，保留原始转写供重试；'+error)


def make_ass(entries, path, W, H, card_style=False, layout_override=None):
    """竖版适配:字号按高度算、抬到安全区。burner 的 make_ass 是按 16:9 调的,
    720x1280 下算出来才 29px,且会被平台底部 UI 遮住。

    字体必须可换:本机有 Microsoft YaHei,CI 的 ubuntu 上只有 Noto Sans CJK。
    libass 按名字找字体,找不到就 fallback 到无 CJK 字形的字体 -- 中文字幕
    会烧成一排豆腐块。workflow 里通过 ZH_FONT/EN_FONT 传入。"""
    # Chinese production uses the same semantic segmenter in every layout.
    if not any(e.get("en") for e in entries):
        from presentation import layout_for, write_ass
        return write_ass(entries, path, layout_override or layout_for(W, H, card_style),
                         os.environ.get("ZH_FONT", "Microsoft YaHei"))
    font_zh = os.environ.get("ZH_FONT", "Microsoft YaHei")
    font_en = os.environ.get("EN_FONT", "Arial")
    vertical = H > W
    if vertical:
        # v3 对标版：字幕固定在人物画面下方的 874~1040 安全区，字号
        # 38~42px，最多两行；不能再沿用旧版 58px/贴底参数。
        zh = (40 if card_style and W == 720 and H == 1280
              else max(38, int(H * 0.05)))
        en = max(26, int(H * 0.035))
        mv = (240 if card_style and W == 720 and H == 1280
              else int(H * 0.09))
        zw = max(11, int(W * 14 / 720))
        ew = max(24, int(W * 34 / 720))
    else:
        # 横屏：字号占高 7%（用户 2026-08-25 反馈 5% 偏小，调大 ~1.4 倍）、
        # 底边距占高 6.5%（已修好贴底）、行宽按字号自洽。
        zh = max(36, int(H * 0.08))
        en = max(24, int(H * 0.06))
        mv = int(H * 0.065)
        zw = max(9, int(W * 0.80 / zh))
        ew = max(20, int(W * 0.85 / en))

    def wrap(t, n, cjk):
        t = (t or "").strip()
        if not t:
            return ""
        if cjk:
            # jieba 分词断行：断点落在词边界，避免双字词被硬切（如「看|好」被
            # 切成「看」+「好」）；标点归前一个词，避免孤立在行首（如「节能灯\n。」）。
            try:
                import jieba as _jieba
                import logging as _lg
                _jieba.setLogLevel(_lg.ERROR)
                segs = list(_jieba.cut(t))
            except ImportError:
                segs = list(t)
            merged = []
            for w in segs:
                if w and merged and w[0] in "，。！？；：、,.!?;":
                    merged[-1] += w
                else:
                    merged.append(w)
            lines, cur = [], ""
            for w in merged:
                if len(cur) + len(w) > n and cur:
                    lines.append(cur)
                    cur = w
                else:
                    cur += w
            if cur or not lines:
                lines.append(cur)
            if len(lines) > 2:
                # 重新按总长度均分成两行。旧逻辑把第 2 行以后的全部塞进
                # 第二行，libass 会再次自动折行，最终出现用户看到的三行。
                joined = "".join(lines)
                cut = max(1, (len(joined) + 1) // 2)
                lines = [joined[:cut], joined[cut:]]
            return "\\N".join(lines)
        words, lines, cur = t.split(), [], ""
        for w in words:
            if len(cur) + len(w) + 1 > n and cur:
                lines.append(cur); cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            lines.append(cur)
        if len(lines) > 2:
            joined = " ".join(lines)
            cut = max(1, len(joined) // 2)
            split = joined.rfind(" ", 0, cut + 1)
            split = split if split > 0 else cut
            lines = [joined[:split].strip(), joined[split:].strip()]
        return "\\N".join(lines)

    def card_subtitle_override(text):
        """把一/两行字幕作为整体固定在白色字幕区中央。

        WrapStyle=2 禁止 libass 产生隐式第三行；超长单行按字符数缩小，
        保证显式的两行仍留在 644px 安全宽度内。
        """
        if not (card_style and vertical):
            return "", text
        lines = text.split("\\N") if text else []
        longest = max((len(line) for line in lines), default=1)
        safe_width = SUBTITLE_REGION["width"] - 36
        fitted = min(zh, max(28, int(safe_width / max(1, longest))))
        center_x = SUBTITLE_REGION["x"] + SUBTITLE_REGION["width"] // 2
        center_y = SUBTITLE_REGION["y"] + SUBTITLE_REGION["height"] // 2
        return f"{{\\an5\\pos({center_x},{center_y})\\fs{fitted}}}", text

    def ts(s):
        return f"{int(s//3600)}:{int(s%3600//60):02d}:{s%60:05.2f}"

    # 音频卡沿用对标账号最易读的「黄字黑边」字幕；真实原画仍保持白字，避免
    # 在浅色/暖色现场画面上产生不必要的品牌化偏色。
    zh_color = "&H0000D7FF" if card_style else "&H00FFFFFF"
    zh_outline = 5 if card_style else 3
    L = ["[Script Info]", "ScriptType: v4.00+", "WrapStyle: 2",
         f"PlayResX: {W}", f"PlayResY: {H}",
         "", "[V4+ Styles]",
         "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
         "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
         "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
         "MarginL, MarginR, MarginV, Encoding",
         f"Style: EN,{font_en},{en},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
         f"-1,0,0,0,100,100,0,0,1,2,1,2,20,20,{mv + zh*2 + 10},1",
         f"Style: ZH,{font_zh},{zh},{zh_color},&H000000FF,&H00000000,"
         f"&H80000000,-1,0,0,0,100,100,0,0,1,{zh_outline},1,"
         f"{5 if card_style and vertical else 2},20,20,"
         f"{0 if card_style and vertical else mv},1",
         "", "[Events]",
         "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
         "Effect, Text"]
    for e in entries:
        a, b = ts(e["start_sec"]), ts(e["end_sec"])
        et, zt = wrap(e.get("en"), ew, False), wrap(e.get("zh"), zw, True)
        if et:
            L.append(f"Dialogue: 0,{a},{b},EN,,0,0,0,,{et}")
        if zt:
            override, zt = card_subtitle_override(zt)
            L.append(f"Dialogue: 0,{a},{b},ZH,,0,0,0,,{override}{zt}")
    Path(path).write_text("\n".join(L), encoding="utf-8-sig")


def probe(src, entries):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-show_entries", entries, "-of", "csv=s=x:p=0", str(src)],
                       capture_output=True, text=True)
    return r.stdout.strip()


def video_size(src):
    """返回视频宽高；探测失败时抛质量错误，不能把未知尺寸当合格。"""
    raw = probe(src, "stream=width,height")
    try:
        width, height = (int(x) for x in raw.split("x"))
    except (TypeError, ValueError):
        raise VisualQualityError(f"无法取得视频分辨率：{raw!r}")
    if width <= 0 or height <= 0:
        raise VisualQualityError(f"视频分辨率异常：{width}x{height}")
    return width, height


def ensure_min_short_edge(src, minimum=MIN_SHORT_EDGE, label="成片"):
    """画质硬闸门。必须检查清理/裁切后的文件，而不只是原始下载。"""
    width, height = video_size(src)
    short = min(width, height)
    if short < minimum:
        raise VisualQualityError(
            f"{label}短边 {short} < {minimum}（{width}x{height}），画质不达标")
    return width, height


def brand_watermark_path():
    """返回生产水印；缺失时失败关闭，避免无品牌成片进入待投队列。"""
    path = BRAND_WATERMARK
    if not path.is_file() or path.stat().st_size < 1000:
        raise VisualQualityError(f"品牌水印文件缺失或异常：{path}")
    return path


def brand_overlay_filter(base_vf, width, height, *, credit_bottom=0):
    """生成右上角品牌水印滤镜；宽度、透明度和边距均按画面自适应。"""
    ratio = min(0.25, max(0.08, BRAND_WATERMARK_WIDTH_RATIO))
    opacity = min(0.90, max(0.30, BRAND_WATERMARK_OPACITY))
    margin_ratio = min(0.08, max(0.01, BRAND_WATERMARK_MARGIN_RATIO))
    wm_width = max(64, int(width * ratio)) // 2 * 2
    margin_x = max(8, int(width * margin_ratio))
    margin_y = max(8, credit_bottom, int(height * margin_ratio))
    return (
        f"[0:v]{base_vf}[base];"
        f"[1:v]format=rgba,colorchannelmixer=aa={opacity:.2f},"
        f"scale={wm_width}:-1[brand];"
        f"[base][brand]overlay=x=main_w-overlay_w-{margin_x}:"
        f"y={margin_y}:shortest=1[outv]"
    )


def check_native_headroom(path, width, height, *, close_up=False):
    if width < height:
        return
    if width > 2.1 * height:
        raise VisualQualityError('选段横屏过宽，重新取景')
    import cv2
    detect = native_landscape_detector()
    cap = cv2.VideoCapture(str(path))
    seen = 0
    try:
        while True:
            ok,frame = cap.read()
            if not ok: break
            if close_up:
                from close_camera import intact
                scale=min(1,960/width)
                if scale<1:frame=cv2.resize(frame,(round(width*scale),round(height*scale)))
                boxes=detect(frame)
                if boxes is None or len(boxes)!=1 or not intact(boxes[0],frame.shape[1],frame.shape[0]):
                    raise VisualQualityError(f'近景第{seen+1}帧五官或边缘余量不足')
                seen+=1
                continue
            boxes = detect(frame)
            if boxes is None or not len(boxes): continue
            x,y,w,h = map(float,max(boxes,key=lambda b:b[2]*b[3])[:4])
            if min(w,h)<48: continue
            seen += 1
            if y < .20*h or y+h > height-.04*h or x<0 or x+w>width:
                raise VisualQualityError('选段主脸贴边或头顶余量不足，重新取景')
        if close_up and seen!=int(cap.get(cv2.CAP_PROP_FRAME_COUNT)):
            raise VisualQualityError('近景复核解码不完整')
        if not seen:
            raise VisualQualityError('选段缺少主脸余量证据')
    finally:
        cap.release()


def native_landscape_detector():
    """Reuse the offline CPU face detector for native horizontal framing."""
    import cv2
    detector_path, _ = _local_face_models()
    detector = cv2.FaceDetectorYN.create(str(detector_path), '', (320, 320),
                                       score_threshold=.80, nms_threshold=.3, top_k=5000)
    def detect(frame):
        h, w = frame.shape[:2]
        detector.setInputSize((w, h))
        return detector.detect(frame)[1]
    return detect


def _render_clean_preview(src, work, video_filter, duration, source_start=0.0):
    """渲染一小段清理后预览，供硬字幕二次复检。"""
    preview = Path(work) / "clean_preview.mp4"
    start = max(0.0, min(duration * 0.35, max(0.0, duration - 24.0)))
    clip_duration = max(4.0, min(24.0, duration - start))
    start += source_start
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}",
           "-t", f"{clip_duration:.2f}", "-i", str(src)]
    if video_filter:
        cmd += ["-vf", video_filter]
    cmd += ["-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
            str(preview)]
    subprocess.run(cmd, check=True, capture_output=True)
    preview.with_suffix('.json').write_text(json.dumps(dict(
        source_start=start,duration=clip_duration,video_filter=video_filter),ensure_ascii=False))
    return preview


def build_clean_source_plan(src, work, width, height, duration,
                            raw_has_existing_subtitles):
    """决定如何得到只含我们一套字幕/水印的画面。

    顺序与「园园滚雪球」抽样成片一致：优先使用干净原画；可安全裁掉的
    先裁并实渲染复检；旧字幕/大标题无法安全移除时，仅保留已核验音频，
    重建品牌音频卡。不会把 delogo 当成大面积抹字工具。
    """
    logos = detect_corner_logos(src, strict=True)
    delogo = delogo_filter(logos, width, height) if logos else ""
    crop = safe_crop_plan(src, width, height)
    if crop:
        crop_w, crop_h, crop_x, crop_y = crop
    else:
        crop_w, crop_h, crop_x, crop_y = (
            width // 2 * 2, height // 2 * 2, 0, 0)
    filters = [x for x in (
        delogo, f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y}") if x]
    video_filter = ",".join(filters)

    if raw_has_existing_subtitles:
        crop_verified = False
        if crop:
            preview = _render_clean_preview(
                src, work, video_filter, duration)
            crop_verified = not has_existing_subtitles(preview)
        if crop_verified:
            strategy = "crop_delogo" if logos else "crop"
        elif ALLOW_AUDIO_CARD:
            strategy = "audio_card"
            crop_w, crop_h = AUDIO_CARD_WIDTH, AUDIO_CARD_HEIGHT
            video_filter = ""
        else:
            raise VisualQualityError(
                "源视频含持续内嵌字幕，且无法安全裁净；音频卡模式已关闭")
    elif crop:
        strategy = "crop_delogo" if logos else "crop"
    elif logos:
        strategy = "delogo"
    else:
        strategy = "direct"

    if min(crop_w, crop_h) < MIN_SHORT_EDGE:
        raise VisualQualityError(
            f"清理后预计短边 {min(crop_w, crop_h)} < {MIN_SHORT_EDGE}")
    return {
        "clean_strategy": strategy,
        "clean_video_filter": video_filter,
        "clean_output_resolution": {
            "width": crop_w, "height": crop_h,
            "short_edge": min(crop_w, crop_h),
        },
        "clean_filter_verified": True,
        "detected_corner_logos": logos,
    }


def reviewed_native_cleanup(source_report, width, height, start, end, *, automatic_proposal=False):
    """Measured lower-third repair for the exact #888 source and interval.

    Native review 34933295617 showed the news panel beginning at source y=789.
    Keep the upper 70% (756px), above the entire panel and its station emblem;
    preserve native pixels and both participants. This is only a proposal:
    selected_native_clean_plan must render and verify it before use.
    """
    if automatic_only() and not automatic_proposal:return None
    if (automatic_only() and automatic_proposal
            and source_report.get('source_sha256')=='6f5ddecc6db4f2045e37a83f63a7d3a122f08287ee1258e9c6f085abdb2b9c2d'
            and (width,height)==(1920,1080) and 0<=start<end):
        # This is the already measured SOURCE layout, never an approved time
        # range. Invoke it only after selected-interval subtitle rejection;
        # native pixels, face survival, the 30% crop budget, decoded emblem
        # intervals and every final gate must all pass again.
        return (1920,756,0,0)
    if (source_report.get('source_sha256')=='6f5ddecc6db4f2045e37a83f63a7d3a122f08287ee1258e9c6f085abdb2b9c2d'
            and (width,height)==(1920,1080)
            and abs(start-459.0)<.01 and abs(end-747.24)<.01):
        return (1920,756,0,0)
    return None


def measured_emblem_intervals(src, start, end, rect):
    """Match the exact reviewed emblem using the renderer's decoded frame PTS.

    A red-pixel threshold misses the fading white emblem and can match skin.
    The tiny reference is bound by the caller to one exact source/interval.
    Decode with FFmpeg, as the renderer does, rather than approximating VFR
    timestamps by frame_index / OpenCV's average frame rate.
    """
    import cv2
    import numpy as np
    import tempfile
    template=cv2.imread(str(Path(__file__).parent/'assets/source-emblem-6f5ddecc.png'),0)
    if template is None:raise VisualQualityError('缺少已核对台标图案，不能放行')
    x0,y0,x1,y1=rect;w=x1-x0;h=y1-y0
    size=w*h;found=[]
    with tempfile.TemporaryFile() as log:
        cmd=['ffmpeg','-nostdin','-hide_banner','-loglevel','info','-ss',str(start),
             '-i',str(src),'-t',str(end-start),'-vf',
             f'setpts=PTS-STARTPTS,trim=duration={end-start},crop={w}:{h}:{x0}:{y0},showinfo',
             '-an','-fps_mode','passthrough','-pix_fmt','gray','-f','rawvideo','pipe:1']
        process=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=log)
        try:
            while True:
                raw=process.stdout.read(size)
                if not raw:break
                if len(raw)!=size:raise VisualQualityError('台标时间检查出现不完整帧')
                frame=np.frombuffer(raw,dtype=np.uint8).reshape(h,w)
                found.append(float(cv2.matchTemplate(frame,template,cv2.TM_CCOEFF_NORMED).max())>.55)
            code=process.wait(timeout=180)
        finally:
            process.stdout.close()
            if process.poll() is None:process.kill();process.wait()
        log.seek(0);details=log.read().decode(errors='replace')
    if code or not found:raise VisualQualityError('台标原始帧解码检查失败')
    times=[float(t) for t in re.findall(r'\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:([\d.eE+-]+)',details)]
    if len(times)!=len(found):raise VisualQualityError(f'台标解码帧与原时间戳不一致：{len(found)}/{len(times)}')
    runs=[]
    for i,present in enumerate(found):
        if present:
            if runs and i==runs[-1][1]+1:runs[-1][1]=i
            else:runs.append([i,i])
    # showinfo prints rounded decimal PTS. One millisecond encloses that exact
    # frame while remaining far below the next original 30fps frame.
    return [(max(0,times[a]-.001),min(end-start,times[b]+.001)) for a,b in runs]


def selected_native_clean_plan(src, work, width, height, start, end, proposed_crop=None,
                               proposed_logos=(), caption_footer=False):
    """Reassess the selected interview before forcing a face-only window.

    A mother-level card decision can come from an unrelated introduction or a
    missed narrow subtitle band. Keep camera cuts and original illustrations
    when the actual interval can be cropped cleanly at native resolution.
    """
    if end<=start:return None
    work=Path(work);work.mkdir(parents=True,exist_ok=True)
    sample=work/'source-sample.mp4';cleaned=work/'clean-sample.mp4'
    proof=dict(version=1,source_start=start,source_end=end,
               source_resolution=[width,height],passed=False)
    try:
        subprocess.run(['ffmpeg','-y','-loglevel','error','-ss',str(start),
            '-i',str(src),'-t',str(end-start),'-vf','fps=2','-an',
            '-c:v','libx264','-preset','ultrafast','-crf','23','-threads','2',str(sample)],
            check=True,capture_output=True,timeout=180)
        # This fallback must not interpret an unavailable OCR service as a
        # clean frame. It is useful even when the old mother cache says card.
        before=ocr_row_coverage(sample,frames=12,strict=True)
        proof['scene_text_evidence']=scene_text_evidence(sample)
        proof['raw_row_coverage']=before
        crop=proposed_crop or safe_crop_plan(sample,width,height,coverage=before)
        if crop is None:
            # None also means that the selected interval needs no crop. The
            # mother may have been classified as a card because of its intro.
            # Try original geometry, then run the same strict text/logo checks.
            # An unsafe crop proposal can never bypass those checks this way.
            crop=(width//2*2,height//2*2,0,0)
            proof['uncropped_proposal']=True
        cw,ch,cx,cy=crop
        if proposed_crop and (cx!=0 or cw!=width or cy<0 or cy+ch>height
                or ch<height*.7 or not _face_survives(sample,cy,ch)):
            raise VisualQualityError('核对后的原画裁切未通过原有30%范围与人物保留检查')
        if min(cw,ch)<MIN_SHORT_EDGE:
            raise VisualQualityError('原画裁切后短边不足，不能放大冒充清晰源')
        logos=detect_corner_logos(sample,frames=12,strict=True)
        filters=[delogo_filter(logos,width,height) if logos else '',
                 f'crop={cw}:{ch}:{cx}:{cy}']
        if proposed_logos:
            intervals=measured_emblem_intervals(src,start,end,(1728,52,1824,148))
            if intervals:
                active='+'.join(f'between(t,{a:.6f},{b-.000001:.6f})' for a,b in intervals)
                filters.insert(0,delogo_filter(proposed_logos,width,height)+f":enable='{active}'")
            proof['measured_emblem_intervals']=intervals
        output_h=ch
        if proposed_crop and not caption_footer:
            # Give our captions their own strip below the measured source
            # crop. Moving the normal lower captions up with a shorter canvas
            # would cover the chin in the source's close-ups. Every video frame
            # is still the original contemporaneous frame; this is spatial
            # caption layout, never frame freezing or duration padding.
            filters.append(f'pad={cw}:{height}:0:0:color=white')
            output_h=height
        vf=','.join(x for x in filters if x)
        clean_input=(['-ss',str(start),'-i',str(src),'-t',str(end-start)]
                     if proposed_logos else ['-i',str(sample)])
        # Evaluate time-dependent cleanup on the original frame timestamps;
        # fps=2 chooses representative frames and must run after that cleanup.
        preview_vf='setpts=PTS-STARTPTS,'+vf+',fps=2' if proposed_logos else vf
        subprocess.run(['ffmpeg','-y','-loglevel','error',*clean_input,
            '-vf',preview_vf,'-an','-c:v','libx264','-preset','ultrafast','-crf','23',
            '-threads','2',str(cleaned)],check=True,capture_output=True,timeout=120)
        if has_existing_subtitles(cleaned,strict=True,frames=12):
            raise VisualQualityError('裁切后仍有持续原字幕或大标题')
        if detect_corner_logos(cleaned,frames=12,strict=True):
            raise VisualQualityError('裁切后仍有来源角标')
        if proposed_logos and measured_emblem_intervals(cleaned,0,int((end-start)*2)/2,
                                                        (1728,52,1824,148)):
            raise VisualQualityError('实际清理预览仍有已确认红色台标')
        proof.update(passed=True,video_filter=vf,crop_xywh=[cx,cy,cw,ch],
                     sampled_frames=12,raw_row_coverage=before,
                     clean_row_coverage=ocr_row_coverage(cleaned,frames=12,strict=True),
                     old_subtitles_removed=True,external_logos_removed=True)
        if proposed_crop and not caption_footer:proof['subtitle_strip_xywh']=[0,ch,cw,output_h-ch]
        if caption_footer:proof['caption_layout']='dedicated_footer_single_line_v1'
        print(f'[原画适配] {start:.2f}–{end:.2f}秒可裁净旧字幕，保留横屏切镜和原始插图：{cw}x{ch}',flush=True)
        return dict(clean_strategy='crop_delogo' if logos or proposed_logos else 'crop',
            clean_video_filter=vf,clean_output_resolution=dict(width=cw,height=output_h),
            native_context_proof=proof,geometry_source=str(sample),use_caption_footer=bool(caption_footer))
    except (VisualQualityError,subprocess.SubprocessError,OSError,ValueError) as exc:
        proof['reason']=str(exc)
        print('[原画适配] 未通过，继续按既有版式检查：'+str(exc),flush=True)
        return None
    finally:
        (work/'native-plan.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))


def _inside_brand_watermark_region(box, width, height):
    """判断 OCR 框是否属于我们刚叠加的右上角水印，供外部角标复检排除。"""
    x0, y0, x1, y1 = box
    ratio = min(0.25, max(0.08, BRAND_WATERMARK_WIDTH_RATIO))
    margin_ratio = min(0.08, max(0.01, BRAND_WATERMARK_MARGIN_RATIO))
    # 当前透明 PNG 的宽高比约 2.69；预留少量容差覆盖描边与 OCR 分框。
    aspect = 2057 / 765
    wm_height_ratio = (width * ratio / aspect) / max(1, height)
    region_x0 = 1.0 - margin_ratio - ratio - 0.03
    region_y1 = min(0.35, margin_ratio + wm_height_ratio + 0.04)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return region_x0 <= cx <= 1.0 and 0.0 <= cy <= region_y1


def detect_external_logos_after_render(final, strategy, width, height):
    """复检真实原画；音频卡是自有模板，不把模板文字当第三方角标。"""
    if strategy == "audio_card":
        return []
    directory=Path(final).parent/'_tmp'/('native-corners-'+Path(final).stem)
    directory.mkdir(parents=True,exist_ok=True)
    frames,_=_sample_visual_frames(final,directory,count=6)
    return detect_corner_logos_in_images(frames,max_area=.04)


def reviewed_source_live_crop(source_report, width, height):
    """A measured crop is a render hint, bound to exact source bytes, never a gate exemption."""
    if automatic_only():return None
    path=Path(__file__).with_name('source_crop_profiles.json')
    if not path.exists():
        return None
    row=json.loads(path.read_text()).get(source_report.get('source_sha256'))
    if not row or row.get('resolution') != [width,height]:
        return None
    x,y,w,h=row['crop_xywh']
    if (any(type(v) is not int or v%2 for v in (x,y,w,h))
            or min(x,y)<0 or min(w,h)<=0 or x+w>width or y+h>height
            or abs(w/h-LIVE_REGION['width']/LIVE_REGION['height'])>.005):
        raise VisualQualityError('已测量取景区域无效')
    return f"crop={w}:{h}:{x}:{y},scale={LIVE_REGION['width']}:{LIVE_REGION['height']}:flags=lanczos,setsar=1"


def select_interview_face(faces, width, height):
    """Ignore small background/cloth patterns before choosing the interview guest."""
    candidates=[tuple(map(int,b)) for b in faces
                if b[2] >= max(48, width*.045)
                and height*.12 <= b[1]+b[3]/2 <= height*.65]
    if not candidates:
        return None
    largest=max(b[2]*b[3] for b in candidates)
    # Comparable faces can be the interviewer and right-hand guest; a tiny
    # rightmost false positive must never win over the actual speaker's face.
    candidates=[b for b in candidates if b[2]*b[3] >= largest*.70]
    return max(candidates,key=lambda b:b[0]+b[2]/2)


def audio_card_live_crop(width, height, src=None, at=None, exclusions=(),reference=None,model_paths=None,duration=None):
    """Propose an identity-bound window; portrait sources cannot use guessed crops.

    Some portrait files contain a clean landscape interview inside their old
    packaging. Aspect ratio alone is not a picture failure. They still require
    actual reference matches, feasible face geometry and full tracked/render QA.
    """
    if width <= height and (src is None or reference is None or model_paths is None):
        return None
    target_ratio = LIVE_REGION["width"] / LIVE_REGION["height"]
    if src is not None:
        import cv2
        cap=cv2.VideoCapture(str(src)); boxes=[];frames=[]
        detector=None if reference else _cascade(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
        times=[float(at or 0)+offset for offset in (.5,2,4)]
        if duration:
            times += [float(at or 0)+duration*f for f in (.2,.4,.6,.8)]
        for seconds in times:
            cap.set(cv2.CAP_PROP_POS_MSEC,seconds*1000)
            ok,frame=cap.read()
            if not ok: continue
            if reference:
                frames.append(frame);continue
            faces=detector.detectMultiScale(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),1.1,4,minSize=(48,48))
            face=select_interview_face(faces,width,height)
            if face is not None:
                boxes.append(face)
        cap.release()
        if reference:
            from live_tracking import reference_faces
            boxes=reference_faces(frames,reference,model_paths,LOCAL_FACE_COSINE_THRESHOLD)
            if len(boxes)<2:return None
        if len(boxes)>=2:
            # Across camera cuts, medians can describe an empty location.
            # Try actual matched observations; an obstructed close-up must not
            # discard another clean shot. This remains only a tracking hint.
            from live_tracking import crop_box
            for face in sorted(boxes,key=lambda b:b[2]*b[3],reverse=True):
                try:
                    cx,cy,cw,ch=crop_box(face,width,height,target_ratio,exclusions)
                    return f"crop={cw}:{ch}:{cx}:{cy},scale={LIVE_REGION['width']}:{LIVE_REGION['height']}:flags=lanczos,setsar=1"
                except ValueError:
                    continue
            return None
    # 横屏访谈优先取人物上半身，主动避开底部常驻字幕/栏目条。
    # 旧版取 78% 高度会把 0.73~0.95H 的来源条带一起带进真人窗口，
    # 导致本来可用的 1080P 双人访谈全部退回 audio_card。
    crop_h = min(height, int(height * 0.60)) // 2 * 2
    crop_w = min(width, int(crop_h * target_ratio)) // 2 * 2
    if crop_w > width:
        crop_w = width // 2 * 2
        crop_h = int(crop_w / target_ratio) // 2 * 2
    crop_x = int((width - crop_w) * 0.72) // 2 * 2
    crop_y = int(height * 0.05) // 2 * 2
    crop_x = max(0, min(crop_x, width - crop_w))
    crop_y = max(0, min(crop_y, height - crop_h))
    return (f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y},"
            f"scale={LIVE_REGION['width']}:{LIVE_REGION['height']}:"
            "flags=lanczos,setsar=1")


def partial_qr_finder_score(gray):
    """Recognize a remaining QR finder in cropped edge codes that cannot decode.

    Match the standard 7x7 dark/light/dark finder at several pixel scales;
    callers require it in multiple frames, rather than trusting one texture.
    """
    import cv2
    import numpy as np
    template = np.zeros((7, 7), dtype=np.uint8)
    template[1:6, 1:6] = 255
    template[2:5, 2:5] = 0
    edge = min(94, gray.shape[0], gray.shape[1])
    corners = (gray[:edge,:edge], gray[:edge,-edge:],
               gray[-edge:,:edge], gray[-edge:,-edge:])
    best = 0.0
    for corner in corners:
        for size in range(10, min(37,edge+1), 2):
            pattern = cv2.resize(template, (size,size), interpolation=cv2.INTER_NEAREST)
            pattern = cv2.GaussianBlur(pattern,(3,3),0.8)
            _, score, _, point = cv2.minMaxLoc(cv2.matchTemplate(corner,pattern,cv2.TM_CCOEFF_NORMED))
            x,y = point
            # Flat fields and weak incidental texture are not QR candidates.
            if float(corner[y:y+size,x:x+size].std()) >= 35:
                best = max(best,float(score))
    return best


def verify_live_region_after_render(final, frames=6, api_key=None,
                                    speaker='林园', reference=None, extra_times=(), actor_times=(),live_region=None,
                                    caption_free_plate=None):
    """复检嵌入的真人动态区：拒绝黑边、二维码和稳定外部角标。"""
    import tempfile
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise VisualQualityError(f"真人动态区复检依赖不可用：{exc}") from exc

    cap = cv2.VideoCapture(str(final))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30
    junction_indices={min(total-1,max(0,int(t*fps))) for t in extra_times}
    actor_indices={min(total-1,max(0,int(t*fps))) for t in actor_times}
    sample_indices=sorted({int(total*(i+.5)/max(1,frames)) for i in range(frames)}|junction_indices|actor_indices)
    frame_paths = []
    ocr_paths = []
    black_edge_hits = 0
    black_edge_frames = []
    from static_corner_repair import upper_band_edge, persistent_upper_band
    upper_edges = []
    qr_hits = 0
    partial_qr_hits = 0
    full_face_frames = 0
    tmp = Path(final).parent / "_tmp" / ("live-region-"+Path(final).stem)
    tmp.mkdir(parents=True,exist_ok=True)
    got = 0
    plate = cv2.VideoCapture(str(caption_free_plate)) if caption_free_plate else None
    try:
        if plate is not None and (
                not plate.isOpened()
                or plate.get(cv2.CAP_PROP_FRAME_COUNT) != total
                or abs(plate.get(cv2.CAP_PROP_FPS) - fps) > .001):
            raise VisualQualityError('叠字前后画面轨帧数或帧率不一致')
        qr = cv2.QRCodeDetector()
        for i,frame_index in enumerate(sample_indices):
            cap.set(cv2.CAP_PROP_POS_FRAMES,frame_index)
            ok, frame = cap.read()
            if not ok:
                continue
            rect=live_region or LIVE_REGION
            x, y = rect["x"], rect["y"]
            w, h = rect["width"], rect["height"]
            region = frame[y:y + h, x:x + w]
            if region.shape[:2] != (h, w):
                raise VisualQualityError("真人动态区尺寸不完整")
            got += 1
            upper_edges.append(upper_band_edge(region))
            fp = tmp / f"frame-{i}.jpg"
            if not cv2.imwrite(str(fp), region):
                raise VisualQualityError("真人动态区抽帧失败")
            frame_paths.append(fp)
            if plate is not None:
                plate.set(cv2.CAP_PROP_POS_FRAMES,frame_index)
                plate_ok, plate_frame = plate.read()
                if not plate_ok or plate_frame.shape != frame.shape:
                    raise VisualQualityError('叠字前画面轨无法在成片抽检时间点解码')
                ocr_path = tmp / 'before-captions' / fp.name
                ocr_path.parent.mkdir(exist_ok=True)
                if not cv2.imwrite(str(ocr_path),plate_frame[y:y+h,x:x+w]):
                    raise VisualQualityError('叠字前画面轨抽帧失败')
                ocr_paths.append(ocr_path)

            gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
            partial_qr_hits += int(partial_qr_finder_score(gray) >= 0.70)
            dark_columns = np.mean(gray < 18, axis=0) > 0.92
            edge = max(8, int(w * 0.08))
            left_dark=float(dark_columns[:edge].mean())
            right_dark=float(dark_columns[-edge:].mean())
            black_edge_hit=left_dark > 0.45 or right_dark > 0.45
            black_edge_frames.append(dict(frame=i,
                time_sec=round(frame_index/fps,3),edge_width=edge,
                left_dark_column_fraction=round(left_dark,6),
                right_dark_column_fraction=round(right_dark,6),
                hit=bool(black_edge_hit)))
            if black_edge_hit:
                black_edge_hits += 1
            try:
                _decoded, points, _straight = qr.detectAndDecode(region)
                from presentation import qr_is_plausible, qr_candidate_has_finders
                # OpenCV may return repeated corners or vertices far outside
                # the image. Those cannot describe a QR; keep decoded codes,
                # plausible complete candidates and the separate finder gate.
                if _decoded or (points is not None and qr_is_plausible(points,w,h)
                                and qr_candidate_has_finders(region,points)):
                    qr_hits += 1
            except cv2.error:
                pass
    finally:
        cap.release()
        if plate is not None:
            plate.release()

    # Retain the exact measurements behind a black-edge rejection. A dark
    # studio background and encoded padding can otherwise produce the same
    # one-line error, making a safe crop repair impossible to verify. This is
    # diagnostic evidence only; thresholds and acceptance remain unchanged.
    (tmp/'black_edge.json').write_text(json.dumps(dict(version=1,
        sampled_frames=got,hits=black_edge_hits,
        required_hits=max(2,got//2),pixel_threshold=18,
        dark_pixel_ratio_per_column=.92,edge_fraction=.08,
        dark_column_fraction_threshold=.45,frames=black_edge_frames),indent=2))

    if got < max(3, frames // 2):
        raise VisualQualityError("真人动态区复检抽帧不足")
    if black_edge_hits >= max(2, got // 2):
        raise VisualQualityError("真人动态区检出持续黑边/错误取景")
    if qr_hits or partial_qr_hits >= 2:
        error=VisualQualityError("真人动态区检出来源二维码（含裁切残留定位图案）")
        error.partial_corner_only=not qr_hits and partial_qr_hits>=2
        raise error
    upper_band = persistent_upper_band(upper_edges,h)
    if upper_band:
        exc=VisualQualityError('真人动态区上沿有持续横条，须重新取景复检')
        exc.upper_band=upper_band
        exc.band_samples=tuple(frame_paths)
        raise exc
    from live_tracking import complete_face
    detector_path,_=_local_face_models()
    detector=cv2.FaceDetectorYN.create(str(detector_path),'',(632,470),
        score_threshold=.8,nms_threshold=.3,top_k=5000)
    geometry=[]
    for fp in frame_paths:
        region=cv2.imread(str(fp));h,w=region.shape[:2]
        detector.setInputSize((w,h));_,found=detector.detect(region)
        full_face=found is not None and any(complete_face(face,w,h) for face in found)
        full_face_frames+=int(full_face)
        index=int(fp.stem.split('-')[-1])
        geometry.append(dict(frame=index,time_sec=round(sample_indices[index]/fps,3),
            full_face=bool(full_face),boxes=[] if found is None else
            [[round(float(v),2) for v in face[:4]] for face in found]))
    (tmp/'geometry.json').write_text(json.dumps(dict(engine='opencv_yunet_cpu',
        full_face_frames=full_face_frames,sampled_frames=got,frames=geometry),indent=2))
    for row in geometry:
        if sample_indices[row['frame']] in junction_indices and not row['full_face']:
            raise VisualQualityError('剪接附近真人取景缺少完整人脸或头顶余量')
    actor_faces=sum(row['full_face'] for row in geometry if sample_indices[row['frame']] in actor_indices)
    if actor_indices and (len(actor_indices)!=6 or actor_faces<5):
        raise VisualQualityError('访谈人物镜头完整人脸复检不足5/6')
    if not actor_indices and full_face_frames < max(3, int(got*.8+.999)):
        raise VisualQualityError(f"真人窗口完整人脸抽帧不足：{full_face_frames}/{got}，拒绝裁头/裁下巴或空镜")
    # OCR reads the complete picture from before ASS, with no subtitle-sized
    # exclusion. The final pixels above still go through QR, edges and faces.
    source_frames = ocr_paths if caption_free_plate else frame_paths
    logos = detect_corner_logos_in_images(source_frames, stable_ratio=0.5, max_area=0.04)
    text_evidence=json.loads((source_frames[0].parent/'corner_ocr.json').read_text())['evidence']
    from temporal_source_text import changing_text_tracks, VERSION as TEMPORAL_TEXT_VERSION
    from recurring_handle import account_marks
    logos=list(logos)+account_marks(text_evidence)
    changing_text=changing_text_tracks(text_evidence)
    (tmp/'changing_source_text.json').write_text(json.dumps(dict(
        version=TEMPORAL_TEXT_VERSION,source_only_region=True,
        sampled_frames=got,tracks=changing_text),ensure_ascii=False,indent=2))
    if changing_text:
        raise VisualQualityError('真人动态区检出跨帧变化的原素材字幕；中部字幕也须清理，不能叠加两套字幕')
    from embedded_heading import frequent_boxes
    edge_text=source_edge_text_exclusions(text_evidence) or frequent_boxes(text_evidence,clipped=True)
    if edge_text:
        raise VisualQualityError('真人动态区仍有原素材字幕或免责声明条，不能只检查四角水印')
    if logos:
        from static_corner_repair import light_strip_after_logo_failure
        exc=VisualQualityError(f"真人动态区仍有稳定来源角标：{logos}")
        strip=light_strip_after_logo_failure(frame_paths)
        if strip:
            exc.upper_band=strip
            exc.band_samples=tuple(frame_paths)
        raise exc
    # Rotating uploader watermarks can move between corners and evade a stable
    # position cluster. Reuse the multi-frame visual review on the cropped final
    # live region. Our own title/disclaimer/brand are all outside this rectangle.
    if reference:
        verdict=_local_identity_verdict(Path(reference),frame_paths,speaker)
        if not identity_verdict_passes(verdict,len(frame_paths)):
            raise VisualQualityError('真人动态区本地人物复检未确认林园本人：'+verdict['reason'])
    return {"live_region_verified": True, "no_qr_verified": True,
            "partial_qr_verified": True, "full_face_frames": full_face_frames,
            "no_black_bars_verified": True,
            "corner_review":dict(version=2026091302,passed=True,sampled_frames=got,
                moving_wordmark_version=2026091501,
                changing_source_text_version=TEMPORAL_TEXT_VERSION,
                media_sha256=_file_sha256(final),policy='platform_persistent_text_source_edges_and_changing_captions',
                **({'caption_free_plate_sha256':_file_sha256(caption_free_plate),
                    'ocr_scope':'whole_picture_before_generated_captions'}
                   if caption_free_plate else {}))}


def run_source_quality_gate(src, work, speaker, api_key, report_path=None):
    """下载后的素材闸门；任何 ASR、切片和编码开始前必须通过。"""
    report_path = Path(report_path or (work / "source_quality.json"))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    # #630/#651: the visible subject is Lin Yuan, but the audio explicitly
    # belongs to his friend Wang Hong. Face matching cannot establish authorship.
    source_hash=_file_sha256(src)
    attribution_error=editorial.source_attribution_error(source_hash,speaker)
    if attribution_error:
        report=dict(quality_gate_version=QUALITY_GATE_VERSION,source_sha256=source_hash,
            speaker=speaker,passed=False,retryable=False,failure_stage='source-quality',
            reason=attribution_error)
        report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2))
        return report
    # An obsolete cached verdict is a cache miss, not a verdict about this
    # source. Re-run today's full gate; never upgrade an old pass flag.
    try:
        cached=verified_source_evidence(src,speaker)
    except (VisualQualityError, OSError, ValueError, KeyError) as exc:
        print(f'[素材复用] 旧证据不可复用，重新质检：{exc}')
        cached=None
    if cached is not None:
        _download_speaker_reference(speaker,work)
        report_path.write_text(json.dumps(cached,ensure_ascii=False,indent=2))
        print('[素材复用] 当前文件与已实际核验的母片逐字节一致；成片仍逐条检查')
        return cached
    report = {
        "quality_gate_version": QUALITY_GATE_VERSION,
        "source_sha256": _file_sha256(src),
        "speaker": speaker,
        "passed": False,
    }
    try:
        try:
            duration = float(probe(src, "format=duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        report["duration_sec"] = round(duration, 2)
        if not (SOURCE_MIN_DURATION <= duration <= SOURCE_MAX_DURATION):
            raise VisualQualityError(
                f"素材时长 {duration:.0f}s 不在 "
                f"[{SOURCE_MIN_DURATION},{SOURCE_MAX_DURATION}]")
        width, height = ensure_min_short_edge(src, label="原始素材")
        report["resolution"] = {
            "width": width, "height": height, "short_edge": min(width, height),
        }
        report["raw_has_existing_subtitles"] = has_existing_subtitles(src)
        # The existing safe crop allows at most 30% vertical removal. Only
        # borderline sources can fall below the minimum after this crop.
        # Run the very same crop plan first for them and carry its result
        # forward; passing sources still need the complete identity checks.
        early_crop_check = (height * 7 // 20) * 2 < MIN_SHORT_EDGE
        plan = None
        if early_crop_check:
            plan = build_clean_source_plan(src, work, width, height, duration,
                                           report["raw_has_existing_subtitles"])
        report['scene_text_evidence']=scene_text_evidence(src)
        report["visual_identity"] = verify_source_identity(
            src, work, speaker, api_key)
        if plan is None:
            plan = build_clean_source_plan(src, work, width, height, duration,
                                           report["raw_has_existing_subtitles"])
        report.update(plan)
        # 该字段描述进入成片画布后的状态，不再等同于原文件状态。
        report["has_existing_subtitles"] = False
        report["passed"] = True
    except VisualQualityError as e:
        report["reason"] = str(e)
        report['retryable']=isinstance(e,VisualResponseFormatError) or str(e).startswith('人物 VLM 校验不可用')
        report['failure_stage']='quality-service' if report['retryable'] else 'source-quality'
    except Exception as e:
        # 质检服务未知异常也必须失败关闭，不能把“没检成”当成“已合格”。
        report["reason"] = f"素材质检不可用：{e}"
        report['retryable']=True
        report['failure_stage']='quality-service'
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8")
    return report


def verified_source_evidence(src,speaker):
    """Reuse an immutable actual source report, never an inferred pass flag."""
    manifest=BASE/'source_quality_evidence'/'manifest.json'
    if not manifest.exists():
        return None
    source_sha=_file_sha256(src)
    evidence=json.loads(manifest.read_text()).get(source_sha)
    if not evidence:
        return None
    path=manifest.parent/(source_sha+'.json')
    if _file_sha256(path)!=evidence['report_sha256']:
        raise VisualQualityError('实际源片检查证据校验和不符')
    report=load_source_quality_report(src,path)
    identity=report.get('visual_identity') or {}
    if (report.get('speaker')!=speaker or identity.get('version')!=VISUAL_GATE_VERSION
            or not identity_verdict_passes(identity,VISUAL_SAMPLE_COUNT)
            or not SOURCE_MIN_DURATION<=float(report['duration_sec'])<=SOURCE_MAX_DURATION):
        raise VisualQualityError('实际源片检查证据与当前规则不符')
    report['reused_actual_evidence']=evidence
    return report


def load_source_quality_report(src, report_path):
    """复用工作流前置质检结果，并防止报告被用于另一份素材。"""
    try:
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    except Exception as e:
        raise VisualQualityError(f"素材质检报告不可读：{e}") from e
    if report.get("quality_gate_version") != QUALITY_GATE_VERSION:
        raise VisualQualityError("素材质检报告版本过旧")
    if report.get("source_sha256") != _file_sha256(src):
        raise VisualQualityError("素材质检报告与当前视频不匹配")
    attribution_error=editorial.source_attribution_error(report.get('source_sha256'),report.get('speaker'))
    if attribution_error:raise VisualQualityError(attribution_error)
    if report.get("passed") is not True:
        raise VisualQualityError(report.get("reason") or "素材质检未通过")
    if report.get("has_existing_subtitles") is not False:
        raise VisualQualityError("素材缺少无内嵌字幕证明")
    if report.get("clean_strategy") not in {
            "direct", "delogo", "crop", "crop_delogo", "audio_card"}:
        raise VisualQualityError("素材缺少可复现的干净画面策略")
    if report.get("clean_filter_verified") is not True:
        raise VisualQualityError("素材清理方案未经复检")
    clean_resolution = report.get("clean_output_resolution") or {}
    if int(clean_resolution.get("short_edge") or 0) < MIN_SHORT_EDGE:
        raise VisualQualityError("素材清理后分辨率不达标")
    if not report.get("visual_identity"):
        raise VisualQualityError("素材缺少人物核验记录")
    return report


def _file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _simhash64(features):
    """对字符串特征做 64 位 SimHash；用于容忍少量 ASR 错字和标点差异。"""
    weights = [0] * 64
    for feature in features:
        value = int.from_bytes(hashlib.blake2b(
            feature.encode("utf-8"), digest_size=8).digest(), "big")
        for bit in range(64):
            weights[bit] += 1 if value & (1 << bit) else -1
    out = 0
    for bit, weight in enumerate(weights):
        if weight >= 0:
            out |= 1 << bit
    return f"{out:016x}"


def transcript_fingerprints(text, window=96, step=48, limit=96):
    """生成重叠转写指纹；不同平台、不同画质但说的是同一段话仍能命中。"""
    clean = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", text or "").lower()
    if not clean:
        return []
    starts = list(range(0, max(1, len(clean) - window + 1), step))
    tail = max(0, len(clean) - window)
    if tail not in starts:
        starts.append(tail)
    result = []
    for start in starts:
        chunk = clean[start:start + window]
        grams = [chunk[i:i + 3] for i in range(max(1, len(chunk) - 2))]
        sig = _simhash64(grams)
        if sig not in result:
            result.append(sig)
    return result[:limit]


def transcript_ngram_fingerprints(text, n=5, limit=96):
    """确定性采样字符 n-gram；适合判断短片是否是长内容中的一个片段。"""
    clean = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", text or "").lower()
    if not clean:
        return []
    grams = {clean[i:i + n] for i in range(max(1, len(clean) - n + 1))}
    hashes = sorted({hashlib.blake2b(g.encode("utf-8"), digest_size=8).hexdigest()
                     for g in grams})
    sampled = [h for h in hashes if int(h[-2:], 16) < 32]  # 固定抽约 1/8
    # 很短的金句采样后可能不足，回退全量；仍受 limit 控制，避免 state 膨胀。
    return (sampled if len(sampled) >= 8 else hashes)[:limit]


def _video_frame_fingerprints(src, count=12):
    """均匀抽帧 dHash；对重新编码、轻微缩放较稳定。"""
    try:
        import cv2
    except ImportError as e:
        raise VisualQualityError(f"缺少 OpenCV，无法生成视频指纹：{e}") from e
    cap = cv2.VideoCapture(str(src))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if total <= 0:
        cap.release()
        raise VisualQualityError("无法读取成片帧数，不能生成视频指纹")
    hashes = []
    for i in range(count):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + 0.5) / count))
        ok, frame = cap.read()
        if not ok:
            continue
        h, w = frame.shape[:2]
        # 去掉最外侧 5%，降低跨平台轻微裁边对指纹的影响。
        x, y = max(1, int(w * 0.05)), max(1, int(h * 0.05))
        if w > x * 2 and h > y * 2:
            frame = frame[y:h - y, x:w - x]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
        bits = small[:, 1:] > small[:, :-1]
        value = 0
        for bit in bits.flatten():
            value = (value << 1) | int(bit)
        hashes.append(f"{value:016x}")
    cap.release()
    if len(hashes) < min(4, count):
        raise VisualQualityError(f"视频指纹抽帧不足：{len(hashes)}/{count}")
    return hashes


def _audio_fingerprints(src, limit=96):
    """使用 Chromaprint 生成声纹；可识别重新编码、换容器后的同一段音频。"""
    import struct
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(src), "-map", "0:a:0",
         "-f", "chromaprint", "-fp_format", "raw", "pipe:1"],
        capture_output=True)
    raw = r.stdout[:len(r.stdout) // 4 * 4]
    if r.returncode != 0 or len(raw) < 16:
        detail = r.stderr.decode("utf-8", "ignore")[:120]
        raise VisualQualityError(f"Chromaprint 音频指纹失败：{detail}")
    values = struct.unpack(f"<{len(raw) // 4}I", raw)
    # 取排序后的唯一 token，既控制 meta/state 体积，又让同一片段的子集仍可命中。
    return [f"{value:08x}" for value in sorted(set(values))[:limit]]


def build_content_fingerprints(src, transcript_text):
    """成片三重指纹：精确文件、画面、声音、转写内容。"""
    return {
        "version": FINGERPRINT_VERSION,
        "sha256": _file_sha256(src),
        "video_dhash": _video_frame_fingerprints(src),
        "audio_chromaprint": _audio_fingerprints(src),
        "transcript_simhash": transcript_fingerprints(transcript_text),
        "transcript_ngrams": transcript_ngram_fingerprints(transcript_text),
        "transcript_chars": len(re.sub(
            r"[^0-9A-Za-z\u4e00-\u9fff]+", "", transcript_text or "")),
    }


def _title_text(value):
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", value or "")


def title_quality_error(title, speaker, transcript_text, existing_titles=None,
                        require_quote=True, rewrite_proof=None):
    """程序化标题闸门：拦 ASR 脏词、摘要腔、编造和批内撞题。"""
    title = re.sub(r"\s+", " ", title or "").strip()
    if not re.match(rf"^(?:股神)?{re.escape(speaker)}[：:]", title):
        return f"标题必须以「{speaker}：」或「股神{speaker}：」开头"
    if any(word in title for word in TITLE_ASR_BLACKLIST):
        return "标题命中 ASR 污染词"
    if editorial.title_attribution_error(title) or any(phrase in title for phrase in ('请问','想问林总','分享一下','您如何','您认为','林总能')):
        return '标题引用了主持人的提问，不能归为嘉宾原话'
    if re.search(r"https?://|www\.|t\.cn/|@[\w\u4e00-\u9fff]+", title, re.I):
        return "标题含链接或引流信息"
    compact = _title_text(title)
    normalized = re.sub(
        rf"^(?:股神)?{re.escape(speaker)}[：:]", "", title).strip()
    from headline_policy import copy_length_ok
    if not copy_length_ok(normalized,52):
        return "标题正文须4~52个有效字；短于8字须有完整对象和动作，不用残句或标签凑长度"
    if rewrite_proof is not None:
        from title_rewrite import error as rewrite_error
        problem=rewrite_error(title,rewrite_proof,transcript_text,speaker)
        if problem:return problem
        require_quote=False
    from title_rewrite import summary_heading
    if summary_heading(title):
        return "标题是关键词目录，必须提炼具体观点"
    from headline_policy import complete
    if require_quote and not complete(normalized):
        return '标题存在口头残句、指代不明或语气词，不能独立理解'
    body = _title_text(normalized)
    transcript = _title_text(transcript_text)
    if require_quote and len(body) >= 4:
        # Four/five-character quotes must match in full; admitting short copy
        # must never skip source traceability because the old window was six.
        window=min(6,len(body))
        if not any(body[i:i + window] in transcript
                   for i in range(max(1, len(body) - window + 1))):
            return "标题缺少可回溯到所选字幕的连续原话"
    for previous in existing_titles or []:
        a, b = _title_text(previous), compact
        if a and difflib.SequenceMatcher(None, a, b).ratio() >= 0.84:
            return "标题与本批已有标题过于相似"
    return None


def _fallback_quote_title(cues, sel, speaker):
    from headline_policy import title_candidates
    transcript=''.join(cues[i]['text'] for i in sel)
    for title in title_candidates(transcript,speaker):
        if not title_quality_error(title,speaker,transcript):
            return title
    raise VisualQualityError('没有可直接引用的完整标题句，不能按字符截断凑标题')


def title_packaging_experiment():
    return os.environ.get('LINYUAN_TITLE_PACKAGING_EXPERIMENT') == '1'


def current_title_style_profile():
    return ('yuanyuan-v6-concrete-reader-value-20261010' if title_packaging_experiment()
            else 'yuanyuan-v5-complete-spoken-copy-20260924')


TITLE_STYLE_PROFILE = current_title_style_profile()
# Keep reference titles in the comparison corpus, outside the writer's context.
# Real source17 discussed solar power, but all three drafting attempts copied
# wine/AI claims from style examples despite the "not facts" instruction.


def _copy_style_identity(speaker):
    if speaker != '林园':
        return {}
    profile=os.environ.get('LINYUAN_TITLE_DRAFT_PROFILE','production')
    if profile not in ('production','concise','source_limits','spoken_focus','source_choices','answer_focus','answer_subject'):
        raise ValueError('未知标题草拟配置')
    import publishing_experiment as experiment
    editorial_profile=experiment.profile()
    return dict(title_style_profile=current_title_style_profile(),
                click_packaging_policy='readable-copy-20261017',
                editorial_profile=editorial_profile,
                **({'experiment_policy_sha256':_sha256_file(Path(experiment.__file__))}
                   if editorial_profile==experiment.TREATMENT else {}),
                **({'automatic_only':True} if automatic_only() else {}),
                title_style_sha256=_sha256_file(Path(__file__)),
                title_draft_profile=profile,
                title_draft_profile_sha256=_sha256_file(Path(__file__).with_name('title_draft_profiles.py')),
                title_quantity_context_sha256=_sha256_file(Path(__file__).with_name('title_quantity_context.py')),
                speaker_attribution_sha256=_sha256_file(Path(__file__).with_name('speaker_attribution.py')))


def _title_style_prompt(prompt, schema, speaker):
    """Apply the approved V2 voice to production drafting, not the source reader."""
    if speaker != '林园':
        return prompt
    properties = schema.get('properties', {})
    from publishing_experiment import profile, TREATMENT
    if profile()==TREATMENT and 'c_candidates' in properties:
        prompt += ('\n本片属于现场故事实验：优先把本段已经说清的具体公司、'
                   '亲身经历、实际选择或承认看走眼的事实放在标题前半句。'
                   '标题第一句先交代具体公司或实际发生的事，再写本人判断或理由；'
                   '不要用抽象的自我评价开头。理由沿用本段原话中的关键名词，'
                   '不把一个对象的变化改写成另一个对象的变化。'
                   '像本人讲话，不概括成认知/投资逻辑/核心方法，不新造冲突。'
                   '具体名字仅能来自嘉宾原话；主持人的提问不是嘉宾的结论。')
    if 'c_candidates' in properties:
        start = prompt.index('最后在c_candidates')
        # Only the voice/length block is replaceable. Factual invariants live
        # after this boundary in title_rewrite.COPY_FACT_CONSTRAINTS.
        end = prompt.index('每条标题必须明确说出讨论对象', start)
        style = f'''最后在c_candidates为同一个核心判断写3个不同表达的候选：A直给态度＋理由；B原文真实反差；C具体做法＋理由。
三个候选不能只替换一个词或标点。不要为了满足某种结构凭空制造对立或因果。
学习参考视频的表达方式：具体对象、本人态度、原话理由、短句推进。
陌生观众只看这一条，也应该明白：具体谈什么、嘉宾做了什么选择、本段提供了哪一个真实的新信息。
原文同时给出具体产品或行业和口头代称时，优先直接写产品或行业；不要只写动作或代称，让陌生观众猜对象。具体对象不在嘉宾原话里就不能补写。
保留“或／或者”的选择关系，不要把两个备选行动改成唯一确定行动；不要把亲身体验的过程写成感觉好就必定买公司。
“容易”不能加强为“最容易”或“更容易”；另一个句子的“最基本”不能为这个新增比较作证。
“我去的／我走访的公司”只是已走访样本：涉及经营压力、信心时，标题与封面都保留“走访公司”范围，不能推广到全部上市企业。原文评价某项表现“没有预期好”，不能改成“符合预期”或“超出预期”。
不要停在“很重要”“基本判断方式”“宏观现象”“谈投资”这种目录句；原文有具体对象、动作或理由时，把它写出来。
没有原话理由就保留完整判断，不为点击编造矛盾，不用“揭秘”“必看”“稳赚”等词制造看点。
这里不提供其他视频的公司、数字或观点。事实只取下方本片嘉宾原话。
写成林园本人对着观众讲话，别写成旁观者总结。态度、对象、理由都要具体。
先亮出嘉宾确实表达的选择、判断或感受；已经完整就停，有必要才接原话里的理由或真实反差。
允许两三句连着说，允许有力的否定和适度重复强调；不要为了书面工整把语气磨平。
强调重复必须带来新意思。例如表态后要解释为什么，不能连续三遍“我不卖”却没有对象和理由。
写“我不投”前必须确认本段确实说了不投；认可前景但说赚钱难，不能硬套成不投。
少用“因为……所以……”的报告句式，直接用日常口吻把原因接上；不必每条有感叹号。
避免“我坚持长期”“坚持投资理念”“核心逻辑”“配置策略”“林园给出理由”等空泛标签；从原文找一个具体做法代替。
保留有辨识度的原话，但删掉“我不会说去卖”“这个那个”这种没有信息的绕口填充。
先独立朗读标题和封面：字都来自字幕也不代表句子通顺。疑似识别错词、口头重起或半句不作为金句；另选同段清楚判断，不凭常识猜原词。
把原话中已经明确的具体对象和判断放在前半句；不堆三个话题，不用“它、这个、方向、方式”代替尚未交代的对象。封面沿用同一判断中最清楚的一句，不另造更强结论。
仅在嘉宾确实说了自己选择时用“我”；不要每条都写为什么，不要研究报告腔或泛泛总结。
事实只来自下方嘉宾字幕。不能凭空添加立场或收益，保留条件、否定、比较对象和不确定性。
title以“林园：”开头，正文4~52字，最多两三个短句。单个判断已说完整时不要补第二句凑长度；有原话理由才接理由。
cover_title为4~18个汉字的完整短句，不加姓名，用具体对象＋明确判断，与标题同一判断；不截取半句。短于8字须有明确对象和动作，不能仅列名词。
标题里已有长度合适的完整短句时，封面优先原样沿用，不为求短重新压缩。超长时换一个同观点的完整说法，不能删除正常口语必需的主语、动词、补语或比较对象。
标题和封面分别读一遍：不看另一行也应知道谁对什么作出什么判断。不要让省略的对象承担“成为、增长、降低”等后续动作；证据不足就另选原文中清楚的判断。
'''
        if not title_packaging_experiment():
            # Same-source CPU experiments still reversed source choices. Keep
            # the approved drafting voice live; concrete ranking and independent
            # source-bound hard checks remain active in title_rewrite.
            start_extra = style.index('陌生观众只看这一条')
            end_extra = style.index('这里不提供其他视频的公司')
            style = style[:start_extra] + style[end_extra:]
        # Field stories already have a separate, source-bound event and reason prompt.
        if profile() != TREATMENT:
            style += '''同一回答明确给出了处境和本人取舍时，C先交代当时遇到什么，再说本人选什么或放弃什么。理由只用这段回答解释该选择的原话，放不下就留在片内。
没有取舍时保留原判断，不把预测、主持人的假设或个人经历写成给观众的操作建议。
'''
        prompt = prompt[:start] + style + prompt[end:]
        # Do not give the writer unrelated illustrative facts to imitate.
        prompt = prompt.replace('例如原文说“利润涨了但货款收不回，暂时不买”，标题可以问“利润在增长，为什么还要先看回款？”\n', '')
        prompt = prompt.replace('这个例子只说明文风，不能套用它的事实。', '')
    elif 'reviews' in properties:
        # Preserve independent factual review; only update its preference among valid drafts.
        marker = '返回JSON的reviews数组'
        prompt = prompt.replace(marker, '''风格选择采用园园第二版：口语自然、开头态度明确、对象和理由具体、短句有推进。
在原文支持的候选中，优先本人直接讲话、态度后接具体理由；避免空泛总结、报告腔和没有新信息的重复。
appeal采用可解释的分档：5分=对象明确且给出原文支持的具体选择、理由或真实反差；4分=具体完整判断；3分=正确但看点普通。只有空泛目录才1分，不能把普通但真实的判断误判成事实错误。
不要仅因措辞鲜明或使用有力的否定而降低appeal，也不要以感叹号数量评判。事实检查独立，不因风格加分放过编造。
readable必须同时覆盖标题和封面：分别作为陌生观众读一遍，任何一行缺主语、对象、比较基准，或为了缩短而省掉必要谓语、补语，都应退回。不能用标题补全封面的语病；文案应是自然说得出口的完整句子。
''' + marker)
    return prompt


def story_title_units(lines, speaker):
    """Read whole sentences for title evidence without changing the displayed cues."""
    import jieba
    from title_rewrite import answer_reading_units
    # Jieba can label 美股 as a measure word. Tag the market abbreviations
    # as abbreviations (j), never as company names. The guest evidence binder
    # must still find the literal market in the selected speaker's answer.
    text = ''.join(lines)
    for market in ('美股', '港股', 'A股'):
        if market in text:
            jieba.add_word(market, tag='j')
    return answer_reading_units(lines, speaker)



class TitleDraftUnavailable(EditorialReviewUnavailable):
    """No accepted title after drafting and review with the selected model."""


def _unload_retry_model():
    """Never leave both backends resident when a production part is retried."""
    import http.client
    subprocess.run(['ollama', 'stop', text_runtime.PREVIOUS_MODEL], check=False, timeout=30,
                   stdout=subprocess.DEVNULL, env={**os.environ, 'OLLAMA_HOST':'http://127.0.0.1:11434'})
    for _ in range(12):
        client = http.client.HTTPConnection('127.0.0.1', 11434, timeout=3)
        try:
            client.request('GET','/api/ps')
            reply = client.getresponse()
            if reply.status != 200:
                raise OSError('Ollama inventory unavailable')
            if not json.load(reply)['models']:
                return
        finally:
            client.close()
        time.sleep(1)
    raise OSError('Previous model did not unload')


def _run_retry_worker(cmd, env, timeout):
    import signal
    # Include warmup subprocesses when the title or part budget expires.
    with subprocess.Popen(cmd, env=env, start_new_session=True) as worker:
        try:
            status = worker.wait(timeout=timeout)
        except BaseException:
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            worker.wait()
            raise
        if status:
            raise subprocess.CalledProcessError(status, cmd)


def _fresh_copy_retry(work, request):
    global _retry_weights_pending
    import signal
    import tempfile
    import http.client
    # Preserve enough time for the original renderer. Never extend the part deadline.
    left = signal.getitimer(signal.ITIMER_REAL)[0] if hasattr(signal, 'getitimer') else 0
    budget = min(1350, left - 660) if left else 1350
    if budget < 420 or shutil.disk_usage(work).free < 12_000_000_000:
        raise EditorialReviewUnavailable('剩余时间或空间不足，保留原选段等待文案重试')
    root = Path(tempfile.mkdtemp(prefix='copy-retry-', dir=work)).resolve()
    (root/'request.json').write_text(json.dumps(request, ensure_ascii=False))
    child_env = {k:v for k,v in os.environ.items() if k in {
        'PATH', 'HOME', 'LANG', 'TMPDIR', 'RUNNER_TEMP', 'RUNNER_TRACKING_ID',
        'LOCAL_LLM_TIMEOUT_SEC', 'SOURCE_EDITORIAL_FIRST', 'LINYUAN_EDITORIAL_PROFILE',
        'LINYUAN_TITLE_DRAFT_PROFILE', 'LINYUAN_TITLE_PACKAGING_EXPERIMENT',
        'TEXT_BACKEND', 'LINYUAN_AUTOMATIC_ONLY'
    }}
    child_env.update(LINYUAN_COPY_RETRY_WORKER='1', TEXT_BACKEND='local', LINYUAN_AUTOMATIC_ONLY='true')
    _qwen4_server('stop', 60)
    try:
        try:
            _retry_weights_pending = True
            _run_retry_worker([sys.executable, str(BASE.parent/'scripts'/'linyuan_copy_retry.py'), str(root)],
                              child_env, budget)
        finally:
            _confirm_retry_unloaded()
        result = json.loads((root/'result.json').read_text())
        ident = result['copy_identity']
        source = ''.join(request['cues'][i]['text'] for i in request['sel'])
        if (ident['text_backend'] != 'local' or ident['text_model'] != text_runtime.PREVIOUS_MODEL
                or ident['transcript_sha256'] != editorial.text_digest(source)
                or ident.get('speaker') != request['speaker'] or ident.get('occasion') != request['occasion']
                or ident.get('story_evidence') != request['story_evidence']
                or not text_runtime.normalize_digest(ident.get('model_digest'))
                or result.get('title_quality_verified') is not True):
            raise ValueError('Unexpected CPU retry result')
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        raise EditorialReviewUnavailable('独立文案重试未获有效结果，保留原选段') from exc
    result['copy_attempts'] = [dict(model=LOCAL_LLM_MODEL, model_digest=LOCAL_LLM_DIGEST, accepted=False),
                               dict(model=ident['text_model'], model_digest=ident['model_digest'], accepted=True)]
    print(f"[文案重试] actual={ident['text_model']} digest={ident['model_digest']}",flush=True)
    return result


def copywrite_for_render(cues, sel, speaker, occasion, api_key, work, suffix='', **kwargs):
    """On a new automatic clip only, retry the entire copy with separate evidence."""
    try:
        return copywrite(cues, sel, speaker, occasion, api_key, work, suffix, **kwargs)
    except (TitleDraftUnavailable, LocalTextUnavailable):
        if (TEXT_BACKEND != 'local' or LOCAL_LLM_MODEL != text_runtime.QWEN4_MODEL
                or suffix == '_full' or _retry_weights_pending
                or os.environ.get('LINYUAN_AUTO_COPY_RETRY') != '1'
                or os.environ.get('REQUESTED_TEXT_MODEL') != 'default'
                or os.environ.get('TEXT_RUNTIME_UNAVAILABLE') == 'true'
                or os.environ.get('LINYUAN_TITLE_HANDOFF') or not automatic_only()
                or any(kwargs.get(k) for k in ('reviewed_title','reviewed_cover','prefer_reviewed_quote'))):
            raise
    request = dict(cues=cues, sel=list(sel), speaker=speaker, occasion=occasion, suffix=suffix,
                   existing_titles=list(kwargs.get('existing_titles') or []),
                   require_quote=kwargs.get('require_quote',True), source_sha256=kwargs.get('source_sha256'),
                   story_evidence=kwargs.get('story_evidence'))
    return _fresh_copy_retry(work, request)


def _clip_text_metadata(meta):
    identity = meta.get('copy_identity') or {}
    model = identity.get('text_model') if identity.get('text_backend') == 'local' else None
    digest = identity.get('model_digest') if model else LOCAL_LLM_DIGEST
    return dict(llm=model or (LOCAL_LLM_MODEL if TEXT_BACKEND=='local' else MODELS[0]),
                text_backend=TEXT_BACKEND,
                **({'model_digest':digest} if digest else {}),
                **({'think':text_runtime.THINK} if TEXT_BACKEND=='local' else {}))


def _bounded_copy_prompt(prompt, schema, focus=None):
    """Make production attribution and copy constraints explicit for the local GGUF writer."""
    fields = schema.get('properties', {})
    if 'c_candidates' in fields:
        limits = ('只写一件事。优先嘉宾亲自解释的具体选择和原因，避免抽象自我评价。'
                  '每个标题用第一人称，前缀后尽量16到24字，封面尽量8到12字，'
                  '保留否定、范围、时间边界和原有的不确定性。数字沿用原话汉字。'
                  '不把没有考虑过的风险写成已经发生的结果。'
                  '复述嘉宾自己的表达，不要照抄主持人概括的判断。')
        names = (focus or {}).get('subjects', [])
        details = (focus or {}).get('details', [])
        if names:
            limits += ('三条标题分别检查。每个标题紧跟人名前缀的第一个短语就要出现完整对象名，'
                       '从本段选题对象中选一个' + json.dumps(names, ensure_ascii=False) + '。'
                       '不得用“产品、行业、家人”等泛称代替具体对象。问题中命名的对象只能给'
                       '明确回答同一件事的嘉宾提供指代上下文，不得将提问的价格、假设或动作当作回答。'
                       '证据编号依然只取嘉宾的话。')
            if details:
                limits += '每条至少保留一个具体细节原词' + json.dumps(details, ensure_ascii=False) + '。'
        return prompt + '\n输出前逐条确认。' + limits
    if 'reviews' in fields or 'c_guest_spans' in fields or 'c_sentence_roles' in fields:
        limits = ('逐项用完整中文短句。a_guest_answer 用18到55个汉字写明嘉宾本人回答的核心与依据，'
                  'b_question_premise 用至少六个汉字写问题前提，确实没有提问才填“无主持人提问”。')
        if 'reviews' in fields:
            limits += ('每个候选都分别填写上述内容，不能用空白或同上。c_reason 用20到60字，'
                       '将标题和封面的具体主张与嘉宾原句对照，区分提问者的转述和回答本身。')
        return prompt + '\n' + limits
    return prompt


def copywrite(cues, sel, speaker, occasion, api_key, work, suffix="",
              existing_titles=None, require_quote=True, reviewed_title=None, reviewed_cover=None,
              source_sha256=None, prefer_reviewed_quote=False, story_evidence=None):
    """Generate three source-backed angles, review title/cover, and cache evidence.

    Slices and full interviews use the same editorial policy. The suffix keeps
    each selected segment's title cache tied to its own complete transcript.
    """
    cache = work / f"copywrite{suffix}.json"
    if automatic_only() and (reviewed_title or reviewed_cover or prefer_reviewed_quote):
        raise VisualQualityError('Automatic titles cannot use manually supplied copy')
    transcript_text = "".join(cues[i]["text"] for i in sel)
    if story_evidence is not None:
        from publishing_experiment import digest, VERSION, profile, TREATMENT
        if (profile()!=TREATMENT or not isinstance(story_evidence,dict)
                or story_evidence.get('version')!=VERSION
                or story_evidence.get('transcript_sha256')!=digest(transcript_text)
                or any(not isinstance(story_evidence.get(k),str) or not story_evidence[k]
                       or story_evidence[k] not in transcript_text
                       for k in ('subject_quote','event_quote','detail_quote'))):
            raise ValueError('故事选题必须绑定本段原文，不能作为手填标题或事实批准')
    from headline_policy import attach_copy
    import title_rewrite as title_editor
    # A previous fluent-but-wrong claim can still satisfy structural checks.
    # Never reuse it after the title reader/reviewer or actual model changes.
    if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL:
        _check_qwen4()
    copy_identity={'version':8,'transcript_sha256':editorial.text_digest(transcript_text),
                   'title_editor_sha256':_sha256_file(Path(title_editor.__file__)),
                   'text_backend':TEXT_BACKEND,
                   'text_model':LOCAL_LLM_MODEL if TEXT_BACKEND=='local' else list(MODELS),
                   **({'model_digest':LOCAL_LLM_DIGEST} if LOCAL_LLM_DIGEST else {}),
                   'speaker':speaker,'occasion':occasion,'reviewed_title':reviewed_title,
                   **_copy_style_identity(speaker),
                   **({'story_evidence':story_evidence} if story_evidence else {}),
                   **({'prefer_reviewed_quote':True} if prefer_reviewed_quote else {}),
                   **({'reviewed_cover':reviewed_cover} if reviewed_cover else {})}
    handoff=os.environ.get('LINYUAN_TITLE_HANDOFF')
    if handoff:
        from title_handoff import load_result
        try:
            supplied_digest=text_runtime.normalize_digest(os.environ.get('LINYUAN_TITLE_HANDOFF_MODEL_DIGEST'))
            if LOCAL_LLM_DIGEST and supplied_digest and LOCAL_LLM_DIGEST != supplied_digest:
                raise ValueError('独立标题任务与本次模型权重摘要不一致')
            cached,proof=load_result(handoff,copy_identity,source_sha256,LOCAL_LLM_DIGEST or supplied_digest)
            error=title_quality_error(cached.get('title'),speaker,transcript_text,
                existing_titles,require_quote=require_quote,rewrite_proof=cached.get('title_rewrite'))
            if error:raise ValueError(error)
            cached=attach_copy(cached,transcript_text,speaker,existing_titles)
            if cached.get('title')!=proof['title'] or cached.get('cover_title')!=proof['cover_title']:
                raise ValueError('独立标题结果在排版附加阶段发生变化')
            cached['title_handoff']=proof
            cache.write_text(json.dumps(cached,ensure_ascii=False,indent=2))
            print('[文案] 复用同母片、同选段和同配置的独立标题结果；本片不重新拟标题')
            return cached
        except (OSError,ValueError,TypeError,KeyError) as exc:
            raise EditorialReviewUnavailable('独立标题交接未通过：'+str(exc)) from exc
    # A title actually inspected in a completed render should not randomly
    # revert to a weaker summary next time. This is explicit editorial input
    # for an identical passage, not a claim that today's model generated it.
    from reviewed_title_records import lookup as reviewed_copy
    try:
        reviewed=None if automatic_only() else reviewed_copy(source_sha256,transcript_text,speaker)
        if reviewed:
            cached,proof=reviewed
            error=title_quality_error(cached['title'],speaker,transcript_text,
                existing_titles,require_quote=require_quote,rewrite_proof=cached['title_rewrite'])
            if error:
                raise ValueError(error)
            title,cover=cached['title'],cached['cover_title']
            cached=attach_copy(cached,transcript_text,speaker,existing_titles)
            if (cached['title'],cached['cover_title'])!=(title,cover):
                raise ValueError('编辑标题在排版附加阶段发生变化')
            cached.update(copy_identity=copy_identity,reviewed_title_record=proof)
            cache.write_text(json.dumps(cached,ensure_ascii=False,indent=2))
            print('[文案] 保留同母片同选段已实片核对的标题；本轮重新检查证据与排版')
            return cached
    except (OSError,ValueError,TypeError,KeyError) as exc:
        raise EditorialReviewUnavailable('已核对标题复用未通过：'+str(exc)) from exc
    if cache.exists():
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
            error = title_quality_error(
                cached.get("title"), speaker, transcript_text,
                existing_titles, require_quote=require_quote, rewrite_proof=cached.get("title_rewrite"))
            if require_quote and not error and not cached.get("title_rewrite"):
                from headline_policy import complete,body
                if not complete(body(cached.get('title'),speaker)):
                    error='缓存标题不是可独立引用的完整原话'
            if not error and cached.get('copy_identity')==copy_identity:
                cached=attach_copy(cached,transcript_text,speaker,existing_titles)
                cache.write_text(json.dumps(cached,ensure_ascii=False,indent=2))
                return cached
            print(f"[文案] 缓存标题未通过 v3 闸门，重新生成：{error}")
        except ValueError:
            pass
    from title_rewrite import generate
    title_call_number=0
    dated_attempted=False
    def title_model(prompt, schema):
        nonlocal title_call_number,dated_attempted
        title_call_number+=1
        # Reuse verified copywrite.json and stable independent review verdicts.
        # A draft has not passed review: replaying it across recovery jobs can
        # trap every future attempt in the same three rejected candidates.
        prompt = _title_style_prompt(prompt, schema, speaker)
        if story_evidence:
            from publishing_experiment import story_title_prompt, title_focus
            prompt=story_title_prompt(prompt,schema,story_evidence)
            focus=title_focus(story_evidence)
            detail_requirement='，并保留实际理由/细节原词' if focus['details'] else '与这次实际判断'
            prompt+=('\n这条故事的标题必须在前半句写明具体对象'+detail_requirement+'；'
                     '不能把背景达到某个水平压成该对象已经或即将爆发的新判断。'
                     '以下仅是原文定位词，不批准任何事实或提问前提：'
                     +json.dumps(focus,ensure_ascii=False))
            if ('c_candidates' in schema.get('properties',{}) and
                    re.fullmatch(r'[零〇一二三四五六七八九]{4}年底以[前后](?:买|买入|卖|卖出)的。',story_evidence['detail_quote'])):
                prompt+=('\n本次重点是交易时间和其后的实际行动。先写清对象，保留时间边界“年底以前”或“年底以后”，'
                         '用原话对应的年份和完整动作，例如把句尾的“买的”自然表达为“买入”。'
                         '不写其他比例、仓位数字或主持人猜测的价格；不得把产品数量改成持仓占比。'
                         '只写有证据的过去经历，不得延伸成当下投资建议。')
        if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL:
            prompt = _bounded_copy_prompt(prompt, schema, focus if story_evidence else None)
            if 'c_candidates' in schema.get('properties', {}):
                from title_rewrite import has_sector_metaphor, risk_without_outcome
                if has_sector_metaphor(transcript_text):
                    prompt += ('\n投资比喻不能写成针对人的行为。标题和封面都保留赛道或消费需求的对象，'
                               '用研究、关注等原文支持的表达，避免攻击人群的歧义。估计人数须保留大约或多。')
                if risk_without_outcome(transcript_text):
                    prompt += ('\n标题和封面都只写当事人是否考虑了亏损风险，不能断言真的亏了或赚了。'
                               '分清出钱的人和实际交易者。保留风险意识的意思，略去口误、重复和语气词。')
            if ('c_candidates' in schema.get('properties', {}) and not story_evidence
                    and len(re.findall(r'[？?]', transcript_text)) >= 2):
                prompt += ('\n多轮问答只抓一个被具体解释的选择及缘由，标题和封面围绕同一轮回答。'
                           '不要拼接前一轮的评价或反问，不把过去个人选择改成“就该”一类的投资建议。')
        drafting = 'c_candidates' in schema.get('properties', {})
        messages=[{'role':'user','content':prompt}]
        profile=os.environ.get('LINYUAN_TITLE_DRAFT_PROFILE','production') if speaker=='林园' else 'production'
        if drafting and profile!='production':
            from title_draft_profiles import (concise_messages,source_limits_messages,source_limits_schema,
                spoken_focus_messages,spoken_focus_schema,source_choices_messages,source_choices_schema)
            if profile in ('source_choices','answer_focus','answer_subject'):
                schema=source_choices_schema(schema)
                messages=source_choices_messages(messages,schema,same_answer=profile in ('answer_focus','answer_subject'))
            elif profile=='spoken_focus':
                schema=spoken_focus_schema(schema)
                messages=spoken_focus_messages(messages,schema)
            elif profile=='source_limits':
                schema=source_limits_schema(schema)
                messages=source_limits_messages(messages,schema)
            else:
                messages=concise_messages(messages,schema)
        if speaker == '林园' and (drafting or 'reviews' in schema.get('properties', {})):
            print(f'[标题风格] {TITLE_STYLE_PROFILE} stage={"draft" if drafting else "review"}', flush=True)
        temperature = (.35 if drafting else 0) if speaker == '林园' else .35
        (work/f'title_request{suffix}-{title_call_number}.json').write_text(json.dumps(
            dict(messages=messages,schema=schema),ensure_ascii=False))
        if drafting and story_evidence and not dated_attempted and profile=='production':
            from story_readback import dated_drafts
            dated_attempted=True
            draft=dated_drafts(story_evidence,title_units,schema,speaker)
            if draft:
                response=json.dumps(draft,ensure_ascii=False)
                (work/f'title_dated_proposal{suffix}-{title_call_number}.json').write_text(response)
                print('[标题初稿] 用原句时间、对象与动作拟题，继续独立复核',flush=True)
                return response
        response=llm(messages,api_key,temperature=temperature,
                   max_tokens=2300,budget_sec=title_inference_budget(prompt,suffix=='_full'),response_schema=schema,
                   read_cache=not any(k in schema.get('properties',{}) for k in ('a_reading','c_guest_spans','c_sentence_roles','b_focus','c_candidates')))
        (work/f'title_response{suffix}-{title_call_number}.txt').write_text(response)
        if 'reviews' in schema.get('properties',{}) and profile=='production':
            from title_quote_retry import retry_request,bind_response
            retry=retry_request(response,schema,transcript_text,title_units,messages)
            if retry:
                request,form=retry
                print('[标题引文] 复核依据缺失或引文未逐字对应，重新独立审核并按编号取回原句',flush=True)
                (work/f'title_citation_request{suffix}-{title_call_number}.json').write_text(
                    json.dumps(dict(messages=request,schema=form),ensure_ascii=False))
                raw=llm(request,api_key,temperature=0,max_tokens=2300,
                        budget_sec=title_inference_budget(prompt,suffix=='_full'),response_schema=form,
                        read_cache=False)
                (work/f'title_citation_response{suffix}-{title_call_number}.txt').write_text(raw)
                try:response=bind_response(raw,title_units)
                except (ValueError,KeyError,TypeError):pass
        return response
    try:
        title_units=[cues[i]['text'] for i in sel]
        if not story_evidence and speaker=='林园':
            from interview_opening import split_units
            title_units=split_units(title_units)
        if story_evidence and story_evidence.get('kind')=='personal_story':
            title_units=story_title_units(title_units,speaker)
        d=generate(transcript_text,speaker,existing_titles or [],structured_model=title_model,
                   preferred=reviewed_title,source_cues=title_units,
                   **({'editorial_focus':__import__('publishing_experiment').title_focus(story_evidence)} if story_evidence else {}),
                   **({'prefer_reviewed_quote':True} if prefer_reviewed_quote else {}),
                   **({'answer_focus':True,'answer_subject':os.environ.get('LINYUAN_TITLE_DRAFT_PROFILE')=='answer_subject'} if speaker=='林园' and os.environ.get('LINYUAN_TITLE_DRAFT_PROFILE') in ('answer_focus','answer_subject') else {}))
        if speaker == '林园' and d['title_rewrite'].get('review', {}).get('method') == 'cpu_text_review':
            d['title_rewrite']['style_profile'] = TITLE_STYLE_PROFILE
        problem=title_quality_error(d['title'],speaker,transcript_text,existing_titles,
                                    rewrite_proof=d['title_rewrite'])
        if problem:raise ValueError(problem)
        if story_evidence:
            from publishing_experiment import title_focus, title_focus_error
            problem=title_focus_error(d['title'],title_focus(story_evidence),speaker,d.get('cover_title'))
            if problem:raise ValueError(problem)
    except ValueError as exc:
        raise TitleDraftUnavailable('标题文案待重试：'+str(exc)) from exc
    d.setdefault('tags',[speaker])
    if suffix=='_full':
        minutes=max(1,round((cues[sel[-1]]['end']-cues[sel[0]]['start'])/60))
        d['tags']=[speaker,'完整访谈']
        d['desc']=f'{speaker}在{occasion}的{minutes}分钟完整访谈原声。'+d['desc']
    print('[标题观点] 已按完整原文生成并核对标题：'+d['title'],flush=True)
    # 兜底清洗：prompt 说了不许带链接，但 LLM 不一定听话，程序层再洗一遍
    if d.get("desc"):
        clean_desc = re.sub(r"https?://\S+|www\.\S+|t\.cn/\S+|@[\w\u4e00-\u9fa5]{2,20}", "", d["desc"])
        clean_desc = re.sub(r"[（(]\s*[）)]|\s{2,}", " ", clean_desc).strip(" ，,、;；")
        if clean_desc != d["desc"]:
            print(f"[文案] 简介已清除链接/引流信息")
            d["desc"] = clean_desc
    d.setdefault("tags", [speaker])
    d['copy_identity']=copy_identity
    d["title_quality_verified"] = True
    d=attach_copy(d,transcript_text,speaker,existing_titles)
    cache.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    print(f"[文案] 标题:{d['title']}")
    return d


def _cascade(path):
    """兼容 OpenCV 4 / 5 取 CascadeClassifier。OpenCV 5 把它挪出了主命名空间。"""
    import cv2
    for getter in (lambda: cv2.CascadeClassifier,
                   lambda: cv2.objdetect.CascadeClassifier,
                   lambda: cv2.legacy.CascadeClassifier):
        try:
            return getter()(path)
        except AttributeError:
            continue
    raise RuntimeError("当前 OpenCV 版本找不到 CascadeClassifier（4/5 命名空间均未命中）")


def _sc_face_index(ttc_path, want_name="Noto Sans CJK SC"):
    """TTC 合集里找指定子字体下标。原库踩过的坑:默认取第 0 个是 JP 字形,
    简体字会「细一号」。"""
    try:
        from fontTools.ttLib import TTCollection
        with TTCollection(ttc_path, lazy=True) as collection:
            simplified = []
            for i, face in enumerate(collection.fonts):
                names = face['name']
                family = names.getDebugName(16) or names.getDebugName(1) or ''
                if family == want_name:
                    return i
                if family == 'PingFang SC':
                    style = names.getDebugName(17) or names.getDebugName(2)
                    simplified.append((style != 'Semibold', i))
            if simplified:
                return min(simplified)[1]
    except Exception:
        pass
    return 0


def wrap_cover_title(title, chars_per_line, max_lines=3):
    """按词边界折行，并且绝不静默丢掉标题尾部。"""
    if len(title) <= chars_per_line:
        return [title]
    try:
        import jieba as _jieba
        import logging as _lg
        _jieba.setLogLevel(_lg.ERROR)
        words = list(_jieba.cut(title))
    except ImportError:
        words = list(title)
    lines, current = [], ""
    for word in words:
        while len(word) > chars_per_line:
            head, word = word[:chars_per_line], word[chars_per_line:]
            if current:
                lines.append(current)
                current = ""
            lines.append(head)
        if len(current) + len(word) > chars_per_line and current:
            lines.append(current)
            current = word
        else:
            current += word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        raise VisualQualityError(
            f"封面标题 {len(title)} 字无法在 {max_lines} 行内完整排版")
    return lines


def full_scene_pixels(width,height,video_filter):
    """A chroma-aligned native crop can be <2 pixels shy of exact 16:9."""
    if width*9==height*16:return True
    if not video_filter or abs(width*9-height*16)>18:return False
    return bool(re.fullmatch(r'(?:delogo=x=\d+:y=\d+:w=\d+:h=\d+,)*'
                             rf'crop={width}:{height}:\d+:\d+',video_filter))


def schedulable_cover_face(proof):
    """Use the same identity floor as retained_person_cover on the actual crop."""
    score=proof.get('cosine_score')
    return (isinstance(score,(int,float)) and .45<=score<=1.00001
            and score>=max(LOCAL_FACE_COSINE_THRESHOLD,proof.get('threshold',0)))


def select_verified_cover_face(frames, reference_path, *, scene_quality=False):
    """Select the actual matching face, never the most frequent/largest other face."""
    import cv2
    if not reference_path or not Path(reference_path).is_file():
        raise VisualQualityError('现场封面缺少已核验人物参考图')
    detector_path,recognizer_path=_local_face_models()
    detector=cv2.FaceDetectorYN.create(str(detector_path),'',(320,320),score_threshold=.80,
                                      nms_threshold=.3,top_k=5000)
    recognizer=cv2.FaceRecognizerSF.create(str(recognizer_path),'')
    def faces(path):
        image=cv2.imread(str(path))
        if image is None:return None,[]
        h,w=image.shape[:2];detector.setInputSize((w,h))
        _,found=detector.detect(image)
        return image,([] if found is None else found)
    ref,refs=faces(reference_path)
    if not len(refs):raise VisualQualityError('封面参考照没有可识别人脸')
    rf=max(refs,key=lambda face:float(face[2]*face[3]))
    reference=recognizer.feature(recognizer.alignCrop(ref,rf))
    matched=[]
    for path in frames:
        frame,found=faces(path)
        if frame is None:continue
        h,w=frame.shape[:2]
        for face in found:
            try:
                feature=recognizer.feature(recognizer.alignCrop(frame,face))
                score=float(recognizer.match(reference,feature,cv2.FaceRecognizerSF_FR_COSINE))
            except cv2.error:continue
            if score<LOCAL_FACE_COSINE_THRESHOLD:continue
            x,y,fw,fh=[int(v) for v in face[:4]]
            crop=frame[max(0,y):min(h,y+fh),max(0,x):min(w,x+fw)]
            if crop.size==0:continue
            sharp=float(cv2.Laplacian(cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY),cv2.CV_64F).var())
            measurement=None
            if scene_quality and min(crop.shape[:2])>=96:
                from cover_face_quality import measure
                measurement=measure(crop)
                sharp=measurement['value']
            face_turn=None
            if scene_quality and len(face)>=9:
                eye_span=abs(float(face[4]-face[6]))
                if eye_span>=1:
                    face_turn=abs(float(face[8]-(face[4]+face[6])/2))/eye_span
            matched.append((score,sharp,fw*fh,path,(x,y,fw,fh),measurement,face_turn))
    if not matched:raise VisualQualityError('现场封面未找到与林园参考照匹配的人脸')
    # Identity is a gate, not a reason to prefer a blurred frame. The old
    # identity-first maximum could discard every usable scene even when a
    # different, verified frame already met the renderer's sharpness floor.
    # A sharp miniature on a book/poster must not replace the actual speaker.
    # Apply the existing native face-pixel floor BEFORE sharpness ranking;
    # neither enlargement nor a sharper inset can rescue a blurred live face.
    native_matches=[row for row in matched if min(row[4][2:])>=96]
    if not native_matches:
        raise VisualQualityError('现场封面匹配人脸原始像素不足96，禁止用小头像放大替代')
    sharp_matches=[row for row in native_matches if row[1]>=60]
    # Only a title-panel portrait can later use a borderline match.
    # A native scene must still clear its independent 60-point gate.
    secondary_matches=[r for r in native_matches if r[0]>=.55 and r[1]>=40] if not scene_quality else []
    pool=sharp_matches or secondary_matches or native_matches
    previous=max(matched,key=lambda r:(r[0],r[1],r[2]))
    def preference(row):
        if scene_quality:
            # Prefer a publishable match before comparing head pose.
            return row[0]>=.45,row[6] is not None and row[6]<=.20,row[0],row[1],row[2]
        # Prefer detail within a narrow band of equally credible matches.
        # Never let a sharp but marginal identity displace a reliable one.
        return row[0] >= strongest-.04, min(row[1],110), row[0], row[2]
    strongest=max(row[0] for row in pool)
    score,sharp,area,path,box,measurement,face_turn=max(pool,key=preference)
    return path,box,{'engine':'opencv_yunet_sface_cpu','cosine_score':round(score,4),
                     'threshold':LOCAL_FACE_COSINE_THRESHOLD,'face_box':list(box),
                     'matched_faces':len(matched),'sharpness':round(sharp,2),
                     'native_matching_faces':len(native_matches),'native_face_minimum':96,
                     'sharp_matching_faces':len(sharp_matches),
                     'identity_first_sharpness':round(previous[1],2),
                     'selection_changed':path!=previous[3] or box!=previous[4],
                     'selected_frame':path.name,
                     **({'face_turn_ratio':round(face_turn,3)} if face_turn is not None else {}),
                     'selection_policy':('identity_then_frontal_clear_scene_v5' if scene_quality
                                         else 'identity_native_pixels_then_detail_v4'),
                     **({'sharpness_measurement':measurement} if measurement else {})}


def cover_sample_context(src, tracked, start, end, clean_filter='', natural_scene=False):
    # The tracked composition window is only 632x470. A natural 16:9 cover
    # must sample original pixels in the SAME selected source interval, then
    # independently pass the existing logo, identity, sharpness and crop gates.
    if tracked is not None and not natural_scene:
        return tracked,0,end-start,''
    return src,start,end,clean_filter


def make_live_clip_cover(src, tracked, start, end, title, speaker, out_path, *,
                         clean_filter='', preferred_time=None, reference_path=None,
                         style='scene', allow_editorial_fallback=False):
    """Scene eligibility depends on original pixels, independently of story kind.

    A cleaned portrait body can be only 632x470 even when its mother is 1080p.
    Keep the cover on that exact original source interval. If an automatic
    scene cannot pass, preserve the existing verified editorial route before
    the caller considers its reference-portrait fallback.
    """
    scene=style=='scene'
    cover_src,lo,hi,vf=cover_sample_context(src,tracked,start,end,clean_filter,
                                         natural_scene=scene)
    try:
        make_cover(cover_src,lo,hi,title,speaker,out_path,
            video_filter='' if scene else vf,
            preferred_time=preferred_time if scene or tracked is None else None,
            reference_path=reference_path,style=style,
            allow_editorial_fallback=False,clean_scene_crop=scene)
    except VisualQualityError as exc:
        if not scene or not allow_editorial_fallback:raise
        # This is a different, honestly labelled cover style, never a passed
        # native-scene proof. Its original identity/text/sharpness gates run.
        fallback_reason=str(exc)
        cover_src,lo,hi,vf=cover_sample_context(src,tracked,start,end,clean_filter)
        make_cover(cover_src,lo,hi,title,speaker,out_path,video_filter=vf,
            preferred_time=None if tracked is not None else preferred_time,
            reference_path=reference_path,style='editorial',
            allow_editorial_fallback=False,clean_scene_crop=False)
        return 'editorial',fallback_reason
    return style,None


def story_source_platform(platform, origin, slug):
    """Recognize the original public page when a repair job inherited the workflow default."""
    from urllib.parse import urlsplit
    if platform == 'bilibili' and slug.startswith('ly-story-'):
        try:
            if urlsplit(origin).hostname in ('m.weibo.cn', 'weibo.com', 'www.weibo.com'):
                return 'weibo'
        except ValueError:
            pass
    return platform


def story_pause_windows(rows, start, end):
    """Choose at most three separated pauses inside this exact retained answer."""
    gaps = []
    for prev, nxt in zip(rows, rows[1:]):
        lo, hi = prev['end'], nxt['start']
        if not start <= prev['start'] < lo < hi < nxt['end'] <= end:
            continue
        if hi - lo >= 1:
            gaps.append((lo + .1, hi - .1))
    windows = []
    for lo, hi in sorted(gaps, key=lambda gap: gap[0] - gap[1]):
        if all(hi + 2 <= a or lo >= b + 2 for a,b in windows):
            windows.append((lo, hi))
            if len(windows) == 3:
                break
    return windows


def make_new_video_cover(src, tracked, intervals, title, speaker, out_path, *,
                         clean_filter='', preferred_time=None, reference_path=None,
                         style='scene', automatic=True, allow_editorial_fallback=True,
                         source_duration=None, source_url=None, retained_only=False,
                         story_cues=None, archive_context=None):
    """Search retained intervals, then adjacent original frames before adding text."""
    start,end=intervals[0]
    options=dict(clean_filter=clean_filter,preferred_time=preferred_time,
                 reference_path=reference_path)
    if style!='scene' or not automatic:
        return make_live_clip_cover(src,tracked,start,end,title,speaker,out_path,
                                    style=style,**options)
    errors=[]
    distinct_intervals=list(dict.fromkeys(intervals))
    for lo,hi in distinct_intervals:
        anchor=preferred_time if preferred_time is not None and lo<=preferred_time<hi else None
        try:
            return make_live_clip_cover(src,tracked,lo,hi,title,speaker,out_path,
                                        style='scene',**{**options,'preferred_time':anchor})
        except VisualQualityError as exc:
            errors.append(str(exc))
    if clean_filter:
        # Retry with the approved source crop. These are still the same
        # source pixels, before subtitles, branding, or video layout.
        for lo,hi in distinct_intervals:
            anchor=preferred_time if preferred_time is not None and lo<=preferred_time<hi else None
            try:
                make_cover(src,lo,hi,title,speaker,out_path,video_filter=clean_filter,
                           style='scene',reference_path=reference_path,preferred_time=anchor,
                           clean_scene_crop=True)
                return 'scene',None
            except VisualQualityError as exc:
                errors.append(str(exc))
    if story_cues and retained_only and not allow_editorial_fallback and len(distinct_intervals)==1:
        # Subtitles and shots can change inside an answer. Run the same
        # multi-frame checks locally around real pauses on the original.
        # No speech, edit boundaries, quality thresholds or watermarks change.
        import signal
        for lo,hi in story_pause_windows(story_cues,start,end):
            if hasattr(signal,'getitimer'):
                remaining,_=signal.getitimer(signal.ITIMER_REAL)
                if 0<remaining<120:break
            try:
                make_cover(src,lo,hi,title,speaker,out_path,style='scene',
                           reference_path=reference_path,clean_scene_crop=True,
                           allow_editorial_fallback=False)
                print(f'[现场封面] 选段内停顿复检通过 {lo:.2f}–{hi:.2f}s',flush=True)
                return 'scene',None
            except VisualQualityError as exc:
                errors.append('段内停顿：'+str(exc))
    if source_duration and not retained_only:
        import signal
        ordered=sorted(distinct_intervals)
        neighbors=[]
        for index,(lo,hi) in enumerate(ordered):
            before=max(0,lo-15,ordered[index-1][1] if index else 0)
            after=min(source_duration,hi+15,
                      ordered[index+1][0] if index+1<len(ordered) else source_duration)
            neighbors.extend((a,b,(lo,hi)) for a,b in ((before,lo),(hi,after)) if b-a>=1)
        for lo,hi,retained in neighbors[:4]:
            # The extra search must leave time for the established cover path.
            if hasattr(signal,'getitimer'):
                remaining,_=signal.getitimer(signal.ITIMER_REAL)
                if 0<remaining<90:
                    errors.append('邻近镜头：保留剩余时间给常规封面')
                    break
            try:
                make_cover(src,lo,hi,title,speaker,out_path,style='scene',
                           reference_path=reference_path,clean_scene_crop=True,
                           adjacent_to=retained)
                print(f'[封面] 使用原片邻近镜头 {lo:.2f}–{hi:.2f} 秒，原选段 {retained[0]:.2f}–{retained[1]:.2f} 秒',
                      flush=True)
                return 'scene',None
            except Exception as exc:
                # Optional recovery must not disable the existing fallback.
                errors.append(f'邻近镜头：{type(exc).__name__}: {exc}')
    fallback_reason='；'.join(dict.fromkeys(errors))
    if archive_context and speaker=='林园' and automatic_only() and retained_only and fallback_reason:
        from portrait_library import render
        if render(out_path,reference_path,*archive_context,fallback_reason,select_verified_cover_face):
            return 'scene',fallback_reason
    if not allow_editorial_fallback:
        # Strict story and stage jobs may retry a real scene but may never
        # change their cover contract by accepting an editorial portrait.
        if source_url and '人物身份或清晰度不足' in fallback_reason:
            from cover_rendition import try_public_portrait
            if try_public_portrait(src,source_url,source_duration,start,end,title,speaker,
                                   out_path,reference_path,preferred_time,sys.modules[__name__],
                                   scene_only=True):
                return 'scene',None
        raise VisualQualityError(fallback_reason)
    try:
        style,_=make_live_clip_cover(src,tracked,start,end,title,speaker,out_path,
                                     style='editorial',**options)
    except VisualQualityError as exc:
        if source_url and '文字封面源人物清晰度不足' in str(exc):
            from cover_rendition import try_public_portrait
            if try_public_portrait(src,source_url,source_duration,start,end,title,speaker,
                                   out_path,reference_path,preferred_time,sys.modules[__name__]):
                return 'editorial',fallback_reason
        raise VisualQualityError(f'原片无字封面：{fallback_reason}；带字原片封面：{exc}') from exc
    if style=='editorial' and source_url:
        proof=json.loads(Path(str(out_path)+'.proof.json').read_text())
        if proof['source_identity']['sharpness'] < 60:
            from cover_rendition import try_public_portrait
            try_public_portrait(src,source_url,source_duration,start,end,title,speaker,
                                out_path,reference_path,preferred_time,sys.modules[__name__])
    return style,fallback_reason


def make_cover(src, seg_start, seg_end, title, speaker, out_path,
               video_filter="", preferred_time=None, reference_path=None, style="photo",
               allow_editorial_fallback=False, clean_scene_crop=False, adjacent_to=None):
    """封面:抽帧 → 人脸检测裁切 → 16:9 → 底部渐变 → 标题大字。

    竖屏视频也输出 16:9 横屏封面(2026-08-23 修复):B站封面信息流是横屏显示,
    竖屏画面居中贴到 1280x720,两侧用放大模糊的原帧做背景。
    竖屏排版自适应(2026-08-21 修复):之前用横屏硬编码参数(64px字号×17字/行),
    720px 宽的竖屏画布装不下 1007px 文字 → 标题溢出、人脸被挤。
    小帧人脸检测:360x640 低清源 haar 检不出脸 → 提前放大再检测。
    抽帧位置:取段落偏前位置,避开字幕最密集的说话中段。
    """
    from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
    def identify_cover(frames):
        if style=='scene':
            return select_verified_cover_face(frames,reference_path,scene_quality=True)
        return select_verified_cover_face(frames,reference_path)
    tmp = out_path.with_suffix(".frame.png")
    mid = seg_start + (seg_end - seg_start) / 2
    # 人物闸门给出的 preferred_time 已经与参考照核验为本人；围绕该时间取三帧。
    # 没有核验时间时才退回原来的段内多帧策略。
    frames = []
    lo=max(0,seg_start);hi=max(lo,seg_end-.1)
    ignored_preferred_time=None
    if preferred_time is not None and not lo<=preferred_time<=hi:
        ignored_preferred_time=preferred_time
        preferred_time=None  # Whole-mother identity time is not this clip's time.
    center=min(hi,max(lo,preferred_time)) if preferred_time is not None else mid
    offsets=(-.6,0,.6) if preferred_time is not None else tuple(
        p*(seg_end-seg_start) for p in (-.3,-.2,-.1,0,.1,.2,.3))
    sample_times={min(hi,max(lo,center+d)) for d in offsets}
    if clean_scene_crop and style=='scene':
        # Always inspect the retained original excerpt as well as the
        # identity anchor. A close-up can follow a wide or captioned shot.
        sample_times.update(lo+(hi-lo)*p for p in (.09,.20,.32,.48,.62,.76,.90))
    if style=='editorial' and video_filter.startswith('crop='):
        sample_times.update(lo+(hi-lo)*i/12 for i in range(1,12))
    sample_times=sorted({round(t,3) for t in sample_times})
    def extract_frame(t, idx):
        fp = tmp.with_suffix(f".{idx}.png")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.3f}",
               "-i", str(src)]
        if video_filter:
            frame_filter=video_filter.replace('between(t,',f'between(t+{t-seg_start:.6f},')
            cmd += ["-vf", frame_filter]
        cmd += ["-frames:v", "1", str(fp)]
        subprocess.run(cmd,check=True,capture_output=True,timeout=12)
        return fp if fp.exists() else None
    frame_times={}
    for idx, t in enumerate(sample_times):
        try:
            fp = extract_frame(t, idx)
        except subprocess.SubprocessError:
            if not (clean_scene_crop and style=='scene'):
                raise
            continue
        if fp is not None:
            frames.append(fp)
            frame_times[fp]=t

    if not frames:
        raise VisualQualityError("封面无法抽帧")
    scene_crops={}
    if clean_scene_crop and style=='scene':
        import cv2
        from live_tracking import scene_cover_crop
        from presentation import qr_is_plausible,qr_candidate_has_finders
        # Use recognized source edge text to propose a crop, never as a pass.
        # The unchanged multi-frame OCR gate runs again on the actual crops.
        marks=detect_corner_logos_in_images(frames)
        evidence=json.loads((frames[0].parent/'corner_ocr.json').read_text())['evidence']
        logos=list(marks)
        detector=None
        marks+=source_edge_text_exclusions(evidence)
        # The video crop already handles encoded borders, but native covers
        # intentionally sample the ORIGINAL mother. Propose the same measured
        # blank strips as exclusions before searching a real-pixel 16:9 crop.
        # Existing size/headroom/identity/OCR/QR/black-edge/feed gates remain.
        from cover_scene_geometry import border_exclusions
        pixels=[cv2.imread(str(frame)) for frame in frames]
        if any(frame is None for frame in pixels):
            raise VisualQualityError('现场封面黑边预检抽帧读取失败')
        try:
            border_marks,border_proof=border_exclusions(pixels)
        except ValueError as exc:
            raise VisualQualityError(f'现场封面黑边预检未通过：{exc}') from exc
        marks+=border_marks
        cleaned=[];errors=[]
        # Preserve the plain crop first. Only revisit rejected originals if
        # no normal crop worked. Reuse decoded pixels and OCR across layouts,
        # including direct stock replays, without another ffmpeg pass.
        deferred={};observations={};qr_frames=set()
        def candidates():
            import signal
            for index in range(len(frames)):
                yield index,False
            if cleaned or not deferred or adjacent_to is not None:return
            for index in deferred:
                left=signal.getitimer(signal.ITIMER_REAL)[0] if hasattr(signal,'getitimer') else 0
                if 0<left<120:return
                yield index,True
        for frame_index,corner_retry in candidates():
            original=frames[frame_index]
            target=None
            try:
                if corner_retry:
                    face=deferred[frame_index]
                else:
                    _,face,observations[frame_index]=identify_cover([original])
                image=Image.open(original).convert('RGB');w,h=image.size
                local=list(marks);frame=pixels[frame_index]
                # Incidental side text belongs to this decoded frame. A
                # projector/poster in a wide shot is not an overlay on the
                # following close-up. Only changing captions can be localized
                # after independent OCR. Logos and borders remain shared.
                zones=[]
                if corner_retry:
                    import numpy as np
                    from story_corner_crop import (exclusions, clean_corner, caption_gap,
                                                   check_caption_gap, centered_window)
                    if detector is None:
                        detector=cv2.FaceDetectorYN.create(str(_local_face_models()[0]),'',(320,320),
                            score_threshold=.65,nms_threshold=.3,top_k=5000)
                    rows=caption_gap(evidence,frame_index)
                    local=logos+border_marks+source_edge_text_exclusions(rows)
                    local,minor=exclusions(rows,frame_index,local,logos)
                else:
                    for rect in source_frame_edge_text_exclusions(evidence,frame_index):
                        if rect not in local:local.append(rect)
                found,points=cv2.QRCodeDetector().detect(frame)
                has_qr=bool(found and points is not None and qr_is_plausible(points,w,h)
                            and qr_candidate_has_finders(frame,points))
                if has_qr:
                    qr_frames.add(frame_index)
                    pts=points.reshape(-1,2)
                    local.append((max(0,float(pts[:,0].min())/w-.01),max(0,float(pts[:,1].min())/h-.01),
                        min(1,float(pts[:,0].max())/w+.01),min(1,float(pts[:,1].max())/h+.01)))
                target=original.with_name(original.stem+'.scene.png')
                has_source_text=any(row.get('frame')==frame_index
                    and float(row['confidence'])>=.5 and re.sub(r'\W+','',row['text']) for row in evidence)
                maximum_width=None
                for proposal_attempt in range(3):
                    try:
                        x,y,cw,ch=scene_cover_crop(face,w,h,local,maximum_width=maximum_width)
                    except ValueError:
                        # Another shot's overlay must not discard an already
                        # clean original 16:9 frame. All scene checks still run.
                        if (proposal_attempt or has_source_text or has_qr
                                or not full_scene_pixels(w,h,video_filter)
                                or w<960 or h<540 or border_marks):
                            raise
                        x,y,cw,ch=0,0,w,h
                    if corner_retry:
                        if rows is not evidence:
                            x,y,cw,ch=centered_window((x,y,cw,ch),face,w,h,local,scene_cover_crop)
                        candidate,zones=clean_corner(image,(x,y,cw,ch),minor,face,detector)
                        if rows is not evidence:
                            check_caption_gap(cv2.cvtColor(np.asarray(candidate),
                                                           cv2.COLOR_RGB2BGR),_ocr())
                        candidate.save(target)
                    else:
                        image.crop((x,y,x+cw,y+ch)).save(target)
                    # Re-detection may move the face box by a few pixels. A
                    # proposal exactly at the 10% limit can then fail. Try a
                    # bounded tighter REAL crop, not a lower quality limit.
                    _,cropped_face,match=identify_cover([target])
                    if not schedulable_cover_face(match):
                        raise VisualQualityError('裁后封面身份分不足以进入排期，改用同段下一帧')
                    if cropped_face[2]/cw>=.10:break
                    maximum_width=cw-64
                else:
                    raise VisualQualityError('现场封面复检人物占比不足，不进入候选池')
                scene_crops[str(target)]=dict(input=[w,h],crop=[x,y,cw,ch],
                    source_frame_sha256=_file_sha256(original),method='measured_overlay_avoidance_real_pixels',
                    source_second=frame_times[original],source_interval=[seg_start,seg_end],
                    source_filter_applied=bool(video_filter))
                if corner_retry:
                    scene_crops[str(target)].update(corner_review_version=2,corner_softening_boxes=zones,
                        caption_gap_rechecked=rows is not evidence)
                    if zones:
                        scene_crops[str(target)].update(method='real_crop_with_local_background_softening',
                                                        source_filter_applied=True)
                if adjacent_to is not None:
                    scene_crops[str(target)]['adjacent_to_retained_interval']=list(adjacent_to)
                scene_crops[str(target)]['black_border_measurement']=border_proof
                scene_crops[str(target)]['proposal_attempts']=proposal_attempt+1
                cleaned.append(target)
            except (ValueError,VisualQualityError) as exc:
                errors.append(str(exc))
                if not corner_retry and target is not None and '避开来源文字' in str(exc):
                    deferred[frame_index]=face
                if target is not None:target.unlink(missing_ok=True)
        if not cleaned and deferred and detector is not None and adjacent_to is None:
            import signal
            from native_corner_recovery import proposal,eye_detail
            for index,face in deferred.items():
                if index in qr_frames:continue
                left=signal.getitimer(signal.ITIMER_REAL)[0] if hasattr(signal,'getitimer') else 0
                if 0<left<120:break
                original=frames[index]
                target=original.with_name(original.stem+'.scene.png')
                try:
                    result=proposal(pixels[index],index,face,observations[index],
                                    evidence,logos,border_proof,detector)
                    if not result:continue
                    candidate,box,zones,details=result
                    candidate.save(target)
                    _,check,proof=identify_cover([target])
                    x,y,cw,ch=box
                    if (proof['cosine_score']<.45 or proof['sharpness']<60 or check[2]<.10*cw
                            or any(abs(check[k]+box[k]-face[k])>.15*face[k+2] for k in (0,1))):
                        raise VisualQualityError('角标处理后原人物未通过复检')
                    if check[2]>=200 and check[1]<check[3]*.22:
                        contrast=eye_detail(cv2.imread(str(target)),check,detector)
                        if contrast<50:raise VisualQualityError('近景眼部细节不足')
                        details['eye_contrast']=contrast
                    scene_crops[str(target)]=dict(input=list(pixels[index].shape[1::-1]),crop=list(box),
                        source_frame_sha256=_file_sha256(original),method='real_crop_with_local_background_softening',
                        source_second=frame_times[original],source_interval=[seg_start,seg_end],
                        source_filter_applied=True,corner_review_version=3,corner_softening_boxes=zones,
                        caption_gap_rechecked=False,black_border_measurement=border_proof,proposal_attempts=1,**details)
                    cleaned.append(target)
                except (ValueError,VisualQualityError,cv2.error) as exc:
                    errors.append(str(exc))
                    target.unlink(missing_ok=True)
        for original in frames:original.unlink(missing_ok=True)
        if not cleaned:raise VisualQualityError('现场封面原像素取景未通过：'+'；'.join(dict.fromkeys(errors)))
        frames=cleaned
    # One dirty sample must not discard other clean, living expressions from
    # this same clip and force the permanent stock portrait.
    remaining=detect_corner_logos_in_images(frames)
    if remaining:
        clean_frames=[];localized_marks=[]
        for frame in frames:
            marks=detect_corner_logos_in_images([frame])
            if marks:
                localized_marks.extend(marks)
                frame.unlink(missing_ok=True)
            else:
                clean_frames.append(frame)
        # Arbitrary corner text still requires multi-frame persistence. A
        # singleton cannot disprove a logo already found by that group gate.
        # Only positively localized marks may be removed frame by frame.
        if any(mark not in localized_marks for mark in remaining):
            for frame in clean_frames:frame.unlink(missing_ok=True)
            raise VisualQualityError('封面组帧仍有无法安全逐帧排除的持久角标')
        frames=clean_frames
        if not frames:
            raise VisualQualityError('封面逐帧复检均有来源角标')

    initial_identity_error=None
    try:
        best_frame,best_face,identity_proof=identify_cover(frames)
        if scene_crops.get(str(best_frame),{}).get('eye_contrast'):
            # Among similarly matched tight closeups, favour detail in BOTH eyes.
            strongest=identity_proof['cosine_score']
            for frame in frames:
                if scene_crops[str(frame)].get('eye_contrast',0)<=scene_crops[str(best_frame)]['eye_contrast']:
                    continue
                _,face,proof=identify_cover([frame])
                if proof['cosine_score']>=strongest-.04 and proof.get('face_turn_ratio',1)<=.20:
                    best_frame,best_face,identity_proof=frame,face,proof
    except VisualQualityError as exc:
        if clean_scene_crop or '未找到与林园参考照匹配的人脸' not in str(exc):
            raise
        initial_identity_error=exc
        identity_proof={}
    # The identity frame can catch a blink or motion blur. If its three nearby
    # frames are all blurred, search a bounded set across this same selected
    # clip before falling back to a generic reference portrait. Every extra
    # frame still passes the original source-text and face-identity gates.
    # A borderline editorial frame is usable. Look for a clearer moment
    # without losing it or changing the acceptance floor.
    search_below = 80 if style=='editorial' else 60
    if identity_proof.get('sharpness', 0) < search_below and not clean_scene_crop:
        extra_times=[lo+(hi-lo)*fraction for fraction in (.10,.25,.40,.55,.70,.85,.95)
                     if all(abs(lo+(hi-lo)*fraction-t)>.75 for t in sample_times)]
        clean_extra=[]
        for idx,t in enumerate(extra_times):
            try:
                fp=extract_frame(t,'wide-'+str(idx))
            except subprocess.SubprocessError:
                continue  # An optional sample cannot invalidate the original.
            if fp is None:continue
            if detect_corner_logos_in_images([fp]):
                fp.unlink(missing_ok=True)
                continue
            frame_times[fp]=t
            clean_extra.append(fp)
        if clean_extra and detect_corner_logos_in_images(clean_extra):
            # Never add samples when a group-only watermark cannot be localized.
            for fp in clean_extra:fp.unlink(missing_ok=True)
            clean_extra=[]
        if clean_extra:
            frames.extend(clean_extra)
            best_frame,best_face,identity_proof=identify_cover(frames)
            initial_identity_error=None
        if initial_identity_error is not None:
            raise initial_identity_error
        identity_proof={**identity_proof,'wide_sampling_attempted':True,
            'wide_sample_times':extra_times,'wide_clean_frame_count':len(clean_extra),
            'sharpness_floor_unchanged':60}
    if style=='editorial':
        identity_proof={**identity_proof,'source_second':frame_times[best_frame]}
        from replay_evidence import portrait_detail, retained_portraits
        from presentation import editorial_detail_ok
        identity_proof=portrait_detail(best_frame,best_face,identity_proof)
        if (not editorial_detail_ok(identity_proof) and hi-lo>=119 and video_filter
                and Path(src).is_file()):
            alternate=retained_portraits(lo,hi,extract_frame,identify_cover,
                                         detect_corner_logos_in_images,VisualQualityError)
            if alternate is None and os.environ.get('RUN_SLUG','').startswith('ly-hist6-'):
                from historical_queue import portrait_batch
                from native_portrait_search import search
                if any(r['child']==os.environ['RUN_SLUG'] and r['ranges']==[[seg_start,seg_end]]
                       for r in portrait_batch()):
                    alternate=search(src,lo,hi,tmp,identify_cover,detect_corner_logos_in_images,
                                     _ocr(),verified_ocr_text_boxes,VisualQualityError)
            if alternate:
                best_frame,best_face,identity_proof=alternate
                frame_times[best_frame]=identity_proof['source_second']
    if ignored_preferred_time is not None:
        identity_proof={**identity_proof,'ignored_out_of_segment_time':ignored_preferred_time}
    Path(str(out_path)+'.identity.json').write_text(
        json.dumps(identity_proof,ensure_ascii=False,indent=2))

    img = Image.open(best_frame).convert("RGB")
    w, h = img.size
    scene_fallback_reason = None
    if style == 'scene':
        from presentation import save_scene_cover
        # The highest identity score can be a badly framed instant. Try a
        # bounded set of independently matched clean frames before a card.
        remaining_frames=list(frames)
        current_frame,current_face,current_identity=best_frame,best_face,identity_proof
        scene_attempts=[]
        for _ in range(len(remaining_frames)):
            try:
                if not schedulable_cover_face(current_identity):
                    raise ValueError('现场封面未达到自动排期人物核验要求')
                save_scene_cover(Image.open(current_frame).convert('RGB'),out_path,current_face,
                    {**current_identity,'scene_candidates_tried':len(scene_attempts)+1,
                     'source_second':frame_times.get(current_frame,scene_crops.get(str(current_frame),{}).get('source_second')),
                     **(dict(source_frame_crop=scene_crops[str(current_frame)]) if str(current_frame) in scene_crops else {})})
            except ValueError as exc:
                scene_attempts.append(dict(frame=current_frame.name,error=str(exc)))
                remaining_frames=[frame for frame in remaining_frames if frame!=current_frame]
                if not remaining_frames:break
                try:
                    current_frame,current_face,current_identity=identify_cover(remaining_frames)
                except VisualQualityError:break
                if current_identity.get('sharpness',0)<60:break
            else:
                Path(str(out_path)+'.identity.json').write_text(json.dumps(
                    {**current_identity,'scene_candidates_tried':len(scene_attempts)+1},ensure_ascii=False,indent=2))
                for frame in frames:frame.unlink(missing_ok=True)
                repair=scene_crops.get(str(current_frame),{})
                if repair.get('corner_review_version'):
                    print(f"[封面] 同段复检通过 {repair['source_second']:.3f}s "
                          f"局部柔化={len(repair['corner_softening_boxes'])} 字幕空档={repair['caption_gap_rechecked']}",flush=True)
                print(f'[封面] {out_path.name} 使用本段核验现场画面')
                return
        scene_fallback_reason=(scene_attempts[0]['error'] if scene_attempts
                               else '现场画面未通过封面构图检查')
        if not allow_editorial_fallback:
            for frame in frames:frame.unlink(missing_ok=True)
            raise VisualQualityError(scene_fallback_reason)
        style='editorial'
    if style == 'editorial':
        from editorial_cover import render, font_path
        try:
            from presentation import editorial_detail_ok
            if not editorial_detail_ok(identity_proof):
                raise ValueError('文字封面源人物清晰度不足，不能靠排版掩盖模糊人脸')
            font = font_path()
            proof = render(img, out_path, best_face, title, speaker, font)
            proof.update(source_kind='verified_source_frame', source_identity=identity_proof,
                         source_resolution=dict(width=w, height=h))
            if scene_fallback_reason:
                proof['scene_fallback_reason'] = scene_fallback_reason
            Path(str(out_path)+'.proof.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
        except ValueError as exc:
            raise VisualQualityError(str(exc)) from exc
        finally:
            for fp in frames:
                fp.unlink(missing_ok=True)
        return
    # 以人脸为中心裁切,保持目标比例
    vertical = h > w
    portrait_foreground = None
    if vertical:
        # Keep the complete vertical source frame in a separate right-hand
        # panel; a large headline must not cover the speaker's face.
        portrait_foreground = ImageOps.contain(img, (288, 560), Image.Resampling.LANCZOS)
        bg = ImageOps.fit(img, (1280, 720), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(30))
        img = Image.blend(bg, Image.new("RGB", bg.size, (10, 15, 20)), .65)
        W, H = 1280, 720
    else:
        # 横屏:16:9,以人脸为中心
        tw = min(w, int(h * 16 / 9))
        if best_face is not None:
            fx, fy, fw, fh = best_face
            cx = fx + fw // 2
            x0 = max(0, min(cx - tw // 2, w - tw))
        else:
            x0 = (w - tw) // 2
        img = img.crop((x0, 0, x0 + tw, h)).resize((1280, 720), Image.LANCZOS)
        W, H = 1280, 720

    # 清理临时帧
    for fp in frames:
        fp.unlink(missing_ok=True)
    tmp.unlink(missing_ok=True)

    # 底部 45% 压暗(黑渐变),字才看得清
    overlay = Image.new("L", (W, H), 0)
    od = ImageDraw.Draw(overlay)
    for y in range(H):
        if y > H * 0.55:
            od.line([(0, y), (W, y)], fill=int(200 * (y - H * 0.55) / (H * 0.45)))
    img.paste(Image.new("RGB", (W, H), (0, 0, 0)), (0, 0), overlay)
    if portrait_foreground is not None:
        img.paste(portrait_foreground, (952, (720-portrait_foreground.height)//2))

    font_path = None
    for cand in ["/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
                 "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
                 "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"]:
        if Path(cand).exists():
            font_path = cand
            break
    idx = _sc_face_index(font_path) if font_path and font_path.endswith(".ttc") else 0
    # 字号按画布宽自适应（用户 2026-08-26 反馈封面文字再大、标签+0.5倍）
    from presentation import cover_headline, cover_proof
    if not font_path:
        raise VisualQualityError("横版封面缺少中文字体，拒绝输出不可读小字/方框字")
    headline_lines = cover_headline(title, speaker)
    title_size = 100 if vertical else 104
    tag_size = 30 if W < 1000 else 54
    f_title = ImageFont.truetype(font_path, title_size, index=idx) if font_path else ImageFont.load_default()
    f_tag = ImageFont.truetype(font_path, tag_size, index=idx) if font_path else ImageFont.load_default()

    d = ImageDraw.Draw(img)
    # 主讲人标签(左上角黄底黑字),尺寸自适应
    tag_w = int(len(speaker) * tag_size * 1.15) + 28
    d.rounded_rectangle([36, 32, 36 + tag_w, 32 + int(tag_size * 1.7)], 8, fill=(255, 196, 0))
    d.text((50, 40), speaker, font=f_tag, fill=(20, 20, 20))
    # 标题:行宽按画布自适应,行高按字号
    if W < 1000:
        chars_per_line = max(10, int(W * 0.92 / title_size))
        max_lines = 3
        line_h = int(title_size * 1.25)
        margin_bottom = 48
    else:
        chars_per_line = max(13, int(W * 0.90 / title_size))
        # 26~36 字标题在 1280 画布上需要三行；旧代码会静默丢掉末尾。
        max_lines = 3
        line_h = int(title_size * 1.2)
        margin_bottom = 56
    # 标题分行：用 jieba 分词按词边界断，避免「公司」被硬切成「公」+「司」
    # （2026-08-27 实拍封面断句问题）。jieba 失败则退回均匀字符切分。
    lines = headline_lines
    y = H - margin_bottom - line_h * len(lines)
    if vertical:
        y = 238
    boxes = []
    for ln in lines:
        # 白字黑边(描边厚度自适应)
        stroke = 3 if W < 1000 else 2
        d.text((40, y), ln, font=f_title, fill=(255, 255, 255),
               stroke_width=stroke, stroke_fill=(0, 0, 0))
        boxes.append(d.textbbox((40,y),ln,font=f_title,stroke_width=stroke))
        y += line_h
    img.save(out_path, quality=92)
    cover_proof(img, out_path, lines, title_size, boxes, style="photo")
    print(f"[封面] {out_path.name} {W}x{H} 「{title[:20]}」")


def _has_persistent_editorial_overlay(cov, stable=0.50, min_rows=8):
    """检测上半屏持续存在的大标题/信息卡。

    小角标通常只占几行，可交给 ``detect_corner_logos`` + delogo；连续覆盖
    8% 以上画高的文字则属于版式本身，强行涂抹会留下大块脏画面，应改走
    音频卡重建。只检查 0%~55%，避免与下三分之一字幕判定重复。
    """
    run = 0
    for ratio in cov[:55]:
        run = run + 1 if ratio >= stable else 0
        if run >= min_rows:
            return True
    return False


def has_existing_subtitles(src, strict=False, frames=8, *, mic=None):
    """检测视频是否已有硬字幕或持续编辑包装。

    2026-08-21 修复:旧版亮度阈值法把「画面偏亮」误判成「有字幕」
    (白色衣服/亮背景即可触发),导致无字幕视频跳过烧录,成片裸奔。

    新版检测字幕的结构特征(同时满足才算字幕帧):
    1. 底部存在横向窄条带(高度 3%~15% 屏高)
    2. 条带内白色(高亮)像素 ≥ 20%(文字覆盖)
    3. 条带上下边界与背景有明显对比(不是整片亮背景)
    """
    # 优先使用已有的多帧 OCR 行覆盖结果。旧算法要求字幕带内亮像素达到 20%，
    # 对「蓝底白字 + 黑描边」这类常见二次加工字幕过于苛刻：文字实际只占
    # 条带约 5%~12%，因此会误判为无字幕并再次烧录。OCR 只关心文字框，且
    # 以多帧持续出现为条件，可排除偶发 PPT/图表文字。
    try:
        cov = ocr_row_coverage(src, frames=frames,strict=strict,**({'mic':mic} if mic is not None else {}))
        # 上半屏持续的大标题/信息卡同样会与我们的包装叠加。它不能按小角标
        # delogo，否则会留下大片模糊区域；统一标脏，交给音频卡重建。
        if _has_persistent_editorial_overlay(cov):
            return True
        # 字幕通常位于画面 55%~93% 高度；连续至少 2% 屏高、在至少一半
        # 抽样帧出现，视为已有硬字幕/下三分之一包装。
        run = 0
        for ratio in cov[55:94]:
            run = run + 1 if ratio >= 0.50 else 0
            if run >= 2:
                return True
    except Exception as e:
        if strict:
            raise VisualQualityError('字幕检测未完成，不能放行原画') from e
        print(f"[字幕检测] OCR 检测失败，回退像素检测: {e}", file=sys.stderr)

    try:
        import cv2
        import numpy as np
        cap = cv2.VideoCapture(str(src))
        if not cap.isOpened():
            return False
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if total <= 0:
            return False
        subtitle_hits = 0
        checked = 0
        for pct in (0.15, 0.30, 0.50, 0.70, 0.85):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * pct))
            ret, frame = cap.read()
            if not ret or frame is None:
                continue
            checked += 1
            h, w = frame.shape[:2]
            # 只看底部 28%(字幕安全区)
            bottom = frame[int(h * 0.72):, :]
            gray = cv2.cvtColor(bottom, cv2.COLOR_BGR2GRAY)
            # 按行统计亮像素(>200)比例,找「文字条带」
            bright = (gray > 185).astype(np.uint8)
            row_ratio = bright.mean(axis=1)  # 每行的亮像素占比
            # 滑窗找连续条带:高度 3%~15% 屏高,且带内亮像素 ≥ 20%,
            # 但条带外(其上 10% 高度内)亮像素 < 8%(排除整片亮背景)
            bh = bottom.shape[0]
            found = False
            for band_h in range(max(2, int(h * 0.03)), int(h * 0.15)):
                if band_h > bh:
                    break
                for y0 in range(0, bh - band_h, max(1, band_h // 2)):
                    band = row_ratio[y0:y0 + band_h]
                    # 条带上方必须有足够行且明显更暗(与背景对比),
                    # 纯亮背景(如白墙)会被排除;条带贴底时用带内列分布区分:
                    # 真字幕是「中间亮两侧暗」,整行亮是背景
                    above = row_ratio[max(0, y0 - int(h*0.08)):max(1, y0)]
                    if band.mean() < 0.20 or len(above) < 2 or above.mean() >= 0.08:
                        continue
                    # 带内列分布:字幕文字不会横贯整行,两端留白
                    col_bright = bright[y0:y0 + band_h, :].mean(axis=0)
                    if col_bright[:int(w*0.12)].mean() < 0.10 and col_bright[-int(w*0.12):].mean() < 0.10:
                        found = True
                        break
                if found:
                    break
            if found:
                subtitle_hits += 1
        cap.release()
        # 至少 5 帧里 2 帧有明确文字条带（OCR 不可用时的保守回退）
        return checked >= 2 and subtitle_hits >= 2
    except Exception:
        return False


def _json_default(o):
    """meta.json 落盘兜底：numpy 标量 / Path 等非原生类型统一转可序列化形式。"""
    try:
        import numpy as np
        if isinstance(o, np.generic):
            return o.item()
    except ImportError:
        pass
    from pathlib import Path as _P
    if isinstance(o, _P):
        return str(o)
    return str(o)


_OVERLAY_CACHE = {}
_OCR_ENGINE = None
_OCR_COV_CACHE = {}
_OCR_SCENE_PROOFS = {}


def scene_text_evidence(src):
    return [proof for key,proof in _OCR_SCENE_PROOFS.items() if key[0]==str(Path(src))]


def _ocr():
    """RapidOCR（PaddleOCR 的 ONNX 版）。只做文字检测不做识别 —— 实测同一帧
    检测+识别 28.2s，只检测 3.0s，快 9 倍且检出框更多（44 vs 40）。"""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR_ENGINE = RapidOCR(intra_op_num_threads=2,inter_op_num_threads=1)
    return _OCR_ENGINE


def verified_ocr_text_boxes(frame, boxes, engine):
    """Confirm unusually tall detector regions before treating them as text.

    Actual #888 close-ups produced 30%-high face boxes, sometimes recognized
    as one hallucinated character (香). Real subtitle lines retain their raw
    detection sensitivity. Tall titles must have multiple recognized characters;
    vertical multi-character titles remain supported.
    """
    def tall(box):
        return max(pt[1] for pt in box)-min(pt[1] for pt in box)>frame.shape[0]*.15
    if not any(tall(box) for box in boxes):return boxes
    recognized,_=engine(frame,use_det=True,use_rec=True,use_cls=True)
    supported=[]
    for box,text,confidence in recognized or []:
        if len(re.sub(r'\W+','',text))>=2 and float(confidence)>=.75:
            supported.append(box)
    return [box for box in boxes if not tall(box) or any(
        max(abs(float(a)-float(b)) for pa,pb in zip(box,other)
            for a,b in zip(pa,pb))<3 for other in supported)]


def ocr_row_coverage(src, frames=6, max_w=640, strict=False, *, mic=None):
    """抽帧 OCR，统计每 1% 行位置被文字框覆盖的「帧比例」(长度 100 的列表)。

    2026-09-01 换掉原来的 Canny 边缘密度方案：边缘密度会把人物轮廓、K线图、
    装饰线条都当成文字，还漏检半透明台标；实测 5 条有标准答案的素材，
    OCR 全部命中（含之前漏掉的「红星资本局」「金融界 JRJ.com」台标）。
    用「帧比例」而不是单帧结果，是为了区分常驻贴片和一闪而过的内容。
    """
    path=Path(src)
    stamp=(path.stat().st_mtime_ns,path.stat().st_size) if path.exists() else None
    key = (str(path),stamp,frames,max_w,strict)
    if mic is None and key in _OCR_COV_CACHE:
        return _OCR_COV_CACHE[key]
    cov = [0.0] * 100
    cap = None
    try:
        import cv2
        import numpy as np
        engine = _ocr()
        cap = cv2.VideoCapture(str(src))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        hit = np.zeros(100)
        samples = []
        got = 0
        for i in range(frames):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + 0.5) / max(1, frames)))
            ok, f = cap.read()
            if not ok:
                continue
            H, W = f.shape[:2]
            if W > max_w:
                f = cv2.resize(f, (max_w, int(H * max_w / W)))
                H, W = f.shape[:2]
            res, _ = engine(f, use_det=True, use_rec=False, use_cls=False)
            got += 1
            samples.append(dict(frame=f, boxes=verified_ocr_text_boxes(f,res or [],engine)))
        cap.release()
        if strict and got!=frames:
            raise VisualQualityError(f'OCR实际抽帧不足：{got}/{frames}')
        from scene_text import classify, VERSION as scene_version
        scene_error = None
        try:
            kept, decisions = classify(samples)
        except Exception as exc:
            # Scene classification is an optional disambiguation, not a
            # replacement for OCR. Retain every detected box on any outage.
            kept, decisions = [sample['boxes'] for sample in samples], []
            scene_error = f'{type(exc).__name__}: {exc}'
        if mic is not None:
            from story_window import physical_flag
            kept=physical_flag(samples,kept,mic)
        _OCR_SCENE_PROOFS[key] = dict(version=scene_version,source=str(src),
            sampled_frames=got,scene_text=decisions,error=scene_error,final_quality_approved=False)
        for sample, boxes in zip(samples, kept):
            H = sample['frame'].shape[0]
            rows = np.zeros(100, bool)
            for box in boxes:
                ys = [pt[1] for pt in box]
                a = max(0, min(99, int(min(ys) / H * 100)))
                b = max(0, min(100, int(max(ys) / H * 100) + 1))
                rows[a:b] = True
            hit += rows
        if got:
            cov = (hit / got).tolist()
    except Exception as e:
        if strict:
            raise VisualQualityError('OCR未完成，不能证明原画字幕已清理') from e
        print(f"[OCR] 行覆盖统计失败: {e}", file=sys.stderr)
    finally:
        if cap is not None:cap.release()
    if mic is None:_OCR_COV_CACHE[key] = cov
    return cov


def detect_overlay_bands(src, k=1.8, margin=0.05, frames=12):
    """检测视频上下边缘的「贴片区」（台标/标题条/硬字幕），返回 (顶部比例, 底部比例)。

    做法：抽帧算 Canny 边缘的行剖面，用「中位数 × k」作自适应阈值，
    在顶部 40% / 底部 25% 窗口内找最内侧的高边缘行。

    2026-09-01 用 5 条真实视频标定（含 1 条无水印的干净片做负样本）：
      k=1.8 → 漏检 0.17 / 过检 0.11 / 干净片误报 0；k≤1.6 会把干净片误判成有水印。
    检出后各外扩 margin，宁可多裁一点也别留残缺水印。
    """
    key = str(src)
    if key in _OVERLAY_CACHE:
        return _OVERLAY_CACHE[key]
    res = (0.0, 0.0)
    try:
        import cv2
        import numpy as np
        cap = cv2.VideoCapture(str(src))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        E = []
        for i in range(frames):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + 0.5) / max(1, frames)))
            ok, f = cap.read()
            if ok:
                E.append(cv2.Canny(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), 80, 200).astype(np.float32) / 255)
        cap.release()
        if E:
            H = E[0].shape[0]
            row = np.mean(E, axis=0).mean(axis=1)
            w = max(3, H // 80)
            row = np.convolve(row, np.ones(w) / w, mode="same")
            thr = float(np.median(row)) * k
            hi = np.where(row >= thr)[0]
            t_idx = [i for i in hi if i <= H * 0.40]
            b_idx = [i for i in hi if i >= H * 0.75]
            top = (max(t_idx) + 1) / H if t_idx else 0.0
            bot = (H - min(b_idx)) / H if b_idx else 0.0
            top = top + margin if top >= 0.03 else 0.0
            bot = bot + margin if bot >= 0.03 else 0.0
            # 必须转成 Python float：numpy 标量参与比较会产出 np.bool_，
            # 写进 meta.json 时 json.dumps 直接 TypeError
            #（2026-09-02 事故：7 次出片全挂在 "Object of type bool is not JSON serializable"）
            res = (float(min(top, 0.45)), float(min(bot, 0.30)))
    except Exception as e:
        print(f"[裁切] 贴片检测失败，退回不裁: {e}", file=sys.stderr)
    _OVERLAY_CACHE[key] = res
    return res


def source_frame_edge_text_exclusions(evidence,frame_index):
    """Keep shared edge overlays, localizing only incidental side writing."""
    marks=[]
    for row in evidence:
        x0,y0,x1,y1=row['rect']
        shared=y1<.30 or y0>.80
        if float(row['confidence'])>=.75 and (shared or (
                row.get('frame')==frame_index and (x1<.20 or x0>.80))):
            rect=(max(0,x0-.004),max(0,y0-.004),min(1,x1+.004),min(1,y1+.004))
            if rect not in marks:marks.append(rect)
    return marks


def detect_corner_logos_in_images(frame_paths, stable_ratio=0.5, max_area=0.02):
    """Require recognized, persistent corner text, not detector shapes alone."""
    try:
        import cv2
        import math
        engine = _ocr()
        clusters=[];evidence=[];got=0;explicit=[]
        for frame_no,fp in enumerate(frame_paths):
            f=cv2.imread(str(fp))
            if f is None:continue
            H,W=f.shape[:2];got+=1
            res,_=engine(f,use_det=True,use_rec=True,use_cls=True)
            for item in (res or []):
                if not isinstance(item,(list,tuple)) or len(item)!=3 or not isinstance(item[1],str):
                    raise VisualQualityError('角标OCR缺少文字识别结果，不能用形状框代替文字')
                box,text,confidence=item
                xs=[pt[0] for pt in box];ys=[pt[1] for pt in box]
                rect=(min(xs)/W,min(ys)/H,max(xs)/W,max(ys)/H)
                normalized=re.sub(r'\W+','',text).casefold()
                evidence.append(dict(frame=frame_no,text=text,confidence=float(confidence),rect=rect,
                                     image_height=H))
                if not normalized or float(confidence)<.75:continue
                if normalized=='园来滚雪球' and _inside_brand_watermark_region(rect,W,H):continue
                x0,y0,x1,y1=rect
                if (x1-x0)*(y1-y0)>max_area:continue
                if not ((x1<.35 or x0>.65) and (y1<.30 or y0>.70)):continue
                # A known platform name is positive evidence even when camera
                # cuts show it briefly or move it. Persistence remains required
                # for arbitrary background text and low-confidence OCR shapes.
                if float(confidence)>=.9 and any(mark in normalized for mark in
                        ('微博','weibo','bilibili','哔哩哔哩','抖音','douyin','快手','kuaishou')):
                    # Include the adjacent platform icon, not just its letters.
                    rh=y1-y0
                    mark=(max(0,x0-1.8*rh*H/W),max(0,y0-rh*.25),
                          min(1,x1+.01),min(1,y1+rh*.25))
                    if mark not in explicit:explicit.append(mark)
                hit=next((c for c in clusters if all(abs(rect[k]-c['rect'][k])<.03 for k in range(4))
                          and __import__('difflib').SequenceMatcher(None,normalized,c['text']).ratio()>=.7),None)
                if hit:hit['frames'].add(frame_no)
                else:clusters.append(dict(rect=rect,text=normalized,frames={frame_no}))
        if not got:raise VisualQualityError('OCR没有读到任何封面帧')
        found=[c['rect'] for c in clusters if len(c['frames'])>=max(2,math.ceil(got*stable_ratio))]
        found=[rect for rect in found if not any(
            mark[0]<=rect[0] and mark[1]<=rect[1] and mark[2]>=rect[2] and mark[3]>=rect[3]
            for mark in explicit)]
        found.extend(explicit)
        if frame_paths:
            (Path(frame_paths[0]).parent/'corner_ocr.json').write_text(json.dumps(dict(
                engine='rapidocr_detection_and_recognition',sampled_frames=got,
                min_confidence=.75,evidence=evidence,logos=found),ensure_ascii=False,indent=2))
        return found
    except VisualQualityError:
        raise
    except Exception as e:
        raise VisualQualityError(f'封面OCR角标复检失败：{e}') from e


def source_edge_text_exclusions(evidence, *, shot_crop=False):
    """Long source captions/disclaimers span the middle, outside corner rules."""
    result=[]
    # OCR splits a wide header into adjacent words. Measure the whole line
    # before applying the width/length rule, without changing recognized text.
    lines=[]
    for row in sorted(evidence,key=lambda r:(str(r.get('frame')),r['rect'][0])):
        if float(row.get('confidence') or 0)<.75:
            continue
        x0,y0,x1,y1=map(float,row['rect'])
        if y1>.18:
            continue
        line=next((g for g in lines if g['frame']==row.get('frame')
            and min(g['rect'][3],y1)-max(g['rect'][1],y0)>=min(g['rect'][3]-g['rect'][1],y1-y0)*.5
            and x0<=g['rect'][2]+.04 and x1>=g['rect'][0]-.04),None)
        if line:
            a,b,c,d=line['rect'];line['rect']=[min(a,x0),min(b,y0),max(c,x1),max(d,y1)]
            line['text']+=str(row.get('text') or '')
        else:
            lines.append(dict(row,rect=[x0,y0,x1,y1],frame=row.get('frame'),text=str(row.get('text') or '')))
    # In actual source66 renders, a cropped-off header stayed in every frame
    # but recognition confidence fell below .75 precisely because letters were
    # cut in half. Require repeated geometry at the top edge, not readable text.
    clipped=[r for r in evidence if float(r.get('confidence') or 0)>=.5
        and len(re.sub(r'\W+','',str(r.get('text') or '')))>=3
        and r['rect'][1]<=.005 and .03<=r['rect'][3]-r['rect'][1]<=.10
        and r['rect'][2]-r['rect'][0]>=.4]
    for row in clipped:
        near=[r for r in clipped if max(abs(a-b) for a,b in zip(r['rect'],row['rect']))<=.03]
        if len({r.get('frame') for r in near if r.get('frame') is not None})>=3:
            result.append((0,0,1,min(1,max(r['rect'][3] for r in near)+.015)))
            break
    # Source5's short clip retained changing subtitle bottoms: after cropping,
    # OCR read only “样坚定” / “由器产”, below the old eight-character rule.
    # Two different Chinese fragments at the same bottom band are stronger
    # evidence of captions than one incidental sign or an isolated OCR guess.
    bottom_fragments=[r for r in evidence if float(r.get('confidence') or 0)>=.65
        and len(re.findall(r'[\u4e00-\u9fff]',str(r.get('text') or '')))>=3
        and r.get('frame') is not None and r['rect'][1]>=.85 and r['rect'][3]>=.975
        and .025<=r['rect'][3]-r['rect'][1]<=.15
        and r['rect'][2]-r['rect'][0]>=.25]
    for row in bottom_fragments:
        near=[r for r in bottom_fragments if abs(r['rect'][1]-row['rect'][1])<=.025]
        if len({r['frame'] for r in near})>=2 and len({r['text'] for r in near})>=2:
            result.append((0,max(0,min(r['rect'][1] for r in near)-.015),1,1))
            break
    for row in [*evidence,*lines]:
        x0,y0,x1,y1=map(float,row['rect'])
        text=re.sub(r'\W+','',str(row.get('text') or ''))
        # Actual 0915 render: a moving red “听初果复利” source wordmark
        # crossed the guest's chest. OCR read it as “昕初果复利” with .929
        # confidence, but the generic 8-character/edge rule discarded it.
        # Keep the measured band before locking the shot crop, and reject it
        # on the final live region too. Never erase/paint over source pixels.
        if (float(row.get('confidence') or 0)>=.85 and y0>=.55
                and re.search(r'[听昕]初果复利',text)):
            # OCR boxes are in source pixels. Keep a measured two-pixel safety
            # border instead of a fractional-height margin: 0.005 became 3.1px
            # on the real 620px source and lost the last usable chin margin.
            # Legacy evidence without dimensions retains its conservative band.
            height=float(row.get('image_height') or 0)
            top=(int(y0*height+1e-6)-2)/height if height>0 else y0-.005
            rect=(0,max(0,top),1,1)
            if rect not in result:result.append(rect)
            continue
        # An explicit source credit wholly on the right is not a full-width
        # title. Exclude through the right edge including split logos. This
        # is only for proposing a shot crop, never for verifying the render.
        if (shot_crop and x0>=.54 and y0>.005 and y1<=.18 and x1-x0>=.15
                and float(row.get('confidence') or 0)>=.75 and text.startswith('视频来源')):
            rect=(x0-.02,0,1,min(1,y1+.025))
            if rect not in result:result.append(rect)
            continue
        if float(row.get('confidence') or 0)<.75 or len(text)<8 or x1-x0<.35:
            continue
        if y0>=.80:
            rect=(0,max(0,y0-.015),1,1)
        elif y1<=.18:
            rect=(0,0,1,min(1,y1+.015))
        else:
            continue
        if rect not in result:result.append(rect)
    # Library220 has a two-line headline: its first line ends at .138,
    # while the second ends at .196. The old .18 edge cutoff removed only
    # the first line, leaving unrecognizable yellow letter bottoms in finals.
    # Extend only an established header with aligned, nearby lines in the
    # SAME frame. Never classify arbitrary central scene text as a header.
    wide=[r for r in [*evidence,*lines] if float(r.get('confidence') or 0)>=.75
          and len(re.sub(r'\W+','',str(r.get('text') or '')))>=8
          and r['rect'][2]-r['rect'][0]>=.35]
    for anchor in wide:
        if anchor.get('frame') is None or anchor['rect'][3]>.18:
            continue
        current=anchor
        for _ in range(2):
            a,b,c,d=map(float,current['rect'])
            adjacent=[r for r in wide if r.get('frame')==anchor.get('frame')
                and r['rect'][1]>=d and r['rect'][3]<=.27
                and r['rect'][1]-d<=min(d-b,r['rect'][3]-r['rect'][1])*.65
                and abs(r['rect'][0]-a)<=.06 and abs(r['rect'][2]-c)<=.06]
            if not adjacent:
                break
            current=min(adjacent,key=lambda r:r['rect'][1])
            band=(0,0,1,min(1,float(current['rect'][3])+.015))
            if band not in result:result.append(band)
    # Portrait reposts can have a three-line title immediately above an
    # inset interview. A clipped last line is not readable by final OCR.
    # Require three separate aligned wide lines in the same source frame.
    if shot_crop:
        headers=[r for r in wide if r.get('frame') is not None
                 and r['rect'][2]-r['rect'][0]>=.65 and .17<=r['rect'][1]<r['rect'][3]<=.40
                 and .016<=r['rect'][3]-r['rect'][1]<=.055 and r['confidence']>=.9]
        for top in headers:
            if top['rect'][1]>.26:continue
            line=top
            for _ in range(2):
                a,b,c,d=line['rect']
                below=[r for r in headers if r['frame']==top['frame']
                       and 0<=r['rect'][1]-d<=.035
                       and abs(r['rect'][0]-a)<=.065 and abs(r['rect'][2]-c)<=.065]
                if not below:break
                line=min(below,key=lambda r:r['rect'][1])
            else:
                band=(0,0,1,line['rect'][3]+.003125)
                if band not in result:result.append(band)
    return result


def selected_frame_logos(frame, directory, index, shot_local=False):
    """Inspect selected source shots, including logos missed in a long mother."""
    import cv2
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    path=directory/f'source-{index}.jpg'
    if not cv2.imwrite(str(path),frame):
        raise VisualQualityError('选段来源角标抽帧失败')
    logos=detect_corner_logos_in_images([path],max_area=.04)
    evidence=json.loads((directory/'corner_ocr.json').read_text())['evidence']
    marks=logos+source_edge_text_exclusions(evidence,shot_crop=True)
    if shot_local:
        # A central backdrop follows the camera, unlike a global corner
        # overlay. The tracker replaces these boxes on each detected cut.
        from source_publisher_marks import central_publisher_rects, corner_publisher_rects
        from recurring_handle import account_marks
        marks+=account_marks(evidence,shot_local=True)
        marks+=central_publisher_rects(evidence)
        marks+=corner_publisher_rects(evidence,frame)
    return marks


def verify_review_tiled_source_marks(src, start, end, proof_path):
    from source_publisher_marks import tiled_tianyu_marks
    import cv2

    cap = cv2.VideoCapture(str(src))
    samples = []
    try:
        for i in range(6):
            timestamp = start + (end-start)*(i+.5)/6
            cap.set(cv2.CAP_PROP_POS_MSEC, timestamp*1000)
            ok, frame = cap.read()
            if not ok:
                raise VisualQualityError('斜铺来源水印复检抽帧不足')
            samples.append(dict(time_sec=timestamp, marks=tiled_tianyu_marks(frame, _ocr())))
    finally:
        cap.release()
    hits = sum(bool(row['marks']) for row in samples)
    proof_path.write_text(json.dumps(dict(version=1, passed=hits<2, samples=samples),
                                     ensure_ascii=False, indent=2))
    if hits >= 2:
        raise VisualQualityError('原片存在多处斜铺半透明「天玉朋友圈」水印，禁止作为新版对照片')


def selected_segment_exclusions(src,start,duration,directory,initial=(),source_text=None):
    """Know recurring source text bands before locking the first shot's scale."""
    import cv2
    from stable_source_panel import candidate, exclusion
    from source_panel_clock import clock, recurring
    clocks={}
    panels={}
    marks=[tuple(r) for r in initial]
    cap=cv2.VideoCapture(str(src));fps=cap.get(cv2.CAP_PROP_FPS)
    try:
        if fps<=0:raise VisualQualityError('来源文字预检无法读取帧率')
        for i in range(6):
            index=round((start+duration*(i+.5)/6)*fps)
            cap.set(cv2.CAP_PROP_POS_FRAMES,index);ok,frame=cap.read()
            if not ok:raise VisualQualityError('来源文字预检抽帧不足')
            if abs(cap.get(cv2.CAP_PROP_POS_FRAMES)-index-1)<=.5:
                panels[index]=candidate(frame)
            for rect in selected_frame_logos(frame,directory,index):
                if tuple(rect) not in marks:marks.append(tuple(rect))
            if index in panels and index not in clocks:
                try:
                    rows=json.loads((Path(directory)/'corner_ocr.json').read_text())['evidence']
                    clocks[index]=clock(frame,rows,_ocr())
                except (OSError,ValueError,TypeError,KeyError,RuntimeError,cv2.error):
                    clocks[index]=None
            if source_text is not None:
                # Each single-frame OCR report numbers its frame zero.
                # Keep actual source indices so repeated frames cannot vote twice.
                evidence=json.loads((Path(directory)/'corner_ocr.json').read_text())['evidence']
                source_text.extend(dict(row,frame=index) for row in evidence)
    finally:
        cap.release()
    from replay_evidence import repeated_columns
    marks.extend(repeated_columns(source_text or []))
    marks.extend(recurring(clocks))
    marks.extend(rect for rect in exclusion(panels) if rect not in marks)
    return marks


def detect_corner_logos(src, frames=10, stable_ratio=0.5, max_area=0.02,
                        strict=False):
    """检测常驻角落台标/水印，返回归一化框列表 [(x0,y0,x1,y1), ...]。

    背景（2026-09-03 用户发现 BV1QRt96GETb 右上角残留「投资大佬说 bilibili」）：
    此前的裁切只处理上下横向条带，完全没覆盖角落 logo。而 B站会给**所有**上传
    视频自动打「UP名 + bilibili」右上角水印，只要素材来自 B站就一定带别人的名字，
    这不是个例而是通例。

    判定条件（三者同时满足才算角标）：
      1. 跨帧位置固定（±3%）—— 排除会动的画面内容
      2. 面积 < 2% —— 排除大标题条
      3. 落在四角区域 —— 排除画面中部的字幕
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        if strict:
            raise VisualQualityError("缺少 OpenCV/Numpy，无法执行角标检测")
        return []
    try:
        engine = _ocr()
        cap = cv2.VideoCapture(str(src))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if not (W and H and total):
            cap.release()
            return []
        boxes = []
        got = 0
        for i in range(frames):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + 0.5) / frames))
            ok, f = cap.read()
            if not ok:
                continue
            got += 1
            res, _ = engine(f, use_det=True, use_rec=False, use_cls=False)
            for b in (res or []):
                xs = [pt[0] for pt in b]
                ys = [pt[1] for pt in b]
                boxes.append((min(xs) / W, min(ys) / H, max(xs) / W, max(ys) / H))
        cap.release()
        if not got:
            return []
        # 聚类：位置几乎不变的框
        clusters = []
        for b in boxes:
            hit = None
            for c in clusters:
                if all(abs(b[k] - c["r"][k]) < 0.03 for k in range(4)):
                    hit = c
                    break
            if hit:
                hit["n"] += 1
            else:
                clusters.append({"r": b, "n": 1})
        out = []
        for c in clusters:
            if c["n"] < max(2, int(got * stable_ratio)):
                continue
            x0, y0, x1, y1 = c["r"]
            if (x1 - x0) * (y1 - y0) > max_area:
                continue
            in_corner = (x1 < 0.35 or x0 > 0.65) and (y1 < 0.30 or y0 > 0.70)
            if in_corner:
                out.append((x0, y0, x1, y1))
        return out
    except Exception as e:
        if strict:
            raise VisualQualityError(f"角标检测失败：{e}") from e
        print(f"[角标] 检测失败: {e}", file=sys.stderr)
        return []


def delogo_filter(boxes, W, H, pad=4):
    """把角标框转成 ffmpeg delogo 滤镜串。

    用 delogo 而不是高斯模糊：2026-09-01 试过整块模糊，盲评 3/10（「像连人一起
    打了码」），比不处理更差。delogo 用周围像素插值填补，对半透明水印（B站自动
    水印）效果好；对不透明实心台标会留下轻微痕迹，那类素材应在选片阶段减分淘汰。
    """
    parts = []
    for x0, y0, x1, y1 in boxes:
        x = max(1, int(x0 * W) - pad)
        y = max(1, int(y0 * H) - pad)
        w = min(W - x - 1, int((x1 - x0) * W) + pad * 2)
        h = min(H - y - 1, int((y1 - y0) * H) + pad * 2)
        if w >= 8 and h >= 8:
            parts.append(f"delogo=x={x}:y={y}:w={w}:h={h}")
    return ",".join(parts)


def safe_crop_plan(src, W, H, stable=0.4, clean=0.24, max_cut=0.30, coverage=None):
    """算安全裁切方案 (crop_w, crop_h, crop_x, crop_y)，只为「腾出干净的字幕位」。

    历史教训（2026-09-01 三次迭代）：
      ① 按检测带裁掉所有贴片 → 中部贴片去不掉、还切到人头，失败回滚；
      ② 高斯模糊遮挡 → 盲评 3/10，比不处理更差；
      ③ 固定裁检测到的底部带 → 多行字幕只切掉一行，16 组只过 11 组(69%)。
    现在的做法：用 OCR 逐行统计「文字覆盖帧比例」，**从底部往上裁到干净为止**。

    参数：
      stable  行覆盖率 ≥ 此值视为常驻文字（贴片/硬字幕）
      clean   裁完后底部区域允许的最大覆盖率
      max_cut 总裁切上限（当前生产30%）；裁后仍须保留人脸和通过成片复检。
              超过调用方设定上限不再硬切，转人物卡重建。
    """
    cov = ocr_row_coverage(src) if coverage is None else coverage
    if not any(cov):
        return None
    # 第一步永远是：底部本来就干净吗？干净就别裁。
    # 2026-09-02 实测（ly-0902-50cd97 格隆专访）：底部 15% 覆盖率 0.00 完全干净，
    # 字幕带其实在 70~75%。算法却从底部往上够那条带子，算出要裁 33%，
    # 裁完新底部落在人物区（0.29 零星文字）反而不干净 → 6 次全放弃。
    # 正解：底部干净就直接用，我们的字幕烧在原底部即可，一刀都不用裁。
    # 检查窗口取 70~90%：2026-09-02 实测 5 条真实素材，字幕带集中在 65~87%，
    # 而 90~100% 普遍是 0.00（视频底部有安全边距）。
    # 最初用 85~100% 做窗口，正好落在空白区，把 8 条本该裁的误判成「干净」。
    # A narrow persistent subtitle occupies only 2–4% of image height. Averaging
    # it over 20 rows incorrectly called it clean, especially below row 90.
    # Use the same consecutive-row evidence as the hard-subtitle detector.
    band_run=0; persistent_band=False
    for coverage in cov[55:98]:
        band_run=band_run+1 if coverage>=stable else 0
        if band_run>=2:persistent_band=True;break
    if not persistent_band:
        print('[裁切] 未检出持续底部字幕带，无需裁切')
        return None
    # Remove every measured persistent lower band. Stopping after the bottom
    # line left a second subtitle row, then the final gate rejected the source.
    # Keep the original crop budget; never clamp an over-budget plan into one
    # that knowingly retains source text.
    limit = int(max_cut * 100)
    bands=[];begin=None
    for i in range(55,99):
        if i<98 and cov[i]>=stable:
            if begin is None:begin=i
        elif begin is not None:
            if i-begin>=2:bands.append((begin,i))
            begin=None
    bot=(100-min(a for a,b in bands)+3) if bands else 0
    if bot>limit:
        print(f'[裁切] 完整字幕带需要裁{bot}%，超过{limit}%上限')
        return None
    # 顶部：只裁小块（大块说明是标题包装，这种素材本就该在选片淘汰）
    top = 0
    for i in range(0, 20):
        if cov[i] >= stable:
            top = i + 1
    if top > 15:
        print(f"[裁切] 顶部文字 {top}% > 15%（大字标题包装），不裁顶部")
        top = 0
    elif top:
        top = min(15, top + 2)
    if top + bot > max_cut * 100:
        print(f"[裁切] 总裁切量 {top + bot}% > {max_cut:.0%}，放弃裁切（保画面）")
        return None
    if top + bot < 2:
        return None
    # 裁完后底部是否干净（留给我们自己的字幕）
    keep_lo, keep_hi = top, 100 - bot
    tail = cov[max(keep_lo, keep_hi - 15):keep_hi]
    if tail and sum(tail) / len(tail) > clean:
        print(f"[裁切] 裁 {top}%/{bot}% 后底部仍有文字（{sum(tail)/len(tail):.0%}），放弃")
        return None
    top_px = int(H * top / 100) // 2 * 2
    bot_px = int(H * bot / 100) // 2 * 2
    crop_h = (H - top_px - bot_px) // 2 * 2
    crop_w = W // 2 * 2
    if not _face_survives(src, top_px, crop_h):
        print("[裁切] 裁切后检不出人脸，回退不裁")
        return None
    print(f"[裁切] 顶{top}% 底{bot}% → {crop_w}x{crop_h}（保留 {crop_w*crop_h/(W*H):.0%}）")
    return crop_w, crop_h, 0, top_px


def _face_survives(src, top_px, crop_h, samples=6):
    """裁切后还能否检出人脸。切到脸的裁法一律不要。"""
    try:
        import cv2
        cap = cv2.VideoCapture(str(src))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cascade = _cascade(cv2.data.haarcascades +
                           "haarcascade_frontalface_default.xml")
        before = after = 0
        for i in range(samples):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + 0.5) / samples))
            ok, f = cap.read()
            if not ok:
                continue
            g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
            if len(cascade.detectMultiScale(g, 1.1, 4, minSize=(28, 28))):
                before += 1
            gc = g[top_px:top_px + crop_h, :]
            if gc.size and len(cascade.detectMultiScale(gc, 1.1, 4, minSize=(28, 28))):
                after += 1
        cap.release()
        if before == 0:
            return True                    # 原片本来就没脸（如图表/资料画面），不拦
        return after >= before * 0.7       # 裁后人脸帧数不能掉太多
    except Exception as e:
        print(f"[裁切] 人脸校验失败({e})，保守起见不裁", file=sys.stderr)
        return False


def has_hard_watermark(src):
    """检测视频是否有难以裁除的水印(画面中间的 logo)。
    检查画面四角和中间是否有固定位置的半透明 logo。
    """
    try:
        import cv2
        cap = cv2.VideoCapture(str(src))
        if not cap.isOpened():
            return False
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if total <= 0:
            return False
        cap.set(cv2.CAP_PROP_POS_FRAMES, total // 2)
        ret, frame = cap.read()
        cap.release()
        if not ret or frame is None:
            return False
        h, w = frame.shape[:2]
        # 检查中间区域是否有固定 logo
        center = frame[int(h*0.4):int(h*0.6), int(w*0.4):int(w*0.6)]
        gray = cv2.cvtColor(center, cv2.COLOR_BGR2GRAY)
        _, binary = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY)
        logo_ratio = cv2.countNonZero(binary) / (center.size / 3)
        return logo_ratio > 0.1  # 10% 以上白色像素 → 可能有中间水印
    except Exception:
        return False


def _chunk_by_time(cues, chunk_sec=360):
    """长视频按时间均分成多段（每段约 chunk_sec 秒）。
    返回 [(start_idx, end_idx), ...] 每段的 cues 索引区间。
    不足 1.5 段就不拆，返回整段。"""
    if not cues:
        return []
    total = cues[-1]["end"] - cues[0]["start"]
    if total <= chunk_sec * 1.5:
        return [(0, len(cues) - 1)]
    chunks = []
    start_idx = 0
    seg_start = cues[0]["start"]
    for i in range(1, len(cues)):
        if cues[i]["end"] - seg_start >= chunk_sec:
            chunks.append((start_idx, i - 1))
            start_idx = i
            seg_start = cues[i]["start"]
    chunks.append((start_idx, len(cues) - 1))
    return chunks


# 园园对同场 57:53 访谈公开拆出的 13 条时长（秒）。专用对标模式按这个
# 长短结构分配 13 个连续内容窗口；窗口额外均摊未入选的谈话时间，让 LLM
# 仍能在完整上下文里挑到语义闭合的观点，而不是机械截固定分钟数。
COMPETITOR_13_DURATION_PROFILE = [541, 160, 116, 197, 68, 100, 46,
                                  244, 136, 69, 220, 83, 604]


def _chunk_by_duration_profile(cues, profile):
    """按目标时长比例把整场讲话切成固定数量的内容窗口。"""
    if not cues or not profile:
        return []
    total = cues[-1]["end"] - cues[0]["start"]
    selected = float(sum(profile))
    gap = max(0.0, total - selected) / len(profile)
    boundaries = []
    elapsed = cues[0]["start"]
    for duration in profile[:-1]:
        elapsed += float(duration) + gap
        boundaries.append(elapsed)
    chunks = []
    start = 0
    for boundary in boundaries:
        end = start
        while end + 1 < len(cues) and cues[end + 1]["end"] <= boundary:
            end += 1
        chunks.append((start, max(start, end)))
        start = min(len(cues) - 1, end + 1)
    chunks.append((start, len(cues) - 1))
    return chunks


def _dedup_chunks_char(chunks, cues, sim_threshold=0.90):
    """字符级去重：逐字/高度相同的段直接去重（保留最早一段）。

    2026-08-29 补盲区：LLM 观点去重对「完全相同的两段」可能漏删（c94dbf 实测
    段1段2 逐字相同却都保留），故先用 difflib 把这种极端重复兜底掉，
    剩下的语义重复再交给 LLM。阈值 0.90 只抓「几乎逐字相同」，不误杀语义相似。
    """
    if len(chunks) <= 1:
        return chunks
    kept = []
    for cand in chunks:
        a, b = cand
        ta = "".join(cues[i]["text"] for i in range(a, b + 1))
        dup = False
        for ka, kb in kept:
            tk = "".join(cues[i]["text"] for i in range(ka, kb + 1))
            if difflib.SequenceMatcher(None, ta, tk).ratio() >= sim_threshold:
                dup = True
                break
        if not dup:
            kept.append(cand)
    if len(kept) < len(chunks):
        print(f"[字符去重] {len(chunks)} 段 → {len(kept)} 段（逐字重复兜底）")
    return kept


def _dedup_chunks_by_llm(chunks, cues, api_key, work):
    """LLM 观点去重：长视频多段里，观点重复的段只保留信息量最丰富的一段。

    2026-08-29：a987c4 拆 7 段但「AI风险/红海/泡沫」反复讲，是语义级重复
    （字符相似度仅 0.04~0.20，difflib 抓不到），必须 LLM 判断观点重复。
    保守降级：LLM 不可用 / 解析异常 / 结果异常 → 全部保留，绝不多删。
    """
    if len(chunks) <= 1 or not api_key:
        return chunks
    cache = _text_cache(work / "chunks_dedup.json")
    if cache.exists():
        try:
            keep0 = json.loads(cache.read_text(encoding="utf-8"))
            kept = [chunks[i] for i in keep0 if 0 <= i < len(chunks)]
            if len(kept) >= 2:
                return kept
        except Exception:
            pass
    segs = []
    for i, (a, b) in enumerate(chunks):
        txt = "".join(cues[j]["text"] for j in range(a, b + 1))
        segs.append(f"[段{i+1}]{txt[:180]}")
    prompt = ("下面是同一个访谈视频按时间切出的 " + str(len(chunks)) + " 段字幕。\n"
              "请判断哪些段讲的「观点重复」（同一个意思/同一个观点反复讲）。\n"
              "规则：观点重复的几段，只保留信息量最丰富的一段，其余删除；观点不重复的段全部保留。\n"
              "只输出 JSON 数组，元素是要【保留】的段编号（从 1 开始），如 [1,2,4,6]。不要输出其他内容。\n\n"
              + "\n".join(segs))
    try:
        out = llm([{"role": "user", "content": prompt}], api_key, temperature=0.0, max_tokens=200)
        nums = parse_llm_json_array(out)
    except Exception as e:
        print(f"[去重] LLM/解析异常，跳过: {e}")
        return chunks
    keep0 = sorted({n - 1 for n in nums if isinstance(n, int) and 1 <= n <= len(chunks)})
    if len(keep0) < 2:
        return chunks  # 结果异常（只剩 0/1 段）→ 保守全保留
    cache.write_text(json.dumps(keep0, ensure_ascii=False), encoding="utf-8")
    print(f"[去重] {len(chunks)} 段 → 保留 {len(keep0)} 段（LLM 观点去重）")
    return [chunks[i] for i in keep0]


def _wrap_audio_card_title(title, chars_per_line, max_lines=3):
    """按词边界排高密度标题，并把 ``100倍``、``30年`` 当不可拆原子。"""
    try:
        import jieba as _jieba
        import logging as _logging
        _jieba.setLogLevel(_logging.ERROR)
        raw_atoms = list(_jieba.cut(title))
    except ImportError:
        raw_atoms = list(title)

    phrase_atoms = []
    i = 0
    while i < len(raw_atoms):
        atom = raw_atoms[i]
        if (atom in {"最", "更", "很"} and i + 1 < len(raw_atoms)
                and raw_atoms[i + 1]
                and raw_atoms[i + 1][0] not in "，。！？；：、,.!?;"):
            phrase_atoms.append(atom + raw_atoms[i + 1])
            i += 2
            continue
        phrase_atoms.append(atom)
        i += 1

    atoms = []
    for atom in phrase_atoms:
        if (atom in {"%", "倍", "万", "亿", "年", "元"} and atoms
                and re.fullmatch(r"\d+(?:\.\d+)?", atoms[-1])):
            atoms[-1] += atom
        elif len(atom) > chars_per_line:
            atoms.extend(atom[i:i + chars_per_line]
                         for i in range(0, len(atom), chars_per_line))
        else:
            atoms.append(atom)

    lines = []
    current = ""
    for atom in atoms:
        if len(current) + len(atom) > chars_per_line and current:
            if atom and atom[0] in "，。！？；：、,.!?;的了着过吧呢吗啊呀":
                current += atom
                continue
            lines.append(current)
            current = ""
        current += atom
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        if len(title) <= chars_per_line * max_lines:
            # 英文长词/空格可能浪费一整行；容量足够时退回定宽，不丢任何字符。
            return [title[i:i + chars_per_line]
                    for i in range(0, len(title), chars_per_line)]
        raise VisualQualityError(
            f"音频卡标题超过 {max_lines} 行容量，拒绝截断：{title}")
    return lines


def _audio_card_display_topic(topic, speaker=""):
    """把投稿标题变成卡片常驻标题，同时保留竞品式信息密度。"""
    text = re.sub(r"\s+", " ", topic or "投资观点精选").strip()
    if speaker:
        escaped = re.escape(speaker)
        text = re.sub(
            rf'^[“\"]?股神[”\"]?\s*{escaped}\s*[：:]\s*', "", text)
        text = re.sub(rf'^{escaped}\s*[：:]\s*', "", text)
    if len(text) > AUDIO_CARD_TOPIC_MAX_CHARS:
        text = text[:AUDIO_CARD_TOPIC_MAX_CHARS - 1] + "…"
    return text


def _audio_card_topic_tag(text, speaker):
    if '片仔癀' in (text or ''):
        return f"{speaker}｜片仔癀"
    if '药企' in (text or ''):
        return f"{speaker}｜医药"
    for keyword in ("医药", "中药", "消费", "白酒", "AI", "科技", "机器人",
                    "老龄化", "价值投资", "股市"):
        if keyword.lower() in (text or "").lower():
            return f"{speaker}｜{keyword}"
    return f"{speaker}｜投资观点"


def _audio_card_emphasis_colors(text):
    """为强数字、冲突词和赛道词生成园园式红黄蓝标题层级。"""
    yellow = (255, 210, 24)
    blue = (35, 86, 170)
    red = (226, 45, 39)
    colors = [yellow] * len(text)
    for pattern, color in (
        (r"AI|科技|医药|中药|片仔癀|药企|消费|白酒|老龄化|行业|国家", blue),
        (r"\d+(?:\.\d+)?%?|[零一二三四五六七八九十百千万亿]+倍|"
         r"万倍|百倍|亿|首富|发财|赚钱|机会|风险|上涨|下跌|涨|跌|牛市|三四席|不敢", red),
    ):
        for match in re.finditer(pattern, text, re.I):
            for i in range(match.start(), match.end()):
                colors[i] = color
    return colors


def _draw_emphasis_line(draw, xy, text, font, stroke_width, stroke_fill,
                        centered=True):
    """逐字绘制强调色，保持整行居中或从指定 x 起绘制。"""
    x, y = xy
    widths = [draw.textlength(ch, font=font) for ch in text]
    if centered:
        x -= sum(widths) / 2
    for ch, width, color in zip(
            text, widths, _audio_card_emphasis_colors(text)):
        draw.text((int(x), y), ch, font=font, fill=color,
                  stroke_width=stroke_width, stroke_fill=stroke_fill)
        x += width


def extract_audio_card_portrait(reference_image, out_path):
    """从身份门禁的权威参考照提取目标人物肖像。

    多人访谈里“最大脸”经常是主持人，不能再从原片盲取。参考照已经由
    ``verify_source_identity`` 下载并作为 VLM 的身份基准；若参考照不可用，
    宁可回退通用人物图标，也不把其他嘉宾放进主讲人卡片。
    """
    try:
        import cv2
        frame = cv2.imread(str(reference_image))
        if frame is None:
            return None
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = _cascade(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        ).detectMultiScale(gray, 1.1, 4, minSize=(48, 48))
        if len(faces) == 0:
            return None
        x, y, w, h = max(faces, key=lambda box: box[2] * box[3])
        H, W = frame.shape[:2]
        # 参考图本身可能是采访海报；1.45 倍足以保留头肩，同时避免把两侧
        # 栏目文字裁进圆形肖像。过宽的 1.75 倍在真实样片中带入了“人说”残字。
        side = int(max(w, h) * 1.45)
        side = min(side, W, H)
        if side < max(w, h):
            return None
        cx = x + w // 2
        cy = y + h // 2 + int(h * 0.22)
        x0 = max(0, min(W - side, cx - side // 2))
        y0 = max(0, min(H - side, cy - side // 2))
        crop = frame[y0:y0 + side, x0:x0 + side]
        if crop.size == 0:
            return None
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(out_path), crop):
            return None
        return out_path
    except Exception as e:
        print(f"[音频卡] 肖像提取失败，使用通用人物图标: {e}", file=sys.stderr)
        return None


def make_audio_card(out_path, speaker, topic, width=None, height=None,
                    portrait_path=None, require_portrait=False, cover_style=None, live_video=False,
                    live_theme=None, live_region=None, source_sha256=None):
    """生成不携带第三方字幕/角标的品牌音频卡。

    只在原画无法安全清理时使用。背景、文案和品牌均由本流水线生成；原素材
    仅贡献已通过人物核验的讲话音频，避免把模糊/涂抹后的脏画面硬塞进成片。
    """
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    width = int(width or AUDIO_CARD_WIDTH)
    height = int(height or AUDIO_CARD_HEIGHT)
    vertical = height > width
    from presentation import live_card_layout
    live_theme = live_theme or os.environ.get('LIVE_CARD_THEME', 'contrast')
    contrast = live_video and vertical and live_card_layout(live_theme)['live_card_theme'] == 'contrast'
    # Recent reference inspection distinguishes native landscape interviews
    # from black portrait quote cards. Keep verified geometry, change paint only.
    image = Image.new("RGB", (width, height), (232, 231, 226))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        blend = y / max(1, height - 1)
        color = (int(238 - 15 * blend), int(237 - 14 * blend),
                 int(232 - 12 * blend))
        draw.line((0, y, width, y), fill=color)
    if contrast:
        draw.rectangle((0, 0, width, height), fill=(10, 10, 10))

    font_path = next((x for x in (
        os.environ.get("AUDIO_CARD_FONT_FILE"),
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ) if x and Path(x).exists()), None)
    if not font_path:
        raise VisualQualityError("音频卡缺少中文字体，拒绝生成方框字成片")
    index = _sc_face_index(font_path) if font_path and font_path.endswith(".ttc") else 0
    unit = (min(width / 720, height / 1280) if vertical
            else min(width / 1280, height / 720))
    headline_size = max(34, int((52 if vertical else 58) * unit))
    topic_size = max(25, int((43 if vertical else 40) * unit))
    small_size = max(18, int((22 if vertical else 24) * unit))
    headline_font = (ImageFont.truetype(font_path, headline_size, index=index)
                     if font_path else ImageFont.load_default())
    topic_font = (ImageFont.truetype(font_path, topic_size, index=index)
                  if font_path else ImageFont.load_default())
    small_font = (ImageFont.truetype(font_path, small_size, index=index)
                  if font_path else ImageFont.load_default())

    display_topic = _audio_card_display_topic(topic, speaker)

    cover_face_box = None
    if vertical:
        # v3 固定坐标：标签 96~142，主标题 165~325，人物 360~830，
        # 字幕留白 874~1040，来源说明 1080~1160。
        from reviewed_source_context import historical_tag
        tag = (historical_tag(source_sha256, speaker) if live_video else None) or _audio_card_topic_tag(display_topic, speaker)
        tag_bbox = draw.textbbox((0, 0), tag, font=small_font)
        tag_w = tag_bbox[2] - tag_bbox[0] + int(28 * unit)
        compact_header = live_region is not None and live_region['y'] < 325
        label_x = round(48 * unit)
        tag_y = round((36 if compact_header else 96) * unit)
        draw.rounded_rectangle(
            (label_x, tag_y, label_x + tag_w, tag_y + round(46 * unit)), radius=max(8, int(10 * unit)),
            fill=(38, 38, 38) if contrast else (35, 86, 170))
        draw.text((label_x + int(14 * unit), tag_y + round(5 * unit)), tag, font=small_font,
                  fill=(255, 255, 255))

        from presentation import cover_headline
        lines = cover_headline(topic, speaker)
        topic_size = max(34, int(58 * unit))
        topic_font = ImageFont.truetype(font_path, topic_size, index=index)
        line_h = int(topic_size * 1.15)
        title_y = round(165 * unit)
        title_top = round(150 * unit)
        title_limit = round(325 * unit)
        if compact_header:
            topic_size = round(52 * unit)
            topic_font = ImageFont.truetype(font_path, topic_size, index=index)
            line_h = round(56 * unit)
            title_y = round(101 * unit)
            title_top = title_y
            title_limit = live_region['y'] - round(12 * unit)
        title_boxes = []
        for i, line in enumerate(lines):
            draw.text((label_x, title_y + i * line_h), line, font=topic_font,
                      fill=((255, 220, 72) if i == 0 else (255, 255, 255)) if contrast else (24, 44, 66))
            title_boxes.append(draw.textbbox((label_x,title_y+i*line_h),line,
                               font=topic_font))
        if len(lines)>2 or any(b[0]<round(38 * unit) or b[2]>width-round(38 * unit)
                               or b[1]<title_top or b[3]>title_limit
                               for b in title_boxes):
            raise VisualQualityError('视频顶部短标题超出两行安全区域')
        Path(str(out_path)+'.title-proof.json').write_text(json.dumps({
            'version':1,'title':topic,'headline_lines':lines,'font_px':topic_size,
            'text_boxes':title_boxes,'max_lines':2,'bottom_limit':title_limit,
            'live_card_theme':live_theme if live_video else None,
            'matches_cover_headline':True},ensure_ascii=False,indent=2))

        region = live_region or LIVE_REGION
        x0, y0 = region['x'], region['y']
        x1, y1 = x0 + region['width'], y0 + region['height']
        draw.rounded_rectangle((x0, y0, x1, y1), radius=18,
                               fill=(218, 215, 206),
                               outline=(193, 151, 64), width=3)
        portrait_used = False
        if portrait_path and Path(portrait_path).is_file():
            try:
                portrait = Image.open(portrait_path).convert("RGB")
                portrait = ImageOps.fit(
                    portrait, (x1 - x0, y1 - y0),
                    method=Image.Resampling.LANCZOS)
                mask = Image.new("L", portrait.size, 0)
                ImageDraw.Draw(mask).rounded_rectangle(
                    (0, 0, portrait.size[0] - 1, portrait.size[1] - 1),
                    radius=16, fill=255)
                image.paste(portrait, (x0, y0), mask)
                portrait_used = True
            except Exception as e:
                print(f"[音频卡] 肖像嵌入失败，使用通用人物图标: {e}",
                      file=sys.stderr)
        if not portrait_used:
            if require_portrait:
                raise VisualQualityError("人物资料卡缺少可用真人参考图，禁止占位图出片")
            cx, head_y, head_r = width // 2, 505, 78
            draw.ellipse((cx - head_r, head_y - head_r, cx + head_r,
                          head_y + head_r), fill=(35, 48, 64))
            draw.rounded_rectangle((170, 590, 550, 790), radius=100,
                                   fill=(35, 48, 64))

        if not contrast and live_region is None:
            draw.rounded_rectangle((38, 874, 682, 1040), radius=18,
                                   fill=(249, 249, 247),
                                   outline=(214, 210, 200), width=2)
        footer_y = max(round(1080 * unit), y1 + round(24 * unit))
        disclaimer_y = footer_y + round(40 * unit)
        if disclaimer_y + 2 * small_size > height:
            raise VisualQualityError('视频来源和免责声明超出画布')
        draw.text((label_x, footer_y), ("公开发言原声｜原始访谈画面" if live_video else
                             "公开发言原声｜人物资料图，非现场画面"),
                  font=small_font, fill=(175, 175, 175) if contrast else (89, 94, 99))
        draw.text((label_x, disclaimer_y), AUDIO_CARD_DISCLAIMER, font=small_font,
                  fill=(160, 160, 160) if contrast else (105, 105, 105))
    else:
        # 16:9 封面：结论在左、人物在右且占 35%~45%，缩略图仍可辨认。
        panel = (46, 74, width - 46, height - 74)
        draw.rounded_rectangle(panel, radius=max(18, int(28 * unit)),
                               fill=(245, 242, 232),
                               outline=(193, 151, 64),
                               width=max(2, int(4 * unit)))
        icon_x, icon_y = int(width * 0.86), int(height * 0.46)
        icon_r = int(height * 0.19)
        portrait_used = False
        if portrait_path and Path(portrait_path).is_file():
            try:
                portrait = Image.open(portrait_path).convert("RGB")
                portrait = ImageOps.fit(
                    portrait, (icon_r * 2, icon_r * 2),
                    method=Image.Resampling.LANCZOS)
                mask = Image.new("L", portrait.size, 0)
                ImageDraw.Draw(mask).ellipse(
                    (0, 0, portrait.size[0] - 1, portrait.size[1] - 1),
                    fill=255)
                image.paste(portrait, (icon_x - icon_r, icon_y - icon_r), mask)
                draw.ellipse((icon_x - icon_r, icon_y - icon_r,
                              icon_x + icon_r, icon_y + icon_r),
                             outline=(193, 151, 64),
                             width=max(2, int(4 * unit)))
                portrait_used = True
            except Exception as e:
                print(f"[封面] 肖像嵌入失败，使用通用人物图标: {e}",
                      file=sys.stderr)
        if not portrait_used:
            if require_portrait:
                raise VisualQualityError(
                    "v4 封面未能嵌入已核验人物图，拒绝使用深色占位图")
            draw.ellipse((icon_x - icon_r, icon_y - icon_r,
                          icon_x + icon_r, icon_y + icon_r), fill=(35, 48, 64))
        tag = _audio_card_topic_tag(display_topic, speaker)
        draw.rounded_rectangle((72, 112, 330, 170), radius=12,
                               fill=(35, 86, 170))
        draw.text((90, 120), tag, font=small_font, fill=(255, 255, 255))
        # 与竖版统一为 14 字 × 3 行；展示标题已限制在 42 字内。
        from presentation import cover_headline
        lines = cover_headline(topic, speaker)
        cover_font_px = 100
        cover_font = ImageFont.truetype(font_path, cover_font_px, index=index)
        cover_boxes = []
        for i, line in enumerate(lines):
            _draw_emphasis_line(
                draw, (60, 238 + i * 128),
                line, cover_font, stroke_width=3,
                stroke_fill=(45, 28, 20), centered=False)
            cover_boxes.append(draw.textbbox((60,238+i*128),line,font=cover_font,stroke_width=3))
        draw.text((72, 560), "公开访谈原声 · 个人观点非投资建议", font=small_font,
                  fill=(89, 94, 99))
        from presentation import select_cover_style, dark_cover
        selected_style = select_cover_style(False, topic,
            cover_style or os.environ.get("COVER_STYLE", "auto"))
        if selected_style in {"dark", "light"}:
            image, lines, cover_font_px, cover_boxes, cover_face_box = dark_cover(
                portrait_path, topic, speaker, font_path, index, palette=selected_style)

    brand = Image.open(brand_watermark_path()).convert("RGBA")
    brand_w = round(width * BRAND_WATERMARK_WIDTH_RATIO) if vertical or live_video else int(width * COVER_BRAND_RATIO)
    brand_h = max(1, int(brand.height * brand_w / brand.width))
    brand = brand.resize((brand_w, brand_h), Image.LANCZOS)
    alpha = brand.getchannel("A").point(
        lambda value: int(value * BRAND_WATERMARK_OPACITY))
    brand.putalpha(alpha)
    margin = int(width * (0.035 if vertical
                          else BRAND_WATERMARK_MARGIN_RATIO))
    image.paste(brand, (width - brand_w - margin, margin), brand)
    out_path = Path(out_path)
    if out_path.suffix.lower() in {".jpg", ".jpeg"}:
        image.save(out_path, quality=93)
    else:
        image.save(out_path)
    if not vertical:
        from presentation import cover_proof, FEED_WIDE_CROP, FEED_SAFE_CROP
        cover_proof(image, out_path, lines, cover_font_px, cover_boxes,
                    style=selected_style, face_box=cover_face_box,
                    feed_crop=FEED_WIDE_CROP if selected_style in {'dark','light'} else FEED_SAFE_CROP)
    return out_path


def make_review_assets(final, out, suffix, duration_sec):
    """发布前固定生成 30 秒预览和 6 帧接触表，供人机双重抽检。"""
    preview = out / f"preview_30s{suffix}.mp4"
    sheet = out / f"contact_sheet_6{suffix}.jpg"
    preview_sec = max(1.0, min(30.0, float(duration_sec)))
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(final),
        "-t", f"{preview_sec:.3f}", "-c", "copy", str(preview),
    ], check=True)
    fps = 6.0 / max(1.0, float(duration_sec))
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(final),
        "-vf", f"fps={fps:.8f},scale=240:-2,tile=3x2:padding=6:margin=6",
        "-frames:v", "1", "-q:v", "2", str(sheet),
    ], check=True)
    if preview.stat().st_size < 1024 or sheet.stat().st_size < 1024:
        raise VisualQualityError("30秒预览或6帧接触表生成不完整")
    return preview.name, sheet.name


def verify_final_live_identity(final, work, speaker, api_key, suffix="", target_times=None,live_region=None,identity_region=None,
                               dialogue_footer=False, dialogue_region=None, story_motion_review=False,
                               independent_dialogue=False, profile_review=False):
    """Verify the actual moving window, excluding the template/reference portrait."""
    directory=Path(work)/f"final_identity{suffix}"
    directory.mkdir(exist_ok=True)
    frames=[]
    duration=float(probe(final,"format=duration"))
    times=target_times if target_times is not None else [duration*i/7 for i in range(1,7)]
    role_evidence={}
    if independent_dialogue and dialogue_region is None:
        raise VisualQualityError('独立对谈缺少完整原画复核区域')
    if dialogue_region is not None:
        if not dialogue_footer or target_times is not None or speaker!='林园' or identity_region is None:
            raise VisualQualityError('短插图对谈必须核验全片')
        from dialogue_roles import audit,midpoints
        ref=_download_speaker_reference(speaker,Path(work))
        track=audit(final,dialogue_region,ref,_local_face_models(),max(.45,LOCAL_FACE_COSINE_THRESHOLD),
                    allow_no_insert=independent_dialogue)
        if abs(track['samples']/track['fps']-duration)>.15:
            raise VisualQualityError('对谈解码时长不完整')
        # Preserve the six legacy observations. The independent, equal-bin
        # midpoint check below also spans the entire film, including the host.
        role_evidence=dict(role_review=track,legacy_times=times)
        times=midpoints(duration)
    if len(times)!=6 or any(not 0<=t<duration for t in times):
        raise VisualQualityError('成片人物复检的实际时间点无效')
    rect=live_region or LIVE_REGION
    # Native motion excludes caption movement. Identity needs the entire jaw.
    motion_rect=rect
    from presentation import PORTRAIT_LARGE_LIVE_REGION, portrait_review_layout
    if rect == PORTRAIT_LARGE_LIVE_REGION and identity_region is None:
        from live_motion import window_for_meta
        motion_rect=window_for_meta(dict(layout_proof=portrait_review_layout('contrast',rect)))
    rect=identity_region or rect
    crop=f'crop={rect["width"]}:{rect["height"]}:{rect["x"]}:{rect["y"]}'
    for i,t in enumerate(times+role_evidence.get('legacy_times',[]),1):
        path=directory/f"frame_{i}.jpg"
        subprocess.run(['ffmpeg','-y','-loglevel','error','-ss',str(t),
            '-i',str(final),'-vf',crop,'-frames:v','1',str(path)],
            check=True,timeout=45)
        frames.append(path)
    reference=_download_speaker_reference(speaker,Path(work))
    if role_evidence:
        legacy=_local_identity_verdict(reference,frames[6:],speaker,primary=True)
        if (len(set(legacy['same_person_frames']))<4 or legacy.get('watermark_texts')
                or legacy.get('confidence',0)<.75):
            raise VisualQualityError('对谈全片交叉复核不足')
        role_evidence.update(legacy_same=legacy['same_person_frames'],sampling_grid='six_equal_bin_centers')
        frames=frames[:6]
    verdict=_local_identity_verdict(reference,frames,speaker,primary=True)
    if (profile_review and speaker=='林园' and not dialogue_footer and target_times is None
            and identity_region is not None and rect['width']>rect['height']
            and 0<len(verdict.get('same_person_frames') or [])<5):
        from profile_track import recheck as profile_recheck
        verdict=profile_recheck(final,rect,reference,frames,verdict,_local_face_models(),
                                max(.45,LOCAL_FACE_COSINE_THRESHOLD),duration)
    if dialogue_footer:
        if target_times is not None or identity_region is None or speaker!='林园':
            raise VisualQualityError('对谈复核必须按成片全时段与整幅取样')
        from wide_dialogue import recheck
        verdict=recheck(reference,frames,verdict,_local_face_models(),max(.45,LOCAL_FACE_COSINE_THRESHOLD))
    elif (speaker=='林园' and identity_region is not None and target_times is None
          and rect['height']>rect['width'] and len(verdict.get('same_person_frames') or [])<5):
        from guest_panel import paired_verdict
        verdict=paired_verdict(reference,frames,verdict,_local_face_models(),LOCAL_FACE_COSINE_THRESHOLD)
    same={i for i in verdict.get('same_person_frames',[]) if type(i) is int and 1<=i<=6}
    proof={**verdict,**role_evidence,'version':1,'speaker':speaker,'sample_count':6,
           'primary_face':True,'media_sha256':_file_sha256(final),
           'sampling_scope':'verified_guest_turns' if target_times is not None else 'whole_timeline',
           'sample_times':times,'identity_region':rect}
    (directory/'verification.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
    if len(same)<5 or float(verdict.get('confidence') or 0)<.75:
        raise VisualQualityError(f'成片动态窗口目标人物不足5/6帧：{len(same)}/6')
    if verdict.get('watermark_texts'):
        raise VisualQualityError('成片动态窗口仍有外部台标/账号：'+str(verdict['watermark_texts']))
    from live_motion import verify_window
    motion = verify_window(final, motion_rect)
    if (not motion['passed'] and speaker=='林园' and target_times is None
            and identity_region is not None and motion_rect['width']>motion_rect['height']
            and story_motion_review):
        # Native interviews can place both people outside the canvas center.
        # Repeat on the encoded faces, keeping the original measurements too.
        from story_motion import recheck as recheck_motion
        motion=recheck_motion(final,motion_rect,native_landscape_detector(),motion)
        print('[现场人物动作复核] 分段命中',motion['moving_by_third'],flush=True)
    proof['motion'] = motion
    (directory/'verification.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
    if not motion['passed']:
        raise VisualQualityError('动态窗口缺少持续局部动作：疑似照片/背景板，不能作为真人视频发布')
    return proof


def verify_prepared_live_motion(tracked, proof_path, *, visible_rect=None):
    """Reject a static prepared window before expensive title/caption inference.

    This is additional early rejection only. The final, composed video still
    goes through verify_final_live_identity and the unchanged motion policy.
    """
    from live_motion import verify_window
    rect=visible_rect or dict(x=0,y=0,width=632,height=470)
    try:
        motion=verify_window(tracked,rect)
    except ValueError as exc:
        raise VisualQualityError('标题前动态窗口核验不可用：'+str(exc)) from exc
    proof={**motion,'stage':'prepared_window_before_copy',
           'source_sha256':_file_sha256(tracked),'final_checks_required':True}
    Path(proof_path).write_text(json.dumps(proof,ensure_ascii=False,indent=2))
    if not motion['passed']:
        error=VisualQualityError('标题前动态窗口缺少持续局部动作：疑似照片/背景板，不消耗标题与字幕生成预算')
        error.motion_objection=proof
        raise error
    return proof


def _portrait_motion_retry(tracked,tracking,region,prior,work,suffix):
    """One layout retry for a continuously matched, moving single guest.

    The original motion check samples a legacy 632 x 470 patch. Measure
    the actual caption-free window used by both render and stock inspection.
    Face movement alone may nominate a refit but never certifies a plate.
    """
    from presentation import PORTRAIT_LARGE_LIVE_REGION,portrait_review_layout
    from live_motion import window_for_meta,verify_window
    from story_motion import recheck
    from guest_panel import clear_caption_band
    from batch_delivery import write_json
    frames=tracking.get('frames')
    if (region!=PORTRAIT_LARGE_LIVE_REGION or tracking.get('passed') is not True
            or type(frames) is not int or frames<=0
            or not all(tracking.get(k)==frames for k in ('decoded_frames','encoded_frames','matched_frames'))
            or tracking.get('other_face_frames') or tracking.get('mode')
            or (tracking.get('framing') or {}).get('caption_fit')
            or prior.get('passed') is not False or prior.get('source_sha256')!=_file_sha256(tracked)):
        return None
    layout=portrait_review_layout(os.environ.get('LIVE_CARD_THEME','contrast'),region)
    rect=dict(window_for_meta(dict(layout_proof=layout)),x=0,y=0)
    actual=verify_window(tracked,rect)
    if actual['passed']:
        # Authoritative crop with no changing glyphs, same temporal threshold.
        write_json(work/f'tracked-motion-visible{suffix}.json',dict(actual,
            source_sha256=prior['source_sha256'],final_checks_required=True))
        return tracked
    movement=recheck(tracked,rect,native_landscape_detector(),actual)
    write_json(work/f'tracked-motion-face{suffix}.json',dict(movement,
        source_sha256=prior['source_sha256'],final_checks_required=True))
    if not movement['passed']:
        return None
    adjusted=tracked.with_name(tracked.stem+'-motion-fit.mp4')
    clear_caption_band(tracked,adjusted,tracking,region,layout['subtitle_region']['y'])
    verify_live_region_after_render(adjusted,live_region=dict(region,x=0,y=0))
    verify_prepared_live_motion(adjusted,work/f'tracked-motion-fit{suffix}.json',visible_rect=rect)
    write_json(adjusted.with_suffix('.json'),tracking)
    print('[原片动作复核] 同一真人画面避让字幕，实际可视区通过动作复检，仍需复验成片',flush=True)
    return adjusted


def _independent_transcript(cues,sel,speaker,api_key,work,suffix,source_report):
    from transcript_audit import review as audit_transcript
    def audit_call(prompt,schema):
        return llm([{'role':'user','content':prompt}],api_key,temperature=0,
                   max_tokens=1200,budget_sec=text_budget(180),response_schema=schema)
    try:
        from replay_evidence import recognition_notes
        original_text=''.join(cues[i]['text'] for i in sel)
        notes=recognition_notes((source_report or {}).get('source_sha256'),
            cues[sel[0]]['start'],cues[sel[-1]]['end'],original_text)
        timed=[r for r in (source_report or {}).get('timed_readbacks',[])
               if cues[sel[0]]['start']<=r['cue_start']<cues[sel[-1]]['end']]
        if timed:
            notes=[r for r in notes if not any(t['quote']==r['quote'] for t in timed)]+timed
        audit=audit_transcript(original_text,speaker,LOCAL_LLM_MODEL,
                               audit_call,work/f'transcript_audit{suffix}.json',
                               **({'model_digest':LOCAL_LLM_DIGEST} if LOCAL_LLM_DIGEST else {}),
                               **({'observations':notes} if notes else {}))
    except (ValueError,TypeError) as exc:
        raise EditorialReviewUnavailable('独立文字识别疑点审核不可用：'+str(exc)) from exc
    if not audit['passed']:
        from transcript_impact import assess
        try:
            impact=assess(original_text,audit,audit_call)
            if impact.get('minor_issues'):
                (work/f'transcript_impact{suffix}.json').write_text(json.dumps(impact,ensure_ascii=False,indent=2))
                print('[原声语义] 保留原话，记录轻微疑点',len(impact['minor_issues']),flush=True)
                audit=impact
        except (ValueError,TypeError,KeyError,RuntimeError,OSError) as exc:
            print('[原声语义] 未形成有效判断，保留原审核',type(exc).__name__,flush=True)
    return audit


def _resolve_audio(src, cues, picks, speaker, api_key, work, suffix, source_report, failure, audit):
    """Reconcile the two real verdicts against this source, never by voting."""
    from source_readback import observe, corroborated, repairs, confirmed_restarts
    proof=getattr(failure,'audio_objection',None)
    issues=list(proof['audio_issues']) if proof else []
    issues.extend(audit.get('issues') or [])
    failure.story_asr_issues=issues
    rows=cues[picks[0]['start']:picks[0]['end']+1]
    text=''.join(c['text'] for c in rows)
    digest=editorial.text_digest(text)
    sha=source_report.get('source_sha256')
    if (not issues or source_report.get('passed') is not True or len(picks)!=1
            or audit.get('transcript_sha256')!=digest
            or (proof and proof.get('transcript_sha256')!=digest)):
        raise failure
    path=work/f'asr_recheck{suffix}.json'
    record=dict(first=proof,independent=audit,issues=issues,source_sha256=sha,
                transcript_sha256=digest,decision='unresolved')
    # A missing literal is never a word-level objection. Listen on the
    # original sentence clock only, outside of all correction candidates.
    context=[dict(sentence_id=x['sentence_id'],quote=x['quote'],reason='核听原句，摘词未定位')
             for x in audit.get('invalid_issue_evidence') or []
             if isinstance(x,dict) and x.get('quote_binding')=='sentence_context_only']
    if context:
        record['readback_context']=context
    def save():
        path.write_text(json.dumps(record,ensure_ascii=False,indent=2))
        failure.story_readback_record=record
    try:
        evidence=observe(src,rows,issues+context,work,sha,release_local_text_weights_for_asr)
        if evidence['sha']!=sha or evidence['transcript_sha256']!=digest:
            raise ValueError('Readback does not match selection')
        record['observations']=evidence
        if context:
            save()
            print('[原声复核] 已保留有效疑点及摘词失配的原句窗口，禁止据此改字或放行',flush=True)
            raise failure
        revised,changes=repairs(rows,issues,evidence['obs'])
        if changes:
            record.update(decision='propose_correction',changes=changes)
            save()
            failure.revised_subtitles=(revised,changes)
            print('[原声复核] 两套识别器、两种窗口均一致，提议逐字纠错后重新审核',len(changes),flush=True)
            raise failure
        eligible=(proof and all(proof.get(k) is True for k in (
                      'standalone_opening','complete_argument','reasoning_present','natural_ending'))
                  and audit['passed'] is True and audit.get('issues')==[])
        restarts=confirmed_restarts(rows,proof,audit,evidence['obs']) if eligible else []
        impact=None
        if eligible and not restarts:
            from spoken_impact import assess as assess_spoken
            def meaning_call(prompt,schema):
                raw=llm([dict(role='user',content=prompt)],api_key,temperature=0,
                        max_tokens=1050,budget_sec=text_budget(180),response_schema=schema)
                verdicts=json.loads(raw)
                if isinstance(verdicts,dict):
                    record['spoken_assessment']=verdicts
                return raw
            conversational=os.environ.get('LINYUAN_SPOKEN_VERIFIED')=='1'
            supplemental=[]
            if conversational:
                from spoken_recovery import joint_windows
                try:
                    supplemental=joint_windows(src,rows,issues,work,sha,release_local_text_weights_for_asr,evidence)
                    if supplemental:
                        record['impact_sentence_observations']=supplemental
                except (ValueError,TypeError,KeyError,IndexError,ImportError,RuntimeError,OSError,subprocess.SubprocessError) as problem:
                    record['impact_sentence_error']=type(problem).__name__
            try:
                impact=assess_spoken(rows,proof,audit,evidence['obs']+supplemental,meaning_call,
                    conversational=conversational)
            except (ValueError,RuntimeError,TypeError,IndexError,KeyError,OSError) as problem:
                # A failed optional check cannot override either original route.
                record['impact_error']=type(problem).__name__
        disputed=any(isinstance(v,dict) and v.get('impact') in ('material','uncertain')
                     for v in record.get('spoken_assessment',{}).values())
        eligible=eligible and not disputed and (restarts or impact or corroborated(rows,issues,evidence['obs']))
        save()
    except VisualQualityError:
        raise
    except (OSError,ImportError,ValueError,KeyError,IndexError,TypeError,AttributeError,
            RuntimeError,subprocess.SubprocessError) as exc:
        record.update(readback_error=type(exc).__name__)
        save()
        print('[原声复核] 无法取得对应的原声证据，保留原判',type(exc).__name__,flush=True)
        raise failure from exc
    if not eligible:
        if (proof and evidence.get('obs') and not evidence.get('unresolved_issue_indices')
                and not audit.get('invalid_issue_evidence')):
            failure.disputed_tail_checked=True
        print('[原声复核] 存在未消除的实质疑点，保留原判',flush=True)
        raise failure
    if impact:
        new=dict(proof,requires_audio_review=False,audio_issues=[],issues=[],issue_details=[],
                 minor_spoken_issues=impact)
    elif restarts:
        # Reconcile the wrapper with two explicit clear verdicts only after
        # the exact reported speech is heard four times. Keep the raw record.
        new=dict(proof,requires_audio_review=False,audio_issues=[],issues=[],issue_details=[],
                 confirmed_speech_restarts=restarts)
    else:
        context=[dict(quote=x['quote'],reason=x['reason']) for x in issues]
        try:
            new=review_complete_argument(cues,picks,speaker,api_key,work,suffix+'_recheck',
                                         readback_context=context)
        except EditorialReviewUnavailable:
            raise
        except VisualQualityError as exc:
            new_issues=getattr(exc,'audio_objection',{}).get('audio_issues',[])
            exc.story_asr_issues=issues+new_issues
            raise
    if new.get('issues') or new.get('transcript_sha256')!=digest or editorial.review_error(new):
        raise failure
    record.update(decision='minor_spoken_unchanged' if impact else
                  'confirmed_restart' if restarts else 'reassessed_unchanged',final=new)
    save()
    print('[原声复核] 原话保留，两道审核均已通过',flush=True)
    return dict(new,transcript_audit=audit,source_readback=dict(
        source_sha256=sha,source_pcm_sha256=evidence['pcm'],transcript_sha256=digest,
        issues=issues,decision=record['decision'],evidence_sha256=_file_sha256(path)))


def _argument_with_readback(src,cues,picks,speaker,api_key,work,suffix,source_report,sel):
    try:
        return argument_record_for_render(cues,picks,speaker,api_key,work,suffix)
    except VisualQualityError as exc:
        if not getattr(exc,'audio_objection',None) or not automatic_only() or len(picks)!=1:
            raise
        print('[原声复核] 定位到原话疑句，继续独立核验字幕',flush=True)
        audit=_independent_transcript(cues,sel,speaker,api_key,work,suffix,source_report)
        return _resolve_audio(src,cues,picks,speaker,api_key,work,suffix,source_report or {},exc,audit)



def argument_record_for_render(cues,picks,speaker,api_key,work,suffix):
    """Record the user's disabled model review; retain source integrity gates."""
    if automatic_only():
        return review_complete_argument(cues,picks,speaker,api_key,work,suffix)
    # Omitting words within an argument still needs its existing meaning check.
    # The ordinary production path is one continuous source range.
    if len(picks)!=1:
        return review_complete_argument(cues,picks,speaker,api_key,work,suffix)
    editorial.range_seconds(cues,picks[0])
    text=''.join(c['text'] for c in cues[picks[0]['start']:picks[0]['end']+1])
    error=editorial.transcript_integrity_error(text)
    if error:
        raise VisualQualityError(error)
    proof=dict(version=editorial.VERSION,status='skipped',
        review_protocol='model-review-disabled-v1',
        model_review_policy_version=editorial.MODEL_REVIEW_POLICY_VERSION,
        reason='user_disabled_model_completeness_review',
        transcript_sha256=editorial.text_digest(text))
    (work/f'editorial_review{suffix}.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
    print('[完整观点] 按用户设置跳过模型审核；保留连续源区间、时长及字幕完整性检查')
    return proof


def _concat_parts(parts, target):
    playlist = parts[0].parent / (target.stem + '-concat.txt')
    playlist.write_text("".join(f"file '{part.name}'\n" for part in parts), encoding='utf-8')
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'concat',
                    '-safe', '0', '-i', str(playlist), '-c', 'copy', str(target)],
                   check=True, timeout=120)


def render_live_card_segment(cmd, region, ass, fade, segment, audio_and_timeline, timeout,
                             caption_free_plate=None):
    # The same source track that will be visible in the final supplies the
    # caption-free OCR plate. No blur, mask, or source-text exclusion is added.
    overlay = ('[2:v]setpts=PTS-STARTPTS[live];'
               f'[0:v][live]overlay={region["x"]}:{region["y"]}')
    video_encoding = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20']
    if caption_free_plate is not None:
        # Normalize the frame rate before ASS so the plate and the final share
        # the encoded frame grid. Apply the opening/ending fade after ASS.
        subprocess.run([*cmd, '-filter_complex', overlay+',fps=30[outv]',
                        '-map', '[outv]', '-map', '1:a:0', *audio_and_timeline,
                        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '0', '-pix_fmt', 'yuv420p',
                        str(caption_free_plate)], check=True, timeout=timeout)
        burn_review_captions(caption_free_plate, ass, segment, timeout, fade=fade)
        return
    subprocess.run([*cmd, '-filter_complex', overlay+f'[card];[card]ass={ass},{fade}[outv]',
                    '-map', '[outv]', '-map', '1:a:0', *audio_and_timeline, *video_encoding, str(segment)],
                   check=True, timeout=timeout)


def burn_review_captions(plate, ass, target, timeout, *, fade='null'):
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', str(plate),
                    '-vf', f'ass={ass},{fade}', '-map', '0:v:0', '-map', '0:a:0',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
                    '-pix_fmt', 'yuv420p', '-c:a', 'copy', '-movflags', '+faststart', str(target)],
                   check=True, timeout=timeout)


def _story_dialogue(cues, pick, ass, out, speaker, source_report, require_live_video):
    """Decorate only the final, already selected automatic story. Never alter its range."""
    if (os.environ.get('LINYUAN_FIELD_DIALOGUE') != '1' or not require_live_video
            or speaker != '林园' or not automatic_only() or os.environ.get('REPAIR_BVID')
            or os.environ.get('LINYUAN_LAYOUT_REVIEW') == '1'
            or Path(out).name.startswith(('preview-', 'ly-recut-'))
            or (source_report or {}).get('passed') is not True):
        return None
    from field_dialogue import accent_story
    return accent_story(cues, pick, ass, source_report.get('source_sha256'))


def _produce_one(src, work, out, cues, speaker, occasion, api_key,
                 existing_subtitles, W, H, suffix, pick_cache_suffix="", target_sec=None,
                 allow_empty=False, visual_report=None, source_report=None,
                 prefer_live_video=False, existing_titles=None,
                 preselected_picks=None, require_live_video=False,
                 _portrait_attempt=False, _picture_phase=None, _native_cleanup_retry=False,
                 verified_stock_ranges=(), _wide_retry=False, _camera_plan=None):
    """出一段视频。suffix='' 或 '_2' 等。target_sec 控制时长（短金句 180 / 中视频 420）。
    返回 meta dict；allow_empty=True 且本段没有够格金句时返回 None（不出片）。"""
    prefer_live_video = prefer_live_video or require_live_video
    layout_review = os.environ.get('LINYUAN_LAYOUT_REVIEW') == '1'
    picks = (preselected_picks if preselected_picks is not None else
             pick_highlights(cues, speaker, api_key, work, pick_cache_suffix,
                             target_sec, allow_empty=allow_empty))
    if not picks:
        print(f"[段{suffix or '1'}] 无够格金句，跳过不出片")
        return None
    from publishing_experiment import profile, TREATMENT
    story_treatment=(profile()==TREATMENT and len(picks)==1 and bool(picks[0].get('story_selection')))
    if story_treatment:
        from publishing_experiment import company_subject_error
        story_issue=company_subject_error(picks[0]['story_selection'])
        if story_issue:
            # Cache/manual-selection entrypoints must not spend title/picture
            # budget forcing a greeting or a sector into a named-company story.
            # Fresh automatic choices are already checked by the same validator.
            raise VisualQualityError('故事选题证据无效：'+story_issue)
    cover_intervals=[(cues[pick['start']]['start'],cues[pick['end']]['end']) for pick in picks]
    if not story_treatment and editorial.verified_stock_duplicate(cover_intervals,verified_stock_ranges):
        raise VisualQualityError('与其他已验收库存的原片指纹及选段重复，跳过重复出片')
    portrait_story=bool(_portrait_attempt and story_treatment and W>H
                        and os.environ.get('OUTPUT_LAYOUT','auto')=='portrait')
    if _portrait_attempt and not portrait_story:
        raise ValueError('竖版试取景仅适用于明确要求竖版的完整实验选段')
    if portrait_story:
        prefer_live_video=require_live_video=True
        # Preserve rejected portrait tracking/geometry alongside the untouched
        # native route. Neither diagnostics nor failed windows enter delivery.
        suffix=f'{suffix}_portrait'
    # Scene covers contain no generated copy. Validate the exact cover first,
    # before argument/audit/title/caption inference and full-body encoding.
    # Its native scene is independent of the preferred body layout; a cover
    # failure must not trigger a second native-body attempt.
    archive_context=None
    if (automatic_only() and require_live_video and speaker=='林园' and not layout_review
            and os.environ.get('COVER_STYLE','auto')=='auto' and not os.environ.get('REPAIR_BVID')
            and (source_report or {}).get('passed') is True and not out.name.startswith('preview-')):
        archive_context=(source_report.get('source_sha256'),
                         ''.join(cues[j]['text'] for p in picks for j in range(p['start'],p['end']+1)))
    prepared_scene_cover=None
    prepared_scene_cover_sha=None
    if story_treatment:
        if _picture_phase is not None:_picture_phase['cover_started']=True
        prepared_scene_cover=out/(f'cover{suffix}.jpg' if suffix else 'cover_16x9.jpg')
        p0=picks[0]
        cover_filter=''
        if _native_cleanup_retry:
            measured=reviewed_native_cleanup(source_report or {},W,H,cues[p0['start']]['start'],
                cues[p0['end']]['end'],automatic_proposal=True)
            if measured:
                cw_,ch_,cx_,cy_=measured
                cover_filter=f'crop={cw_}:{ch_}:{cx_}:{cy_}'
        try:
            make_new_video_cover(src,None,cover_intervals,'',speaker,prepared_scene_cover,
                clean_filter=cover_filter,
                preferred_time=(visual_report or {}).get('best_cover_time'),
                reference_path=_download_speaker_reference(speaker,work),
                style='scene',allow_editorial_fallback=False,retained_only=True,
                archive_context=archive_context,story_cues=cues[p0['start']:p0['end']+1],
                source_url=os.environ.get('SOURCE_ORIGIN_URL'),
                source_duration=(source_report or {}).get('duration_sec'))
        except Exception as exc:
            if _picture_phase is not None:_picture_phase['cover_failed']=True
            raise VisualQualityError(f'封面生成/人物/角标复检失败：{exc}') from exc
        prepared_scene_cover_sha=_file_sha256(prepared_scene_cover)
        print('[现场封面预检] 已通过原像素、身份、来源文字及信息流裁切检查；成片门禁仍须通过',flush=True)
    sel = sorted({i for p in picks for i in range(p["start"], p["end"] + 1)})
    argument_review = _argument_with_readback(src,cues,picks,speaker,api_key,work,suffix,source_report,sel)
    total_sel = sum(cues[i]["end"] - cues[i]["start"] for i in sel)
    print(f"[段{suffix or '1'}] 选 {len(sel)} 条字幕,约 {int(total_sel)//60}:{int(total_sel)%60:02d}")

    # Reject unusable source pictures before spending the CPU title budget.
    # Failed 805/818/p9 sources previously generated copy before their crop,
    # face or source-overlay checks could reject them.
    cw = None
    def get_copy():
        nonlocal cw, argument_review
        if cw is None:
            if _picture_phase is not None:_picture_phase['copy_started']=True
            # Bad geometry must not spend the independent ASR-review budget.
            # Every rendering route calls this after its picture preflight;
            # the same source-bound audit still blocks copy AND composition.
            if automatic_only():
                audit=argument_review.get('transcript_audit') if argument_review.get('source_readback') else None
                if audit is None:
                    audit=_independent_transcript(cues,sel,speaker,api_key,work,suffix,source_report)
                if not audit['passed']:
                    failure=VisualQualityError('原始ASR存在影响理解的疑点，禁止猜改后发布：'
                                             +json.dumps(audit['issues'],ensure_ascii=False))
                    failure.story_asr_issues=audit['issues']
                    if len(picks)==1:
                        _resolve_audio(src,cues,picks,speaker,api_key,work,suffix,source_report or {},failure,audit)
                    raise failure
                argument_review={**argument_review,'transcript_audit':audit}
            cw = copywrite_for_render(
                cues, sel, speaker, occasion, api_key, work, pick_cache_suffix,
                existing_titles=existing_titles,
                require_quote=(pick_cache_suffix != "_full"),
                reviewed_title=picks[0].get('editorial_title'),
                reviewed_cover=picks[0].get('editorial_cover'),
                prefer_reviewed_quote=picks[0].get('editorial_prefer_exact_quote',False),
                story_evidence=picks[0].get('story_selection') if len(picks)==1 else None,
                source_sha256=(source_report or {}).get('source_sha256'))
        return cw

    if _picture_phase is not None:_picture_phase['picture_started']=True
    if layout_review:
        for i, pick in enumerate(picks,1):
            verify_review_tiled_source_marks(src, cues[pick['start']]['start'], cues[pick['end']]['end'],
                                             work/f'layout-tiled-source{suffix}-{i}.json')
    # A static screen portrait may match identity better than the tiny live
    # presenter. Preserve the real stage instead of forcing a close-up.
    # The legacy stage renderer supplies a static-portrait cover. A requested
    # story must follow the scene-cover path, not silently enter the controls
    # with experimental copy and an unqualified old cover.
    if prefer_live_video and len(picks)==1 and W>H and not story_treatment:
        import stage_context
        a=cues[picks[0]['start']]['start'];b=cues[picks[0]['end']]['end']
        stage=stage_context.plan(src,a,b-a,_download_speaker_reference(speaker,work),_local_face_models(),speaker,
            exclusions=(source_report or {}).get('detected_corner_logos') or ())
        if stage:
            cw = get_copy()
            rows=[cue_caption_entry(cues[i],a) for i in sel]
            result=stage_context.render(src,a,b-a,out,work,rows,cw,source_report or {'source_sha256':_sha256_file(src)},stage,suffix,producer=sys.modules[__name__])
            result.update(editorial_review=argument_review,editorial_policy_version=editorial.VERSION,
                          **editorial.duration_metadata(result['duration_sec']))
            if layout_review:
                result['layout_review_only'] = True
            print('[舞台适配] 保留真人、讲台和原始舞台；人物动作与屏幕照片分别核验',flush=True)
            return result

    # 质检与成片严格复用同一份清理计划，避免门禁验证 A、实际编码却执行 B。
    source_report = source_report or {}
    strategy = source_report.get("clean_strategy", "direct")
    from field_framing import eligible as dialogue_eligible
    independent_dialogue=dialogue_eligible(source_report,picks,story=story_treatment,
        speaker=speaker,width=W,height=H,live=require_live_video,review=layout_review,
        portrait=portrait_story,repair=os.environ.get('REPAIR_BVID'),
        duration=cover_intervals[0][1]-cover_intervals[0][0])
    dialogue_crop=None
    native_plan=None;interview_plan=None;participant_reference=None
    proposed_native=(reviewed_native_cleanup(source_report,W,H,
        cues[picks[0]['start']]['start'],cues[picks[0]['end']]['end'],
        automatic_proposal=_native_cleanup_retry) if len(picks)==1 and not portrait_story else None)
    camera_source=source_report
    if (not _camera_plan and story_treatment and not layout_review and require_live_video
            and H>W and automatic_only() and not proposed_native and not os.environ.get('REPAIR_BVID')
            and picks[0].get('selection_method')=='story_camera_turn_v1'
            and os.environ.get('OUTPUT_LAYOUT','auto')!='portrait'):
        from camera_recovery import embedded
        _camera_plan=embedded(src,work/f'camera{suffix}',source_report,W,H,*cover_intervals[0],
                              ocr_row_coverage,has_existing_subtitles,detect_corner_logos,
                              check_native_headroom,VisualQualityError)
    if _camera_plan:
        native_plan=_camera_plan
        source_report={**camera_source,**native_plan}
        source_report.pop('geometry_source',None)
        strategy=native_plan['clean_strategy']
    elif _wide_retry:
        from story_window import fresh_interval
        try:
            native_plan=fresh_interval(src,work/f'wide-retry{suffix}',source_report,W,H,
                *cover_intervals[0],native_landscape_detector,has_existing_subtitles,detect_corner_logos)
        except (VisualQualityError,ValueError,OSError,subprocess.SubprocessError) as exc:
            print('[宽屏复核] 原片复测未通过',str(exc)[:100],flush=True)
        if native_plan:
            source_report={**source_report,**native_plan}
            strategy=native_plan['clean_strategy']
            print('[宽屏复核] 选段独立取景通过，复查实拍与字幕区',flush=True)
        else:
            strategy='audio_card'
    elif not portrait_story and (proposed_native or strategy=='audio_card' and prefer_live_video and len(picks)==1):
        native_plan=selected_native_clean_plan(src,work/f'native{suffix}',W,H,
            cues[picks[0]['start']]['start'],cues[picks[0]['end']]['end'],
            **({'proposed_crop':proposed_native,
                # Measured non-text station emblem, missed by text OCR.
                'proposed_logos':[(1728/W,52/H,1824/W,148/H)],
                'caption_footer':_native_cleanup_retry}
               if proposed_native else {}))
        if not native_plan and not proposed_native and story_treatment:
            from story_window import propose as reframe
            try:
                native_plan=reframe(work/f'native{suffix}',source_report,W,H,
                    cues[picks[0]['start']]['start'],cues[picks[0]['end']]['end'],
                    native_landscape_detector,has_existing_subtitles,detect_corner_logos)
            except (VisualQualityError,ValueError,OSError,subprocess.SubprocessError) as exc:
                print('[原片复核] 固定机位未通过，继续检查动态取景',str(exc)[:100],flush=True)
        if independent_dialogue and not native_plan and not proposed_native:
            from field_framing import lower_band_crop
            dialogue_crop=lower_band_crop(work/f'native{suffix}'/'native-plan.json',W,H,*cover_intervals[0])
            if dialogue_crop:
                native_plan=selected_native_clean_plan(src,work/f'native-dialogue{suffix}',W,H,
                    *cover_intervals[0],proposed_crop=dialogue_crop,caption_footer=True)
        if proposed_native and not native_plan:
            raise VisualQualityError('已确认原新闻字幕条残留；重新取景未通过，禁止复用旧原画方案')
        if native_plan:
            # A host's opening question is not a reason to discard an already
            # verified native crop. Preserve both participants and the original
            # cuts instead of enlarging a distant face beyond the 2x limit.
            source_report={**source_report,**native_plan}
            strategy=source_report['clean_strategy']
            print('[访谈适配] 原画清理通过，保留横屏人物、切镜与插图，不强制放大单人窗口',flush=True)
    clean_vf = source_report.get("clean_video_filter") or f"crop={W//2*2}:{H//2*2}:0:0"
    clean_resolution = source_report.get("clean_output_resolution") or {}
    crop_w = int(clean_resolution.get("width") or (W // 2 * 2))
    crop_h = int(clean_resolution.get("height") or (H // 2 * 2))
    dual_crop=None
    if (H>W and strategy!='audio_card' and not layout_review and not story_treatment
            and speaker=='林园' and prefer_live_video and require_live_video and automatic_only()
            and len(picks)==1 and os.environ.get('LINYUAN_LAYOUT_RELEASE')=='1'
            and not os.environ.get('REPAIR_BVID') and os.environ.get('OUTPUT_LAYOUT','auto')!='landscape'):
        from guest_panel import portrait_preview
        start=cues[picks[0]['start']]['start']
        dual_crop=portrait_preview(src,start,cues[picks[0]['end']]['end']-start,
                                  _download_speaker_reference(speaker,work),_local_face_models(),
                                  LOCAL_FACE_COSINE_THRESHOLD)
    if portrait_story or dual_crop or (_wide_retry and strategy=='audio_card'):
        strategy='audio_card'
        crop_w,crop_h=AUDIO_CARD_WIDTH,AUDIO_CARD_HEIGHT
    border_proof = None
    landscape_proof = None
    deferred_wide=None
    dialogue_footer=False
    if strategy != 'audio_card':
        # OCR cleaning does not detect encoded black bars (#682). Measure the
        # actual cleaned source before deciding caption and watermark geometry.
        from source_geometry import refine_native_crop
        geometry_source=source_report.get('geometry_source') or src
        geometry_start=0 if source_report.get('geometry_source') else cues[picks[0]['start']]['start']
        geometry_duration=cues[picks[-1]['end']]['end']-cues[picks[0]['start']]['start']
        try:
            clean_vf, crop_w, crop_h, border_proof = refine_native_crop(
                geometry_source, clean_vf, crop_w, crop_h, work, minimum=MIN_SHORT_EDGE,
                start=geometry_start,duration=None if source_report.get('geometry_source') else geometry_duration)
            (work / f'border_geometry{suffix}.json').write_text(
                json.dumps(border_proof, ensure_ascii=False, indent=2))
            # Inspect the whole selected interval with the final predicates.
            # A 24-second mother preview cannot approve other camera shots.
            native_preview=work/f'native-preflight{suffix}.mp4'
            subprocess.run(['ffmpeg','-y','-loglevel','error','-ss',str(geometry_start),
                '-i',str(geometry_source),'-t',str(geometry_duration),
                '-vf',clean_vf+',fps=1','-an','-c:v','libx264','-preset','ultrafast',
                '-crf','18','-threads','2',str(native_preview)],check=True,timeout=180)
            from source_geometry import landscape_crop_plan
            crop, landscape_proof = landscape_crop_plan(
                native_preview, crop_w, crop_h, native_landscape_detector,
                minimum=MIN_SHORT_EDGE)
            if crop:
                crop_w, crop_h, cx, cy = crop
                clean_vf += f',crop={crop_w}:{crop_h}:{cx}:{cy}'
                # Re-render from the source, not the compressed preflight.
                # Subtitles, cover and logo will use these final dimensions.
                subprocess.run(['ffmpeg','-y','-loglevel','error','-ss',str(geometry_start),
                    '-i',str(geometry_source),'-t',str(geometry_duration),
                    '-vf',clean_vf+',fps=1','-an','-c:v','libx264','-preset','ultrafast',
                    '-crf','18','-threads','2',str(native_preview)],check=True,timeout=180)
            (work / f'landscape_geometry{suffix}.json').write_text(
                json.dumps(landscape_proof, ensure_ascii=False, indent=2))
            from presentation import verify_render,layout_for
            verify_render(native_preview,layout_for(crop_w,crop_h,False))
            flag_review=(native_plan or {}).get('native_context_proof',{}).get('stage_prop')
            extra={'mic':{}} if flag_review else {}
            if has_existing_subtitles(native_preview,strict=True,frames=12,**extra):
                raise VisualQualityError('选段原画仍有原字幕或免责声明')
            if flag_review:
                if not extra['mic'].get('moving_flag'):raise VisualQualityError('话筒铭牌复检证据不足')
                flag_review['second_pass']=extra['mic']
            if detect_corner_logos(native_preview,strict=True,frames=12):
                raise VisualQualityError('选段原画仍有来源角标')
            # A clean full-width conversation can be too wide for in-picture
            # captions. Test the original composition before asking a single
            # guest tracker to find a portrait window on a host cut.
            if independent_dialogue and crop_w>2.1*crop_h and not proposed_native:
                from field_framing import propose
                from dialogue_roles import audit
                def field_roles():
                    return audit(native_preview,dict(width=crop_w,height=crop_h),
                        _download_speaker_reference(speaker,work),_local_face_models(),
                        max(.45,LOCAL_FACE_COSINE_THRESHOLD),preview=True,allow_no_insert=True)
                proposal=propose(native_preview,crop_w,crop_h,native_landscape_detector,
                    field_roles,lambda:verify_review_tiled_source_marks(native_preview,0,
                        geometry_duration,work/f'dialogue-marks{suffix}.json'),
                    work/f'dialogue-route{suffix}.json',source_sha256=source_report['source_sha256'],
                    start=cover_intervals[0][0],duration=geometry_duration,
                    geometry_reason=landscape_proof.get('reason'))
                if proposal:
                    landscape_proof={**landscape_proof,'dialogue_footer':proposal}
                    (work / f'landscape_geometry{suffix}.json').write_text(
                        json.dumps(landscape_proof,ensure_ascii=False,indent=2))
                    source_report={**source_report,'use_caption_footer':True}
                    dialogue_footer=True
                    print('[横屏对谈] 原画双人、角色和来源标识预检通过，成片仍须逐帧复核',flush=True)
            if dialogue_crop and not dialogue_footer:
                raise VisualQualityError('现场对谈原画未通过双人核验，重新取景')
            if not dialogue_footer:
                close_up=(_camera_plan or {}).get('native_context_proof',{}).get('fixed_camera_check',{}).get('close_up')
                check_native_headroom(native_preview,crop_w,crop_h,**({'close_up':True} if close_up else {}))
        except (ValueError,VisualQualityError) as exc:
            # Only a deterministic picture rejection selects another framing.
            # Runtime/OCR outages remain recoverable errors, never approval.
            if not (isinstance(exc,VisualQualityError) or '黑' in str(exc)):
                raise
            if not prefer_live_video:raise
            if (not _native_cleanup_retry and len(picks)==1
                    and str(exc)=='选段原画仍有原字幕或免责声明'
                    and reviewed_native_cleanup(source_report,W,H,
                        cues[picks[0]['start']]['start'],cues[picks[0]['end']]['end'],
                        automatic_proposal=True)):
                (work/f'native-cleanup-retry{suffix}.json').write_text(json.dumps(dict(
                    reason=str(exc),source_sha256=source_report.get('source_sha256'),
                    source_start=geometry_start,duration=geometry_duration,
                    proposal_only=True,final_quality_approved=False),ensure_ascii=False,indent=2))
                print('[选段原画复核] 当前字幕条未清净，重新实测既有原生清理方案；不批准画面、不改选段',flush=True)
                return _produce_one(src,work,out,cues,speaker,occasion,api_key,
                    existing_subtitles,W,H,suffix,pick_cache_suffix=pick_cache_suffix,
                    target_sec=target_sec,allow_empty=allow_empty,visual_report=visual_report,
                    source_report=source_report,prefer_live_video=prefer_live_video,
                    existing_titles=existing_titles,preselected_picks=picks,require_live_video=require_live_video,
                    _portrait_attempt=_portrait_attempt,_picture_phase=_picture_phase,_native_cleanup_retry=True)
            if (not _wide_retry and not _camera_plan and story_treatment and not portrait_story and not layout_review
                    and not native_plan and not proposed_native and not _native_cleanup_retry
                    and len(picks)==1 and str(exc)=='选段横屏过宽，重新取景'):
                # A cached mother crop can enter here without ever visiting
                # selected_native_clean_plan. Retry once from original pixels.
                return _produce_one(src,work,out,cues,speaker,occasion,api_key,
                    existing_subtitles,W,H,suffix,pick_cache_suffix=pick_cache_suffix,
                    target_sec=target_sec,allow_empty=allow_empty,visual_report=visual_report,
                    source_report=source_report,prefer_live_video=prefer_live_video,
                    existing_titles=existing_titles,preselected_picks=picks,require_live_video=require_live_video,
                    _picture_phase=_picture_phase,verified_stock_ranges=verified_stock_ranges,_wide_retry=True)
            print(f'[选段画面预检] 原画未通过，自动尝试动态取景：{exc}',flush=True)
            (work/f'native-rejection{suffix}.json').write_text(json.dumps(
                dict(reason=str(exc),source_start=geometry_start,duration=geometry_duration),ensure_ascii=False))
            # A measured, text-free native interval can be too wide for
            # in-picture captions. Keep it only as a last resort after the
            # established portrait tracker actually rejects the host cut.
            if (str(exc)=='选段横屏过宽，重新取景' and native_plan and not proposed_native
                    and not independent_dialogue and not layout_review and len(picks)==1 and speaker=='林园'
                    and (landscape_proof or {}).get('reason')=='missing_or_multiple_faces'):
                deferred_wide=(strategy, crop_w, crop_h, border_proof, native_plan, landscape_proof)
            strategy='audio_card';border_proof=None
            landscape_proof=None
            native_plan=None;proposed_native=None
            crop_w,crop_h=AUDIO_CARD_WIDTH,AUDIO_CARD_HEIGHT
    _logos = source_report.get("detected_corner_logos") or []
    print(f"[干净画面] strategy={strategy} output={crop_w}x{crop_h}")
    # A failed source-cleaning gate must never be bypassed by putting the same
    # dirty source into a guessed fixed crop. Native crops retain pixel geometry;
    # genuinely unusable pictures become an explicitly labelled portrait/audio card.
    live_crop = None
    # 原画因字幕/包装无法作为整屏成片时，优先尝试“真人动态窗口”而不是
    # 直接退化成静态音频卡。候选窗口必须再次实渲染并确认无持续字幕/角标；
    # 最终成片还会继续经过 QR、黑边和角标复检，因此不降低 V11 安全门槛。
    if strategy == "audio_card" and prefer_live_video:
        preview_pick=picks[0]
        preview_start=cues[preview_pick['start']]['start']
        preview_duration=cues[preview_pick['end']]['end']-preview_start
        reviewed_crop=reviewed_source_live_crop(source_report,W,H)
        candidate_crop = (reviewed_crop or dual_crop or
                          audio_card_live_crop(W, H, src, preview_start, _logos,
                              _download_speaker_reference(speaker,work),_local_face_models(),
                              preview_duration))
        if candidate_crop and reviewed_crop:
            # Explicit fixed source profiles retain their original fixed-crop
            # verification. Only automatically proposed moving crops use the
            # per-frame route. Neither path grants a final approval here.
            fixed_preview=_render_clean_preview(src,work,candidate_crop,preview_duration,
                                                source_start=preview_start)
            if detect_corner_logos(fixed_preview,frames=6,strict=True):
                candidate_crop=None
        if candidate_crop:
            # This is only a proposal for the tracker below, not a picture
            # approval. A fixed crop on another camera shot used to veto a
            # moving crop before it ran. The full original interval now goes
            # through per-frame identity/geometry/OCR and final-window gates.
            live_crop=candidate_crop
            print('[动态取景] 找到原始匹配人脸；进入全选段逐帧核验，尚未通过画面门禁',flush=True)
    def retry_camera(problem):
        from camera_recovery import recoverable, propose as plan_camera
        if (_camera_plan or not recoverable(problem) or _native_cleanup_retry or proposed_native
                or portrait_story or layout_review or not require_live_video or not automatic_only()
                or speaker!='林园' or len(picks)!=1 or W<=H or os.environ.get('REPAIR_BVID')
                or os.environ.get('OUTPUT_LAYOUT','auto')=='portrait'):
            raise problem
        try:
            plan=plan_camera(src,work/f'camera{suffix}',camera_source,W,H,*cover_intervals[0],
                             native_landscape_detector,has_existing_subtitles,detect_corner_logos,
                             check_native_headroom,VisualQualityError,
                             rows=ocr_row_coverage if camera_source.get('measure_close_up') else None)
        except (ValueError,VisualQualityError,subprocess.SubprocessError,OSError) as exc:
            print('[镜头复核] 未能核对新画框，保留原判',type(exc).__name__,flush=True)
            raise problem from exc
        if not plan:raise problem
        print('[镜头复核] 保留原片上沿，按选段实测重试横屏和独立字幕区',plan['clean_video_filter'],flush=True)
        return _produce_one(src,work,out,cues,speaker,occasion,api_key,existing_subtitles,W,H,suffix,
            pick_cache_suffix=pick_cache_suffix,target_sec=target_sec,allow_empty=allow_empty,
            visual_report=visual_report,source_report=camera_source,prefer_live_video=prefer_live_video,
            existing_titles=existing_titles,preselected_picks=picks,require_live_video=require_live_video,
            _picture_phase=_picture_phase,verified_stock_ranges=verified_stock_ranges,_camera_plan=plan)

    use_live_video = bool(live_crop)
    if strategy == "audio_card" and not use_live_video and require_live_video:
        return retry_camera(VisualQualityError('原画无法通过真人画面清理门禁；当前自动发布禁用音频卡，不生成静态回退成片'))
    if strategy == "audio_card" and prefer_live_video and not use_live_video:
        print("[自动版式] 原画无法安全清理，使用已核验人物资料卡兜底")

    # Keep the actual verified moving windows. They are reused below, so a
    # successful source is not decoded/tracked twice and a failed one makes
    # no title or semantic-caption model request.
    prepared_live = {}
    portrait_release = (not layout_review and os.environ.get('LINYUAN_LAYOUT_RELEASE') == '1'
                        and not os.environ.get('REPAIR_BVID'))
    # Every live card actually encoded here is portrait, including auto recovery.
    portrait_in_picture = use_live_video and not interview_plan and (
        portrait_release or (layout_review and os.environ.get('OUTPUT_LAYOUT') == 'portrait'))
    live_region = LIVE_REGION

    class CaptionClearanceError(ValueError):
        pass

    def prepare_live_windows(region, marker=''):
        tracked_region = {**region, 'x': 0, 'y': 0}
        windows = {}
        for n, pick in enumerate(picks, 1):
            s0 = cues[pick['start']]['start']
            seg_dur = cues[pick['end']]['end'] - s0
            # Fixed crops become empty when the source switches cameras.
            # Track identity in the selected interval before composing the card.
            from live_tracking import render_tracked,source_reference_samples
            tracked=work/f'tracked{suffix}{marker}{n}.mp4'
            source_text=[]
            source_marks=selected_segment_exclusions(src,s0,seg_dur,
                work/f'source-corners{suffix}{n}',source_report.get('detected_corner_logos') or (),source_text)
            immutable_marks=source_report.get('detected_corner_logos') or ()
            def render_window(path, marks, measurement=None, *, keep_source_edge=False):
                def overlays(frame,index):
                    rects=selected_frame_logos(frame,work/f'source-corners{suffix}{n}',index,shot_local=True)
                    if measurement:
                        from source_caption_reframe import refit
                        local=work/f'source-corners{suffix}{n}'/'corner_ocr.json'
                        rows=json.loads(local.read_text())['evidence']
                        return refit(rects,measurement,immutable_marks,local_rows=rows,height=H)
                    return rects
                return render_tracked(src,s0,seg_dur,path,
                    _download_speaker_reference(speaker,work),_local_face_models(),
                    LOCAL_FACE_COSINE_THRESHOLD,
                    exclusions=marks,
                    overlay_probe=overlays,
                    context_crop=(interview_plan['native_context_proof']['crop_xywh'] if interview_plan else None),
                    participant_reference=participant_reference,
                    reference_samples=source_reference_samples(work,source_report),
                    guest_only=bool(portrait_release and portrait_in_picture),
                    **(dict(caption_measurement=measurement,immutable_marks=immutable_marks) if measurement else {}),
                    **({'keep_source_edge':True} if keep_source_edge else {}),
                    output_size=(region['width'], region['height']))
            from source_caption_reframe import clipped_caption
            try:
                tracking=render_window(tracked,source_marks)
            except ValueError as initial:
                from camera_recovery import recoverable
                if (not recoverable(initial) or not automatic_only() or layout_review or interview_plan
                        or os.environ.get('REPAIR_BVID') or len(picks)!=1 or not require_live_video):
                    raise
                from source_caption_reframe import measured_footer,refit
                measurement=measured_footer(source_text,H)
                if (not measurement and story_treatment and portrait_release and portrait_in_picture and
                        (region['width'],region['height'])==(680,752) and
                        getattr(initial,'frame_obstruction',{}).get('edge_overflow_px',{}).keys()=={'bottom'}):
                    alt=tracked.with_name(tracked.stem+'-source-bottom.mp4')
                    print('[原画底边] 从第一帧保留本人原画底边，逐帧复核短暂低头',flush=True)
                    tracking=render_window(alt,source_marks,keep_source_edge=True)
                    tracked=alt
                else:
                    if not measurement:raise
                    precise=refit(source_marks,measurement,immutable_marks)
                    if precise==list(map(tuple,source_marks)):raise
                    alt=tracked.with_name(tracked.stem+'-caption-edge.mp4')
                    print('[字幕边界] 根据多帧文字轨迹复核下沿，保留整段逐帧质检',flush=True)
                    tracking=render_window(alt,precise,measurement)
                    tracked=alt
                    source_marks=precise
            # The prepared moving window is the exact one composed below.
            # Check its subtitles, logos, QR, borders and face geometry now,
            # before title/caption inference. Final checks still run again.
            try:
                verify_live_region_after_render(tracked,live_region=tracked_region)
                if clipped_caption(source_text,tracking,H):
                    raise VisualQualityError('真人动态区仍有原素材字幕或免责声明条：下边缘截断连续变化的来源字幕')
            except VisualQualityError as exc:
                if (getattr(exc,'partial_corner_only',False) and automatic_only()
                        and portrait_release and len(picks)==1 and not interview_plan):
                    from continuous_rescue import corner_onset
                    try:
                        exc.corner_change=corner_onset(tracked,tracking,partial_qr_finder_score)
                    except (ValueError,TypeError,KeyError,RuntimeError,OSError,ImportError) as problem:
                        print('[角落复核] 无法定位，保留原判',type(problem).__name__,flush=True)
                    raise
                captions=str(exc).startswith(('真人动态区检出跨帧变化的原素材字幕','真人动态区仍有原素材字幕或免责声明条'))
                if getattr(exc,'upper_band',None):
                    from static_corner_repair import source_exclusions
                    # Read only the frames just sampled for this exact window.
                    sampled=exc.band_samples
                    if not all(f.is_file() for f in sampled):raise
                    logos=detect_corner_logos_in_images(sampled,max_area=.04)
                    ocr=dict(coordinates='window',upper_band=exc.upper_band,logos=logos)
                    extra=source_exclusions(tracking,[exc.upper_band,*logos],W,H)
                elif captions:
                    from source_caption_reframe import proposed_bands
                    extra=proposed_bands(source_text)
                    ocr=dict(coordinates='source',evidence=source_text)
                elif (os.environ.get('LINYUAN_STATIC_CORNER_REPAIR', '1') == '1'
                        and str(exc).startswith('真人动态区仍有稳定来源角标：')):
                    from static_corner_repair import source_exclusions
                    ocr_path=tracked.parent/'_tmp'/('live-region-'+tracked.stem)/'corner_ocr.json'
                    ocr=json.loads(ocr_path.read_text())
                    extra=source_exclusions(tracking,ocr.get('logos',[]),W,H)
                    if extra and H>W:
                        from embedded_heading import frequent_boxes
                        headings=frequent_boxes(source_text)
                        if headings:
                            ocr['source_headings']=headings
                            extra=extra+headings
                else:
                    raise
                if not extra:
                    raise
                # Keep every failed render. Never approve from sampled OCR alone.
                repair=tracked.with_name(tracked.stem+('-caption-repair.mp4' if captions else '-corner-repair.mp4'))
                repair_kind='caption' if captions else 'corner'
                (work/f'{repair_kind}-repair{suffix}{n}.json').write_text(json.dumps(dict(
                    source_sha256=source_report.get('source_sha256'),source_start=s0,
                    duration=seg_dur,original=str(tracked),repaired=str(repair),
                    reason=str(exc),source_exclusions=extra,original_tracking=tracking,
                    original_ocr=ocr,final_quality_approved=False),ensure_ascii=False,indent=2))
                tracking=render_window(repair,list(source_marks)+extra)
                try:
                    verify_live_region_after_render(repair,live_region=tracked_region)
                except VisualQualityError as second:
                    if (captions or os.environ.get('LINYUAN_STATIC_CORNER_REPAIR','1')!='1'
                            or not str(second).startswith('真人动态区仍有稳定来源角标：')):
                        raise
                    # A move away from one logo can uncover a different corner.
                    # Map the second finding through its own stationary crop.
                    from static_corner_repair import additional_exclusions
                    path=repair.parent/'_tmp'/('live-region-'+repair.stem)/'corner_ocr.json'
                    if not path.is_file():raise
                    evidence=json.loads(path.read_text())
                    boxes=list(evidence.get('logos') or [])
                    if getattr(second,'upper_band',None):boxes.append(second.upper_band)
                    more=additional_exclusions(tracking,boxes,extra,W,H)
                    if not more:raise
                    combined=repair.with_name(repair.stem+'-combined.mp4')
                    (work/f'combined-repair{suffix}{marker}{n}.json').write_text(json.dumps(dict(
                        source_sha256=source_report.get('source_sha256'),source_start=s0,
                        duration=seg_dur,original=str(repair),repaired=str(combined),
                        source_exclusions=extra+more,original_tracking=tracking,
                        original_ocr=evidence,final_quality_approved=False),ensure_ascii=False,indent=2))
                    tracking=render_window(combined,list(source_marks)+extra+more)
                    verify_live_region_after_render(combined,live_region=tracked_region)
                    repair=combined
                tracked=repair
                if clipped_caption(source_text,tracking,H):
                    raise VisualQualityError('修复后真人动态区仍有截断的来源字幕')
            try:
                verify_prepared_live_motion(tracked,work/f'tracked-motion{suffix}{n}.json')
            except VisualQualityError as motion_error:
                if (not getattr(motion_error,'motion_objection',None) or not portrait_in_picture
                        or not portrait_release or layout_review or interview_plan or len(picks)!=1
                        or speaker!='林园' or not automatic_only() or os.environ.get('REPAIR_BVID')):
                    raise
                recovered=_portrait_motion_retry(tracked,tracking,region,motion_error.motion_objection,
                                                  work,f'{suffix}{n}')
                if not recovered:
                    raise
                tracked=recovered
            if portrait_in_picture:
                from portrait_replay import validate_enlargement
                from presentation import portrait_review_layout
                caption = portrait_review_layout(os.environ.get('LIVE_CARD_THEME', 'contrast'), region)
                try:
                    validate_enlargement(tracked, tracked_region,
                        (0, 0, region['width'], region['height']), region,
                        caption_top=caption['subtitle_region']['y'],tracking=tracking)
                except ValueError as exc:
                    if (not portrait_release or layout_review or interview_plan
                            or '个抽检帧可能遮住人物面部' not in str(exc)):
                        raise CaptionClearanceError(str(exc)) from exc
                    from guest_panel import clear_caption_band
                    adjusted=tracked.with_name(tracked.stem+'-clear.mp4')
                    clear_caption_band(tracked,adjusted,tracking,region,caption['subtitle_region']['y'])
                    verify_live_region_after_render(adjusted,live_region=tracked_region)
                    verify_prepared_live_motion(adjusted,work/f'tracked-motion-clear{suffix}{n}.json')
                    validate_enlargement(adjusted,tracked_region,(0,0,region['width'],region['height']),
                                         region,caption_top=caption['subtitle_region']['y'],tracking=tracking)
                    from batch_delivery import write_json
                    write_json(adjusted.with_suffix('.json'),tracking)
                    tracked=adjusted
                verify_review_tiled_source_marks(tracked, 0, seg_dur,
                                                work/f'tiled-portrait{suffix}{marker}{n}.json')
            windows[n] = (tracked, tracking)
        return windows

    if portrait_in_picture and portrait_release:
        from presentation import PORTRAIT_LARGE_LIVE_REGION
        live_region = PORTRAIT_LARGE_LIVE_REGION
        try:
            prepared_live = prepare_live_windows(live_region, '-large-')
        except ValueError as exc:
            if not deferred_wide or str(exc)!='该镜头未核实林园，不能切换到其他人':
                return retry_camera(exc)
            from wide_dialogue import plan
            strategy,crop_w,crop_h,border_proof,native_plan,landscape_proof=deferred_wide
            def check_dialogue_roles():
                from dialogue_roles import audit
                return audit(native_preview,dict(width=crop_w,height=crop_h),
                             _download_speaker_reference(speaker,work),_local_face_models(),
                             max(.45,LOCAL_FACE_COSINE_THRESHOLD),preview=True)
            proposal=plan(native_preview,crop_w,crop_h,native_landscape_detector,check_dialogue_roles)
            verify_review_tiled_source_marks(native_preview,0,geometry_duration,
                                             work/f'dialogue-marks{suffix}.json')
            landscape_proof={**landscape_proof,'dialogue_footer':proposal}
            (work/f'landscape_geometry{suffix}.json').write_text(
                json.dumps(landscape_proof,ensure_ascii=False,indent=2))
            source_report={**source_report,'use_caption_footer':True}
            use_live_video=portrait_in_picture=False
            live_crop=None
            dialogue_footer=True
            print(f"[横屏对谈] 保留完整横向画面，双人同框 {proposal['pairs']}/{proposal['samples']}，"
                  "字幕独立排版，仍须完整核验成片",flush=True)
    elif use_live_video:
        try:
            prepared_live = prepare_live_windows(live_region)
        except ValueError as exc:
            return retry_camera(exc)
    cw = get_copy()

    brand = brand_watermark_path()
    audio_card = None
    audio_card_portrait = None
    if strategy == "audio_card":
        # 视频顶部与封面共用完整短标题，投稿标题保留完整表述。
        first_pick = picks[0]
        audio_card_portrait = extract_audio_card_portrait(
            _download_speaker_reference(speaker,work),
            work / f"audio_card_portrait{suffix}.png")
        audio_card = make_audio_card(
            work / f"audio_card{suffix}.png", speaker, cw["cover_title"],
            portrait_path=audio_card_portrait, require_portrait=True, live_video=use_live_video,
            source_sha256=source_report.get('source_sha256'),
            live_region=live_region if live_region != LIVE_REGION else None)
    from presentation import layout_for, VERSION as PRESENTATION_VERSION
    layout = layout_for(crop_w, crop_h, strategy == "audio_card")
    if use_live_video:
        from presentation import live_card_layout
        layout = live_card_layout(os.environ.get('LIVE_CARD_THEME', 'contrast'))
    native_landscape_review = layout_review and layout['mode']=='landscape'
    if native_landscape_review and (source_report.get('use_caption_footer')
            or (source_report.get('native_context_proof') or {}).get('subtitle_strip_xywh')):
        raise VisualQualityError('此原画清理方案依赖独立字幕带，需先核验画内位置')
    # Keep the established optional footer in standard production.
    if strategy != 'audio_card' and not native_landscape_review and (
            os.environ.get('SUBTITLE_LAYOUT') == 'footer' or source_report.get('use_caption_footer')):
        from presentation import footer_layout_for
        layout = footer_layout_for(crop_w, crop_h,single_line=bool(source_report.get('use_caption_footer')))
    if dialogue_footer and (layout.get('canvas')!=proposal['canvas']
            or layout.get('source_region')!=proposal['source_region']
            or layout.get('subtitle_position')!='dedicated_footer'):
        raise VisualQualityError('对谈成片版式与原画证据不一致')
    if portrait_in_picture:
        from presentation import portrait_review_layout
        layout = portrait_review_layout(layout['live_card_theme'], live_region)
    if native_landscape_review:
        layout['subtitle_position'] = 'in_picture'
    caption_free_parts = []
    en_map = {}
    parts = []
    render_audio=audio_render_prefix(audio_policy(_sha256_file(src)))
    interview_tracking=None
    story_dialogue=None
    framing_proofs=[]
    for n, p in enumerate(picks, 1):
        idx = list(range(p["start"], p["end"] + 1))
        s0, s1 = cues[idx[0]]["start"], cues[idx[-1]]["end"]
        entries = [cue_caption_entry(cues[i],s0) for i in idx]
        ass = work / f"seg{suffix}{n}.ass"
        entries = semantic_caption_entries(entries, api_key, layout, work / f"semantic{suffix}-{n}.json",
                                           reviewed_groups=p.get('editorial_subtitles'))
        make_ass(entries, ass, crop_w, crop_h,
                 card_style=(strategy == "audio_card"), layout_override=layout)
        if p.get('field_dialogue'):
            from field_dialogue import accent_question
            accent_question(ass,p['field_dialogue'])
        elif story_treatment and (strategy != 'audio_card' or use_live_video):
            story_dialogue=_story_dialogue(cues,p,ass,out,speaker,source_report,require_live_video)
        seg = work / f"seg{suffix}{n}.mp4"
        vertical = H > W
        seg_dur = s1 - s0
        # 片头片尾淡入淡出 0.4s：修「开头结束断帧」的视觉突兀（2026-08-27）
        fades=[]
        if n==1:fades.append('fade=t=in:st=0:d=0.4')
        if n==len(picks):fades.append(f'fade=t=out:st={max(0,seg_dur-.4):.2f}:d=0.4')
        fade=','.join(fades) or 'null'
        if strategy == "audio_card":
            cmd = [
                "ffmpeg", "-y", "-loglevel", "error",
                "-loop", "1", "-framerate", "30", "-i", str(audio_card),
                "-ss", str(s0), "-t", str(seg_dur), "-i", str(src),
            ]
            if use_live_video:
                # 原画已通过人物匹配与取景预检；按窗口宽高比实裁并精确缩放，
                # 不使用 pad，因而不会产生右侧黑块。
                tracked, tracking = prepared_live[n]
                framing_proofs.append(tracking['framing'])
                if interview_plan:
                    from interview_graphics import clean_interview_graphics
                    tracking=clean_interview_graphics(tracked,tracking,entries,
                        source_report['source_sha256'],work/f'graphics{suffix}{n}')
                    interview_tracking={**tracking,'source_sha256':source_report['source_sha256']}
                cmd += ["-i",str(tracked)]
            else:
                vf = f"ass={ass},{fade}"
                cmd += ["-filter_complex", f"[0:v]{vf}[outv]",
                        "-map", "[outv]", "-map", "1:a:0"]
        else:
            from presentation import footer_filter
            vf = f"setpts=PTS-STARTPTS,{clean_vf},setsar=1,{footer_filter(layout)},ass={ass},{fade}"
            cmd = [
                "ffmpeg", "-y", "-loglevel", "error", "-ss", str(s0),
                "-t", str(seg_dur), "-i", str(src),
                "-loop", "1", "-framerate", "30", "-i", str(brand),
                "-filter_complex", brand_overlay_filter(vf, crop_w, crop_h,
                    **({'credit_bottom':62} if (native_plan or {}).get('native_context_proof',{}).get('stage_prop') else {})),
                "-map", "[outv]", "-map", "0:a:0",
            ]
        audio_and_timeline = [
            "-af", render_audio+"asetpts=PTS-STARTPTS,highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-r", "30",
            "-t", str(seg_dur), "-shortest",
        ]
        timeout = max(180, int(seg_dur * 8))
        if use_live_video:
            plate = work / f'caption-free{suffix}-{n}.mp4' if portrait_in_picture else None
            render_live_card_segment(cmd, live_region, ass, fade, seg, audio_and_timeline, timeout, plate)
            if plate is not None:
                caption_free_parts.append(plate)
        else:
            subprocess.run([*cmd, *audio_and_timeline, '-c:v', 'libx264', '-preset', 'slow',
                            '-crf', '18', str(seg)], check=True, timeout=timeout)
        parts.append(seg)

    final = out / f"final{suffix}.mp4"
    final_name = final.name          # 真实文件名，跳段后编号会与列表下标脱节，必须回传
    _concat_parts(parts, final)
    caption_free_plate = None
    if caption_free_parts:
        caption_free_plate = work / f'caption-free-final{suffix}.mp4'
        _concat_parts(caption_free_parts, caption_free_plate)
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(final)],
        capture_output=True, text=True).stdout.strip() or 0)
    if dur < editorial.MIN_SECONDS:
        raise VisualQualityError(f'实际成片不足{editorial.MIN_SECONDS:g}秒，隔离后更换完整观点')
    final_w, final_h = ensure_min_short_edge(final, label="裁切后成片")
    # audio_card 的整张画布、标题、字幕和水印均由本流程生成，人物图也来自
    # 权威参考照；再用通用角标 OCR 扫它只会把模板自有标题误报为第三方角标。
    # 真实原画策略仍必须逐帧复检。
    from presentation import verify_render
    live_checks = verify_render(final, layout)
    if border_proof is not None:
        live_checks['source_border_geometry'] = border_proof
    if use_live_video:
        elapsed=0; junction_times=[]
        for pick in picks[:-1]:
            elapsed+=cues[pick['end']]['end']-cues[pick['start']]['start']
            junction_times.extend((max(0,elapsed-.25),elapsed+.25))
        live_checks.update(verify_live_region_after_render(final,extra_times=junction_times,
            actor_times=interview_tracking['target_sample_times'] if interview_tracking else (),
            live_region=live_region,caption_free_plate=caption_free_plate))
        live_checks['junction_frames_checked']=len(junction_times)
        live_checks['final_live_identity']=verify_final_live_identity(
            final,work,speaker,api_key,suffix,
            target_times=interview_tracking['target_sample_times'] if interview_tracking else None,
            live_region=live_region)
        external_logos = []
    else:
        external_logos = detect_external_logos_after_render(
            final, strategy, final_w, final_h)
        if strategy!='audio_card' and not external_logos:
            regions=dict(live_region=dict(x=0,y=0,width=final_w,height=int(final_h*.8)),
                         identity_region=dict(x=0,y=0,width=final_w,height=final_h))
            try:
                live_checks['final_live_identity']=verify_final_live_identity(
                    final,work,speaker,api_key,suffix,**regions,
                    **({'profile_review':True} if (_camera_plan and not dialogue_footer and len(picks)==1
                        and automatic_only() and not layout_review and not os.environ.get('REPAIR_BVID')) else {}),
                    **({'story_motion_review':True} if story_treatment and not dialogue_footer else {}),
                    **({'dialogue_footer':True,'independent_dialogue':bool(proposal.get('independent')),
                        'dialogue_region':(
                        proposal['source_region'] if proposal.get('role_review') else None)} if dialogue_footer else {}))
            except VisualQualityError as problem:
                if (_camera_plan and not story_treatment and len(picks)==1
                        and picks[0].get('intro_retry') and not dialogue_footer
                        and speaker=='林园' and automatic_only() and not layout_review
                        and not os.environ.get('REPAIR_BVID') and layout.get('mode')=='landscape'
                        and layout.get('subtitle_position')=='dedicated_footer'
                        and re.fullmatch('成片动态窗口目标人物不足5/6帧：[0-4]/6',str(problem))):
                    from reverse_closeups import recheck as check_shots
                    from interview_opening import question_timing
                    from live_motion import verify_window
                    retained=[cues[i] for i in sel]
                    questions=question_timing(retained)
                    if not questions or questions!=picks[0]['question_times']:
                        raise VisualQualityError('提问原声与最终选段不一致') from problem
                    directory=work/f'final_identity{suffix}-shots'
                    verdict,interview_tracking=check_shots(
                        final,regions['identity_region'],_download_speaker_reference(speaker,work),
                        _local_face_models(),max(.45,LOCAL_FACE_COSINE_THRESHOLD),
                        float(probe(final,'format=duration')),retained,
                        source_report['source_sha256'],directory)
                    interview_tracking['question_times']=questions
                    motion=verify_window(final,regions['live_region'])
                    identity=dict(verdict,version=1,speaker=speaker,sample_count=6,primary_face=True,
                        media_sha256=_file_sha256(final),identity_region=regions['identity_region'],motion=motion)
                    if not motion['passed'] or identity['media_sha256']!=interview_tracking['media_sha256']:
                        raise VisualQualityError('访谈动作或成片复核未通过')
                    (directory/'verification.json').write_text(json.dumps(identity,ensure_ascii=False,indent=2))
                    live_checks['final_live_identity']=identity
                    print('[访谈复核] 逐帧分离提问与回答，嘉宾镜头交叉核对 6/6',flush=True)
                else:
                    if (not _camera_plan or not story_treatment or len(picks)!=1 or dialogue_footer
                            or speaker!='林园' or not automatic_only() or layout_review or os.environ.get('REPAIR_BVID')
                            or layout.get('subtitle_position')!='dedicated_footer'
                            or not re.fullmatch('成片动态窗口目标人物不足5/6帧：[34]/6',str(problem))):
                        raise
                    # A host is never a guest match. Audit the *whole* encoded
                    # video, then check six guest close-ups on the final again.
                    from camera_turns import audit as audit_turns
                    interview_tracking=audit_turns(final,_download_speaker_reference(speaker,work),
                        _local_face_models(),[cues[i] for i in sel],source_report['source_sha256'],
                        layout['source_region'])
                    identity=verify_final_live_identity(final,work,speaker,api_key,suffix+'-turns',
                        target_times=interview_tracking['target_sample_times'],**regions)
                    if (identity['media_sha256']!=interview_tracking['media_sha256']
                            or set(identity['same_person_frames'])!=set(range(1,7))):
                        raise VisualQualityError('完整正反打访谈中回答人的六个时间点未全部确认')
                    live_checks['final_live_identity']=identity
                    print('[对谈复核] 全片逐帧核对角色，提问镜头不作为嘉宾；回答镜头核验 6/6',flush=True)
            live_checks['corner_review']=dict(version=2026091301,passed=True,sampled_frames=6,
                media_sha256=_file_sha256(final),policy='platform_or_persistent_text')
    if external_logos:
        raise VisualQualityError(f"成片清理后仍检出外部角标：{external_logos}")
    transcript_text = "".join(cues[i]["text"] for i in sel)
    fingerprints = build_content_fingerprints(final, transcript_text)
    preview_name, contact_sheet_name = make_review_assets(
        final, out, suffix, dur)

    cover_name = "cover_16x9.jpg"
    cover = out / (f"cover{suffix}.jpg" if suffix else cover_name)
    cover_fallback_reason=None
    try:
        from presentation import select_cover_style
        requested_cover='scene' if story_treatment else os.environ.get("COVER_STYLE", "auto")
        original_cover_first=requested_cover=='auto'
        selected_cover_style=select_cover_style(
            original_cover_first or strategy!='audio_card' or use_live_video,cw['title'],requested_cover)
        if prepared_scene_cover is not None:
            if (cover!=prepared_scene_cover or selected_cover_style!='scene'
                    or _file_sha256(cover)!=prepared_scene_cover_sha):
                raise VisualQualityError('现场封面预检文件或指纹发生变化，禁止复用')
            cover_person_image_source='verified_source_frame'
        else:
            if selected_cover_style not in {'scene','editorial'}:
                raise VisualQualityError('仅允许本段实拍封面')
            from replay_evidence import still_crop
            portrait_crop=still_crop(prepared_live,cover_intervals,W,H)
            selected_cover_style,cover_fallback_reason=make_new_video_cover(
                src,None,cover_intervals,cw["cover_title"],speaker,cover,clean_filter=portrait_crop or clean_vf,
                preferred_time=(visual_report or {}).get("best_cover_time"),
                reference_path=work / "speaker_reference.jpg",style=selected_cover_style,
                automatic=not story_treatment and requested_cover=='auto',retained_only=True,
                archive_context=archive_context,
                source_url=os.environ.get('SOURCE_ORIGIN_URL'),
                source_duration=source_report.get('duration_sec'))
            cover_person_image_source = "verified_source_frame"
    except Exception as e:
        raise VisualQualityError(f"封面生成/人物/角标复检失败：{e}") from e
    subtitle_files = []
    for n in range(1, len(picks) + 1):
        name = f"subtitles{suffix}-{n}.ass"
        (out / name).write_bytes((work / f"seg{suffix}{n}.ass").read_bytes())
        subtitle_files.append(name)
    rendered_subtitle_text = editorial.subtitle_files_text(out, subtitle_files)
    subtitle_integrity_error = editorial.transcript_integrity_error(rendered_subtitle_text)
    if subtitle_integrity_error:
        raise VisualQualityError(subtitle_integrity_error)
    edit_proof_files=[]
    for n in range(1,len(picks)+1):
        name=f'subtitle_edit_proof{suffix}-{n}.json'
        shutil.copy2(work/f'semantic{suffix}-{n}.editing.json',out/name)
        edit_proof_files.append(name)
    from caption_readability import replay_edit_proof, display_payload_text
    proof_display=''.join(replay_edit_proof(json.loads((out/name).read_text()))[1]
                          for name in edit_proof_files)
    if display_payload_text(proof_display)!=display_payload_text(rendered_subtitle_text):
        raise VisualQualityError('字幕编辑证明与真实ASS字幕不一致，拒绝输出为合格成片')
    meta = {
        **editorial.duration_metadata(round(dur, 3)),
        **({'native_cleanup_proof':native_plan['native_context_proof']} if proposed_native else {}),
        "editorial_review": argument_review,
        "editorial_policy_version": editorial.VERSION,
        "subtitle_files": subtitle_files,
        "subtitle_text_sha256": editorial.text_digest(rendered_subtitle_text),
        "final": final_name,
        "title": cw["title"], "desc": cw["desc"], "tags": cw["tags"],
        "cover_title":cw['cover_title'], "cover_copy":cw['cover_copy'],
        "video_title":cw['cover_title'] if strategy=='audio_card' else None,
        "video_title_proof":(json.loads(Path(str(audio_card)+'.title-proof.json').read_text())
                             if audio_card else None),
        "title_candidates":cw['title_candidates'],"packaging_version":cw['packaging_version'],
        "copy_identity":cw.get('copy_identity') or {},
        **({'copy_attempts':cw['copy_attempts']} if cw.get('copy_attempts') else {}),
        "editorial_profile":'baseline',
        "editorial_selection":cw.get('editorial_selection'),
        **({'title_handoff':cw['title_handoff']} if cw.get('title_handoff') else {}),
        **({'reviewed_title_record':cw['reviewed_title_record']} if cw.get('reviewed_title_record') else {}),
        "cover_fallback_reason":cover_fallback_reason,
        "cover": cover.name if cover else None,
        "preview_30s": preview_name,
        "contact_sheet_6": contact_sheet_name,
        "review_assets_verified": True,
        "title_quality_verified": cw.get("title_quality_verified") is True,
        "title_rewrite":cw.get("title_rewrite"),
        "visual_standard_version": VISUAL_STANDARD_VERSION,
        "cover_standard_version": COVER_STANDARD_VERSION,
        "cover_person_image_verified": True,
        "cover_person_image_source": cover_person_image_source,
        "presentation_version": PRESENTATION_VERSION,
        "layout_proof": layout,
        "cover_proof": json.loads(Path(str(cover)+".proof.json").read_text()),
        "subtitle_word_boundaries_verified": True,
        "subtitle_semantic_groups_verified": True,
        "subtitle_readability_version": layout["readability_version"],
        "subtitle_edit_proof_version": 1,
        "subtitle_edit_proofs": edit_proof_files,
        **live_checks,
        "duration_sec": round(dur, 3),
        "resolution": {"width": final_w, "height": final_h,
                       "short_edge": min(final_w, final_h)},
        "fingerprints": fingerprints,
        "watermark_removed": strategy != "direct",
        "watermark_verified": True,
        "clean_strategy": strategy,
        "native_context_proof":(native_plan or {}).get('native_context_proof'),
        "native_landscape_proof":landscape_proof,
        "interview_context":interview_tracking,
        "framing_proofs":framing_proofs,
        "audio_card_template": (AUDIO_CARD_TEMPLATE
                                if strategy == "audio_card" else None),
        "render_mode": ("live_video_card" if use_live_video
                        and strategy == "audio_card" else strategy),
        "brand_watermark_applied": True,
        "brand_watermark": {
            "name": "园来滚雪球", "position": "top-right",
            "width_ratio": BRAND_WATERMARK_WIDTH_RATIO,
            "opacity": BRAND_WATERMARK_OPACITY,
        },
        "segments": [{"start": cues[p["start"]]["start"],
                      "end": cues[p["end"]]["end"], "reason": p["reason"]}
                     for p in picks],
    }
    meta['source_sha256']=source_report.get('source_sha256')
    if story_treatment:
        # A negative decision on a new delivery must survive inventory refresh.
        meta['dialogue_review_version'] = 1
    if len(picks)==1 and (story_dialogue or picks[0].get('field_dialogue')):
        proof=story_dialogue or picks[0]['field_dialogue']
        if ((story_treatment and not story_dialogue) or meta['render_mode']=='audio_card' or not require_live_video
                or proof['source_sha256']!=meta['source_sha256']):
            raise VisualQualityError('现场对话必须使用同一原片并通过正式真人画面复检')
        meta['field_dialogue']=proof
        meta['column']='field-dialogue-v1'
    from landscape import selected, optional_reframe
    requested=os.environ.get('OUTPUT_LAYOUT','auto')
    if not os.environ.get('REPAIR_BVID') and selected(meta,requested):
        print('[横版] 保留已核验真人窗口与完整音频，重新排字幕并复检实际成片',flush=True)
        meta=optional_reframe(meta,out,work/f'landscape{suffix}',speaker,api_key,
                              requested=requested,
                              **({'source_plate':caption_free_plate} if requested=='landscape'
                                  and portrait_in_picture and portrait_release and automatic_only()
                                  and caption_free_plate is not None else {}))
    if meta['cover_proof'].get('source_kind')=='verified_archive_portrait':
        from portrait_library import bind
        bind(meta)
    if layout_review:
        meta['layout_review_only'] = True
    if story_treatment:
        from publishing_experiment import attach_proof
        try:
            meta=attach_proof(meta,[cues[i] for i in sel],picks[0]['story_selection'],
                              float(source_report.get('duration_sec') or 0))
        except ValueError as exc:
            raise VisualQualityError('现场故事实验未通过：'+str(exc)) from exc
    return meta


class PartDeadlineExceeded(BaseException):
    """A wall-clock deadline must escape lower-level broad Exception retries."""


def _produce_with_layout_preference(*args,**kwargs):
    """Try a real portrait window once, preserving the original native route.

    Only a picture rejection BEFORE independent ASR/copy may select the native
    route. No retry of title/ASR/cover failures, source changes or relabelling.
    The caller's one existing wall-clock budget covers both attempts.
    """
    from publishing_experiment import profile,TREATMENT
    picks=kwargs.get('preselected_picks') or []
    width=kwargs.get('W',args[8] if len(args)>8 else 0)
    height=kwargs.get('H',args[9] if len(args)>9 else 0)
    requested=(profile()==TREATMENT and os.environ.get('OUTPUT_LAYOUT','auto')=='portrait'
               and width>height and len(picks)==1 and bool(picks[0].get('story_selection')))
    if not requested:return _produce_one(*args,**kwargs)
    phase={}
    try:
        result=_produce_one(*args,**kwargs,_portrait_attempt=True,_picture_phase=phase)
    except (ValueError,VisualQualityError) as exc:
        from production_diagnostics import failure_category
        picture=(failure_category(exc) in {'framing','resolution','identity','motion'}
                 or str(exc)=='该镜头未核实林园，不能切换到其他人'
                 or str(exc).startswith('真人动态区仍有原素材字幕'))
        if (not phase.get('picture_started') or phase.get('copy_started') or phase.get('cover_failed')
                or isinstance(exc,EditorialReviewUnavailable) or not picture):
            raise
        print('[实验竖版预检] 原始像素无法安全取竖版；保留原生画面重新完整核验，不计作竖版：'+str(exc),flush=True)
        return _produce_one(*args,**kwargs)
    if result is not None:
        resolution=result.get('resolution') or {}
        if not resolution.get('height',0)>resolution.get('width',0)>0:
            raise VisualQualityError('竖版试取景未交付真实竖版尺寸，不得改标签计入竖版')
    return result


def produce_part_with_budget(*args, budget_sec=None, **kwargs):
    import signal
    seconds=float(budget_sec if budget_sec is not None else
                  os.environ.get('PART_RENDER_BUDGET_SEC','1800'))
    if not hasattr(signal,'setitimer'):
        return _produce_with_layout_preference(*args,**kwargs)
    def expired(signum,frame):
        raise PartDeadlineExceeded()
    previous=signal.signal(signal.SIGALRM,expired)
    timer=signal.setitimer(signal.ITIMER_REAL,seconds)
    try:
        return _produce_with_layout_preference(*args,**kwargs)
    except PartDeadlineExceeded:
        raise PartProductionUnavailable(f'单片超过{seconds:g}秒生产预算，保留原始证据并隔离后继续后续片段') from None
    finally:
        signal.setitimer(signal.ITIMER_REAL,*timer)
        signal.signal(signal.SIGALRM,previous)


def selected_part_numbers(spec, work_items):
    if not re.fullmatch(r'[1-9][0-9]*(,[1-9][0-9]*)*',spec):
        raise ValueError('选段补产编号必须是正整数')
    numbers={int(n) for n in spec.split(',')}
    if not numbers.issubset(set(range(1,len(work_items)+1))):
        raise ValueError('补产编号不在本次已验证选段中')
    if any(not work_items[n-1][2] for n in numbers):
        raise ValueError('按条补产需要已完成并验证的选段，不能指定未选片的母片分块')
    return numbers


def story_selection_inputs(cues, candidates, source_report, source_url, publication_state):
    """Spend the bounded story-reader context only on unpublished ranges.

    This is a preflight, not publication approval: final source, content and
    media deduplication still run against the actual retained clip.
    """
    from publishing_experiment import TREATMENT, family_metadata, comparison_state
    family=family_metadata(source_report.get('source_sha256'),
                           float(source_report.get('duration_sec') or 0))
    eligible=[]; excluded=[]
    for index,pick in enumerate(candidates):
        meta=dict(source_sha256=source_report.get('source_sha256'),editorial_profile=TREATMENT,
            long_story_family=family,segments=[dict(start=cues[pick['start']]['start'],
                                                  end=cues[pick['end']]['end'])])
        history=comparison_state(meta,publication_state,preflight=True)
        reason=editorial.source_reuse_error(meta,source_url,history)
        if not reason:reason=published_transcript_error(cues,[pick],history)
        if reason:excluded.append(dict(candidate_index=index,start=pick['start'],end=pick['end'],reason=reason))
        else:eligible.append(pick)
    return eligible,excluded


def published_transcript_error(cues,picks,state):
    """Same raw text fingerprints as final output; no approval on a miss."""
    from publication_fingerprints import find_transcript_duplicate
    selected=sorted({i for pick in picks for i in range(pick['start'],pick['end']+1)})
    text=''.join(cues[i]['text'] for i in selected)
    fingerprints=dict(transcript_ngrams=transcript_ngram_fingerprints(text),
                      transcript_simhash=transcript_fingerprints(text))
    duplicate=find_transcript_duplicate(fingerprints,state)
    if duplicate:
        return '与已发布内容文字指纹重复：'+duplicate['reason']+'（'+duplicate['bvid']+'）'
    return None


def quiet_question_cut(src, source_sha, at):
    """Require a real pause at the proposed cut, including on ASR cache hits."""
    from array import array
    try:
        pcm=subprocess.run([
            'ffmpeg','-nostdin','-v','error','-ss',f'{at-0.08:.6f}','-i',str(src),
            '-vn','-t','0.80','-ar','16000',*audio_asr_args(audio_policy(source_sha)),
            '-f','s16le','-'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True,timeout=8).stdout
    except (subprocess.SubprocessError,OSError,ValueError):
        return False
    if len(pcm)!=25600:
        return False
    samples=array('h',pcm)
    if sys.byteorder!='little':
        samples.byteswap()
    # 20 ms windows. The 80 ms centred on the cut must be quiet both
    # absolutely and relative to the sound that follows. Reject flat silence.
    power=[sum(v*v for v in samples[i:i+320])/320 for i in range(0,len(samples),320)]
    pause=max(power[2:6])
    speech=max(power[6:])
    return speech>200**2 and pause<650**2 and pause*32<speech


def all_published_ranges(cues, picks, history):
    """Only seek another section when every original selection is a text duplicate."""
    if not picks or not history or not history.get('published'):
        return ()
    for pick in picks:
        if not published_transcript_error(cues,[pick],history):
            return ()
    return tuple((pick['start'],pick['end']) for pick in picks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--max-outputs', type=int, default=0,
                    help='Stop after this many fully accepted outputs; 0 uses the source plan (new keynote proposals default to two)')
    ap.add_argument('--only-reviewed-parts', default='',
                    help='Recovery only: comma-separated reviewed source part numbers; default all')
    ap.add_argument('--only-selected-parts', default='',
                    help='Render only these validated automatic selections; all gates still run')
    ap.add_argument("--source", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--speaker", default="林园")
    ap.add_argument("--occasion", default="")
    ap.add_argument("--source-platform", default="", help="来源平台(bilibili/weibo/tencent 等)")
    ap.add_argument("--dry-run", action="store_true", help="只挑金句,不出片")
    ap.add_argument("--source-check-only", action="store_true",
                    help="只执行下载后素材质检，不进入 ASR/切片")
    ap.add_argument("--source-report", default="",
                    help="素材质检报告路径；前置检查和正式出片共用")
    ap.add_argument("--target-parts", type=int, default=0,
                    help="专用对标模式：固定产出多少条观点切片")
    ap.add_argument("--include-full", action="store_true",
                    help="在观点切片后追加一条完整访谈")
    ap.add_argument("--prefer-live-video", action="store_true",
                    help="默认使用裁净后的真人动态画面卡；静态肖像仅作失败回退")
    ap.add_argument("--require-live-video", action="store_true",
                    help="自动生产必须保留合格真人动态画面；不可回退为音频卡")
    ap.add_argument("--split-highlights", action="store_true",
                    help="把每个完整金句独立渲染/隔离，单条失败不淘汰同源其他金句")
    ap.add_argument('--field-dialogue-preview', action='store_true',
                    help='独立现场对话试制，输出至私有预览目录，不创建库存')
    args = ap.parse_args()
    if args.field_dialogue_preview and (args.source_check_only or args.dry_run or
            args.include_full or args.only_selected_parts or args.only_reviewed_parts or
            args.target_parts or args.speaker != '林园' or
            not re.fullmatch(r'[A-Za-z0-9_-]{1,96}', args.slug)):
        ap.error('现场对话仅支持独立试制，请使用独立的英文或数字标识')
    if args.max_outputs < 0:
        ap.error('--max-outputs cannot be negative')
    if automatic_only() and (args.only_reviewed_parts or args.target_parts):
        ap.error('Automatic mode cannot use reviewed ranges or fixed editorial structures')

    archive_gap=args.slug.startswith('ly-story-gap-')
    if archive_gap and not args.source_check_only:
        import story_gap_input
        from publishing_experiment import digest as gap_digest
        if (not re.fullmatch(r'ly-story-gap-[A-Za-z0-9_-]+',args.slug)
                or not automatic_only() or not args.require_live_video or not args.split_highlights
                or args.speaker!='林园' or args.include_full or args.only_selected_parts
                or args.only_reviewed_parts or args.target_parts or args.dry_run or args.field_dialogue_preview
                or os.environ.get('REPAIR_BVID') or not os.environ.get('PUBLICATION_STATE_PATH')
                or editorial.CONTENT_POLICY!='reference_v1'):
            raise VisualQualityError('补选仅限有发布台账的自动现场故事生产')
    publication_state={}
    if args.field_dialogue_preview:
        from field_dialogue import validate_history
        from publication_history import read
        if not args.source_report or not os.environ.get('PUBLICATION_STATE_PATH'):
            ap.error('现场对话必须提供 --source-report 和 PUBLICATION_STATE_PATH')
        # Always compare the full snapshot. A preview slug must never exempt a receipt.
        try:
            publication_state=read(os.environ['PUBLICATION_STATE_PATH'])
            validate_history(publication_state, os.environ.get('SOURCE_ORIGIN_URL',''))
        except (OSError, ValueError, TypeError) as exc:
            ap.error(str(exc))
    elif not args.source_check_only and os.environ.get('PUBLICATION_STATE_PATH'):
        from publication_history import read
        from retired_mothers import comparison
        publication_state=comparison(read(os.environ['PUBLICATION_STATE_PATH']), args.slug)

    src = Path(args.source)
    if not src.is_file():
        sys.exit(f"找不到源:{src}")
    api_key = load_key()
    if TEXT_BACKEND == 'siliconflow' and not api_key:
        sys.exit("缺 SILICONFLOW_API_KEY(放 .env 或环境变量)")

    if args.field_dialogue_preview:
        out = BASE / "output" / "field-dialogue" / args.slug
        out.mkdir(parents=True, exist_ok=False)
    else:
        out = BASE / "deliver" / args.slug
    work = out / "_tmp"
    work.mkdir(parents=True, exist_ok=True)
    if args.field_dialogue_preview:
        # Read-only inputs. transcribe() checks source digest, ASR provenance and cue hash.
        prior = BASE / "deliver" / args.slug / "_tmp"
        for name in ("asr_cache.json", "cues_raw.json"):
            if (prior / name).is_file():
                shutil.copyfile(prior / name, work / name)

    report_path = Path(args.source_report) if args.source_report else \
        work / "source_quality.json"
    if args.source_check_only:
        report = run_source_quality_gate(
            src, work, args.speaker, api_key, report_path)
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report.get("passed") is True else 2

    try:
        if args.source_report:
            source_report = load_source_quality_report(src, report_path)
        else:
            source_report = run_source_quality_gate(
                src, work, args.speaker, api_key, report_path)
            if source_report.get("passed") is not True:
                raise VisualQualityError(
                    source_report.get("reason") or "素材质检未通过")
    except VisualQualityError as e:
        print(json.dumps({"stage": "source-quality", "reason": str(e)},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    version_error=editorial.source_version_error(source_report,os.environ.get('SOURCE_ORIGIN_URL',''),publication_state)
    if version_error:
        failure=dict(slug=args.slug,accepted=0,retryable=False,failure_stage='source-version',
            reason=version_error,rejected=[dict(stage='source-version',reason=version_error)],
            source_context={**{k:source_report.get(k) for k in ('passed','source_sha256','duration_sec','resolution')},
                'source_url':os.environ.get('SOURCE_ORIGIN_URL','')},selection_completed=False)
        (out/'batch_report.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(dict(stage='source-version',reason=version_error),ensure_ascii=False),file=sys.stderr)
        return 2

    from reviewed_source_context import context_for
    source_context = context_for(source_report.get('source_sha256'))
    if source_context:
        # An upload title is not evidence that a historical speech happened today.
        # Preserve the original supplied occasion separately for audit.
        source_context['supplied_occasion'] = args.occasion
        args.occasion = source_context['occasion']

    resolution = source_report["resolution"]
    W, H = int(resolution["width"]), int(resolution["height"])
    clean_resolution = source_report.get("clean_output_resolution") or resolution
    output_w = int(clean_resolution.get("width") or W)
    output_h = int(clean_resolution.get("height") or H)
    existing_subtitles = False
    visual_report = source_report["visual_identity"]

    # Route impossible native scene covers before choosing source candidates.
    # Otherwise a requested T skips keynote extraction, then becomes C too late
    # and loses that same control extraction path despite reusable raw ASR.
    from source_profile_feasibility import profile_for_source, ordinary_retry_ready
    requested_editorial_profile=profile_for_source(source_report,work)
    if archive_gap:
        gap_url=os.environ.get('SOURCE_ORIGIN_URL','')
        story_gap_input.receipt(publication_state,args.slug,source_report,gap_url)

    try:
        cues = transcribe(src, work, api_key)
    except SparseRecognition as exc:
        failure=sparse_recognition_report(args.slug,src,source_report,str(exc))
        (out/'batch_report.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(failure['rejected'][0],ensure_ascii=False),file=sys.stderr)
        return 2
    # Keep cached ASR immutable. Only apply a correction confirmed on this source.
    from source_subtitle_repair import verify_source
    if archive_gap:
        raw_gap_digest=gap_digest(cues)
    cues,subtitle_changes=verify_source(src,cues,_ocr)
    import spoken_recovery
    os.environ['LINYUAN_SPOKEN_VERIFIED']='0'
    speech_mode=(automatic_only() and not args.field_dialogue_preview and not archive_gap
        and args.require_live_video and args.split_highlights and not args.include_full and not args.target_parts
        and not args.dry_run and not args.only_reviewed_parts and not args.only_selected_parts
        and args.speaker=='林园' and editorial.CONTENT_POLICY=='reference_v1'
        and not os.environ.get('REPAIR_BVID') and publication_state.get('published')
        and spoken_recovery.enabled(publication_state,args.slug,source_report,os.environ.get('SOURCE_ORIGIN_URL','')))
    only_experiences=speech_mode and spoken_recovery.discovery_only(publication_state,args.slug)
    if speech_mode:
        os.environ['LINYUAN_SPOKEN_VERIFIED']='1'
        try:
            cues,notes=spoken_recovery.verify(src,cues,work,source_report['source_sha256'],
                                             release_local_text_weights_for_asr)
            subtitle_changes.extend(notes)
            if notes:
                from batch_delivery import write_json
                write_json(work/'selection_diagnostics_spelling.json',notes)
            print('[原声复核] 领域同音词经双模型与上下文交叉核对',len(notes),flush=True)
        except (ValueError,TypeError,KeyError,IndexError,AttributeError,ImportError,OSError,
                RuntimeError,subprocess.SubprocessError) as problem:
            print('[原声复核] 未取得完整证据，不改字，仍须原文审核',type(problem).__name__,flush=True)
    if args.field_dialogue_preview:
        from field_dialogue import preview
        info = preview(src, source_report, cues, args.occasion, out, publication_state,
                       os.environ.get("SOURCE_ORIGIN_URL", ""))
        print(json.dumps(info, ensure_ascii=False))
        return 0
    from historical_queue import retry_batch, followup_batch
    if any(r['child']==args.slug for r in retry_batch()+followup_batch()):
        if os.environ.get('SUPPLEMENTARY_ASR_DIR'):
            from number_readback import compare
            from historical_queue import task
            row=task(args.slug)
            if row.get('number_recheck') and source_report.get('source_sha256')==row['source_sha256']:
                lo,hi=row['ranges'][0]
                readbacks=compare(src,[c for c in cues if c['start']>=lo and c['end']<=hi],
                                  Path(os.environ['SUPPLEMENTARY_ASR_DIR']))
                source_report['timed_readbacks']=readbacks
                print('[原声复听] 逐处交叉核对',len(readbacks),'处，四次一致',
                      sum(r['sensevoice']==r['paraformer']==2 for r in readbacks),flush=True)
        from replay_evidence import mark_paused_repeats
        cues,pauses=mark_paused_repeats(cues,source_report.get('source_sha256'),
                                          source_report.get('timed_readbacks',[]))
        subtitle_changes.extend(pauses)
    (work/'source_subtitle_repairs.json').write_text(json.dumps(
        dict(source_sha256=source_report.get('source_sha256'),changes=subtitle_changes),
        ensure_ascii=False,indent=2))
    # 元数据描述实际成片画布；音频卡统一为 16:9，不能沿用原素材方向。
    vertical = output_h > output_w

    # 平台推断
    platform = story_source_platform(args.source_platform or "", os.environ.get("SOURCE_ORIGIN_URL", ""), args.slug)
    if not platform:
        src_str = str(src).lower()
        if "bilibili" in src_str or "bv" in src_str:
            platform = "bilibili"
        elif "weibo" in src_str or "weibocdn" in src_str:
            platform = "weibo"
        elif "tencent" in src_str or "qq.com" in src_str:
            platform = "tencent"
        elif "xueqiu" in src_str:
            platform = "xueqiu"
        elif "douyin" in src_str:
            platform = "douyin"
        elif "haokan" in src_str:
            platform = "haokan"
        elif "netease" in src_str or "163.com" in src_str:
            platform = "netease"
        else:
            platform = "unknown"

    # A reviewed edit list fixes continuous topic boundaries only. Every range
    # still goes through independent argument, caption, visual and media gates.
    from curated_editorial import source_ranges
    curated=None if automatic_only() else source_ranges(cues,source_report.get('source_sha256'))
    from stock_upgrade_plan import source_ranges as stock_ranges
    stock=None if automatic_only() else stock_ranges(cues,source_report.get('source_sha256'),args.slug)
    if stock is not None:curated=stock
    from historical_queue import task, exact
    diagnostics={}
    transcript_retry=args.slug.startswith('ly-asr-')
    if transcript_retry:
        import transcript_retry as retry_reader
        queued=retry_reader.request(args.slug)
        if (not automatic_only() or not args.require_live_video or args.dry_run or args.speaker!='林园'
                or args.only_reviewed_parts or os.environ.get('REPAIR_BVID') or curated is not None):
            raise VisualQualityError('字幕重试必须走正式真人出片流程')
    else:
        queued = task(args.slug)
    replay=args.slug.startswith('ly-story-replay-')
    source_picks=[]
    keynote_review={}
    if archive_gap:
        # Never run ordinary discovery, expand question openings, or re-rank
        # old ranges. Re-read both snapshots after potentially expensive ASR.
        if queued or curated is not None:
            raise VisualQualityError('补选不能与人工指定或历史任务混用')
        from publication_history import read
        publication_state=read(os.environ['PUBLICATION_STATE_PATH'])
        gap_inventory=json.loads((BASE/'.automation'/'source_inventory.json').read_text())
        from archive_timing import reference_path
        source_picks=story_gap_input.candidates(publication_state,args.slug,source_report,gap_url,
            cues,raw_gap_digest,gap_inventory,time.time(),reference=reference_path(work))
        gap_receipt=story_gap_input.receipt(publication_state,args.slug,source_report,gap_url)
        if 'correction' in gap_receipt:
            from conversion_readback import apply as apply_conversion
            original,excluded=story_selection_inputs(cues,source_picks,source_report,gap_url,publication_state)
            if excluded or original!=source_picks:
                raise VisualQualityError('原版问答与发布记录重叠，不能靠校字重新选用')
            cues=apply_conversion(src,work,cues,gap_receipt,source_report['source_sha256'],gap_url)
            source_picks=story_gap_input.candidates(publication_state,args.slug,source_report,gap_url,
                cues,raw_gap_digest,gap_inventory,time.time(),corrected=True)
            proof=gap_receipt['correction']
            subtitle_changes.append(dict(kind='conversion_question',retry_of=gap_receipt['retry_of'],
                source_pcm_sha256=proof['pcm_sha256'],evidence_sha256=gap_digest(proof),
                first_cue=source_picks[0]['start'],**proof['edit']))
            (work/'source_subtitle_repairs.json').write_text(json.dumps(
                dict(source_sha256=source_report['source_sha256'],changes=subtitle_changes),
                ensure_ascii=False,indent=2))
        (work/'source_question_answers.json').write_text(json.dumps(source_picks,ensure_ascii=False,indent=2))
    elif (curated is None and args.split_highlights and not args.target_parts
            and not args.only_selected_parts and os.environ.get('SOURCE_EDITORIAL_FIRST')=='true'):
        from source_selection import select
        if not args.only_reviewed_parts and not os.environ.get('REPAIR_BVID'):
            from video_tail import selection_input,before_platform_card
            cues=before_platform_card(src,cues,source_report,work,editorial.MIN_SECONDS,_ocr)
            cues=selection_input(src,cues,source_report,work,editorial.MIN_SECONDS)
        diagnostics={}
        prefer_complete = bool(automatic_only() and editorial.CONTENT_POLICY=='reference_v1'
            and not args.include_full and not args.only_reviewed_parts and not os.environ.get('REPAIR_BVID')
            and (source_report.get('duration_sec') or 0)>=900)
        source_picks=select(cues,whole_source=True,limit=None,diagnostics=diagnostics,
                            prefer_complete=prefer_complete)
        from keynote_proposals import eligible_duration
        from publishing_experiment import profile as requested_profile, TREATMENT as treatment_profile
        excluded=()
        if (prefer_complete and not source_picks and not queued and not replay
                and args.require_live_video and not args.dry_run and args.speaker=='林园'
                and requested_profile()!=treatment_profile and publication_state
                and eligible_duration(source_report.get('duration_sec'))):
            from alternate_keynote import recover
            source_picks=recover(BASE, cues, source_report, os.environ.get('SOURCE_ORIGIN_URL',''),
                                 publication_state)
            if source_picks:
                diagnostics['aligned_candidates']=len(source_picks)
                print('[同场取景] 按本片原句提出候选，重新核对全部证据',len(source_picks),flush=True)
        if (not queued and source_picks and automatic_only() and editorial.CONTENT_POLICY=='reference_v1'
                and eligible_duration(source_report.get('duration_sec'))
                and not args.only_reviewed_parts and not os.environ.get('REPAIR_BVID')
                and requested_profile()!=treatment_profile):
            excluded=all_published_ranges(cues,source_picks,publication_state)
            if excluded:
                from published_sections import occupied
                from keynote_proposals import remaining_windows
                if not remaining_windows(cues,excluded):
                    sections=tuple(occupied(cues,bounds,publication_state,
                        transcript_ngram_fingerprints,transcript_fingerprints) for bounds in excluded)
                    if sections!=excluded:
                        diagnostics['published_full_candidates']=excluded
                        excluded=sections
        # A targeted archive search only needs continuous events. A second
        # full keynote scan would discard every result and consume the budget.
        if (not only_experiences and not queued and (not source_picks or excluded) and automatic_only() and editorial.CONTENT_POLICY=='reference_v1'
                and eligible_duration(source_report.get('duration_sec'))):
            from source_profile_feasibility import native_scene_unavailable
            if requested_profile()!=treatment_profile or native_scene_unavailable(W,H) is None:
                from keynote_proposals import propose
                def propose_call(prompt,schema,budget):
                    return llm([dict(role='user',content=prompt)],api_key,temperature=0,
                        max_tokens=256,budget_sec=budget,response_schema=schema,read_cache=False)
                propose_call.text_runtime=_text_identity()
                keynote_review=propose(cues,source_report,propose_call,work/'keynote_proposals.json',
                    **({'excluded':excluded} if excluded else {}))
                if excluded:
                    diagnostics['published_original_ranges']=excluded
                    if 'published_full_candidates' in diagnostics:
                        # Fresh proposals must survive complete publisher history
                        # on their own. Never slice, concatenate or auto-approve.
                        keynote_review['picks']=[pick for pick in keynote_review['picks']
                            if not any(pick['start']<=b and pick['end']>=a for a,b in excluded)
                            and not published_transcript_error(cues,[pick],publication_state)]
                # Retain the original duplicate verdict if no replacement exists.
                source_picks=keynote_review['picks'] or source_picks
                diagnostics['keynote_proposal_count']=len(source_picks)
                diagnostics['keynote_proposals_completed']=keynote_review['selection_completed']
        if (not only_experiences and not queued and not source_picks and editorial.CONTENT_POLICY=='reference_v1'
                and os.environ.get('SOURCE_VISUAL_CHAPTERS')=='true'):
            from source_question_cards import propose, discover_topics
            source_picks=propose(src,cues,work/'visual-question-cards',_ocr(),
                source_report.get('source_sha256'),min_seconds=editorial.MIN_SECONDS)
            if not source_picks:
                card_proof=json.loads((work/'visual-question-cards'/'question-cards.json').read_text())
                def topic_call(prompt,schema):
                    return llm([{'role':'user','content':prompt}],api_key,temperature=0,
                        max_tokens=1400,budget_sec=text_budget(240),response_schema=schema)
                source_picks=discover_topics(cues,card_proof['cards'],topic_call,
                    work/'visual-question-cards',source_report.get('source_sha256'),
                    min_seconds=editorial.MIN_SECONDS)
            diagnostics['visual_question_card_candidates']=len(source_picks)
        if (not queued and prefer_complete and source_picks and not keynote_review and not args.dry_run
                and source_report.get('passed') is True and eligible_duration(source_report.get('duration_sec'))):
            from keynote_proposals import complete_gap_candidates
            def read_gap(prompt,schema):
                return llm([dict(role='user',content=prompt)],api_key,temperature=0,
                    max_tokens=256,budget_sec=text_budget(180),response_schema=schema,read_cache=True)
            extra=complete_gap_candidates(cues,source_picks,read_gap,diagnostics)
            source_picks=source_picks+extra
        if queued:
            if not prefer_complete or requested_profile()==treatment_profile:
                raise VisualQualityError('历史补产只允许独立长段常规生产')
            if transcript_retry:
                retry_stock=retry_reader.replacement_view(
                    json.loads((BASE/'.automation'/'source_inventory.json').read_text()),
                    publication_state,args.slug,source_report.get('source_sha256'))
                source_picks,issues=retry_reader.select_bound(cues,source_picks,queued,source_report,
                    os.environ.get('SOURCE_ORIGIN_URL',''),publication_state,
                    retry_stock,time.time())
            else:
                source_picks,issues = exact(cues,queued,source_report.get('source_sha256'),
                    os.environ.get('SOURCE_ORIGIN_URL',''),publication_state,
                    json.loads((BASE/'.automation'/'source_inventory.json').read_text()),
                    time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
            diagnostics['historical_queue_rejected'] = issues
            print('[历史补产]',json.dumps(dict(selected=len(source_picks),rejected=issues),ensure_ascii=False))
        elif prefer_complete and publication_state and not args.dry_run:
            from historical_sections import historical, discover
            origin = os.environ.get('SOURCE_ORIGIN_URL', '')
            source_sha = source_report.get('source_sha256')
            inventory_file = BASE/'.automation'/'source_inventory.json'
            if inventory_file.is_file() and historical(publication_state, origin, args.slug, source_sha):
                extra = discover(cues, source_sha, origin, publication_state,
                    json.loads(inventory_file.read_text()), source_picks,
                    time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
                diagnostics['historical_candidates'] = extra
                source_picks = source_picks + extra
        if (not transcript_retry and source_picks and automatic_only() and not args.include_full
                and not args.only_reviewed_parts and not os.environ.get('REPAIR_BVID')):
            from source_selection import prepare_question_openings
            cues,source_picks=prepare_question_openings(
                cues,source_picks,diagnostics,
                lambda at:quiet_question_cut(src,source_report.get('source_sha256'),at))
        if (os.environ.get('LINYUAN_FIELD_DIALOGUE')=='1' and not queued and not args.include_full
                and not args.only_reviewed_parts and not args.dry_run and args.require_live_video
                and not os.environ.get('REPAIR_BVID') and requested_profile()!=treatment_profile
                and not args.slug.startswith('ly-recut-') and args.speaker=='林园'):
            try:
                from field_dialogue import production_picks
                from publication_history import read
                source_picks=production_picks(src,source_report,cues,source_picks,
                    read(os.environ['PUBLICATION_STATE_PATH']),os.environ['SOURCE_ORIGIN_URL'])
                diagnostics['field_dialogue']=sum(bool(p.get('field_dialogue')) for p in source_picks)
            except (OSError,ValueError,KeyError,TypeError,StopIteration,ImportError) as exc:
                diagnostics['field_dialogue_skip']=type(exc).__name__
        rank_options={}
        if prefer_complete:
            # Use the finite preview budget on complete arguments first.
            # Keep shorter originals available after failed or duplicate takes.
            def seconds(p):
                return cues[p['end']]['end']-cues[p['start']]['start']
            source_picks=sorted(source_picks,key=lambda p:seconds(p)<120)
            n_complete=sum(seconds(p)>=120 for p in source_picks)
            if 0<n_complete<len(source_picks):
                rank_options['prefer_complete']=True
            diagnostics['long_mother_mix']=dict(target=0.60,minimum_seconds=120,
                complete_candidates=n_complete,
                total_candidates=len(source_picks))
        if source_picks and args.require_live_video and not args.dry_run:
            from visual_selection import rank
            source_picks=rank(src,cues,source_picks,work/'visual-selection',
                _download_speaker_reference(args.speaker,work),_local_face_models(),
                _ocr(),verified_ocr_text_boxes,LOCAL_FACE_COSINE_THRESHOLD,
                **rank_options)
        (work/'selection_diagnostics.json').write_text(json.dumps(diagnostics,ensure_ascii=False,indent=2))
        (work/'source_question_answers.json').write_text(json.dumps(source_picks,ensure_ascii=False,indent=2))
    if transcript_retry:
        if not source_picks:
            duplicate=retry_reader.duplicate_result(args.slug,queued,diagnostics.get('historical_queue_rejected'))
            if duplicate:
                from batch_delivery import write_json
                write_json(out/'batch_report.json',duplicate)
                return 2
        retry_reader.verify_result(cues,source_picks,queued)
    elif queued and (not source_picks or any(
            p.get('selection_method')!='historical_argument_v1' for p in source_picks)):
        raise VisualQualityError('历史补产没有通过复核的指定候选，禁止改用其他段落')
    from publishing_experiment import profile, TREATMENT, MIN_MOTHER_SECONDS, choose_stories
    initial_profile=profile()
    camera_replay=next((r['camera_replay'] for r in publication_state.get('dispatched',[])
                        if r.get('slug')==args.slug and 'camera_replay' in r),None)
    story_review={}
    baseline_backup_start=None
    if replay:
        from story_replay import task as replay_task,select_ranges
        if (not automatic_only() or profile()!=TREATMENT or not args.require_live_video
                or not args.split_highlights or not publication_state or not publication_state.get('published')
                or args.speaker!='林园' or args.include_full or queued or curated is not None
                or args.only_selected_parts or args.only_reviewed_parts or args.target_parts
                or args.dry_run or os.environ.get('REPAIR_BVID')):
            raise VisualQualityError('现场故事重试要求完整日常真人生产流程与发布台账')
        row=replay_task(args.slug)
        url=os.environ.get('SOURCE_ORIGIN_URL','')
        from source_selection import select
        proposed=select(cues,whole_source=True,limit=None,diagnostics={},prefer_complete=True)
        selected,issues=select_ranges(row,source_report,url,cues,proposed)
        source_picks,excluded=story_selection_inputs(cues,selected,source_report,url,publication_state)
        story_review=dict(requested_profile=TREATMENT,source_duration_sec=source_report['duration_sec'],
            parent=row['parent'],original_run_id=row['run_id'],requested=row['ranges'],
            candidates=selected,selected=source_picks,excluded_published=excluded,unresolved=issues)
        (work/'story_selection.json').write_text(json.dumps(story_review,ensure_ascii=False,indent=2))
        print('[指定现场故事] 重新核验',len(row['ranges']),'段，通过选题和历史',len(source_picks),
              '段，拦截',issues,excluded,flush=True)
        if not source_picks:raise VisualQualityError('指定故事没有通过原文或历史核验，不替换选段')
    elif profile()==TREATMENT and (source_picks or only_experiences):
        mother_seconds=float(source_report.get('duration_sec') or 0)
        if mother_seconds>=MIN_MOTHER_SECONDS:
            try:
                # Only the story reader sees these extra proposals. Do not
                # change normal backups, reviewed numbering or replay inputs.
                proposals=[]
                extra_stories=[]
                if (not archive_gap and automatic_only() and args.speaker=='林园' and args.require_live_video
                        and args.split_highlights and not args.include_full and not args.target_parts
                        and not args.dry_run and not args.only_reviewed_parts and not args.only_selected_parts
                        and not queued and not os.environ.get('REPAIR_BVID') and publication_state
                        and editorial.CONTENT_POLICY=='reference_v1' and source_report.get('passed') is True):
                    from story_event_proposals import additional
                    try:
                        proposals=additional(cues,source_picks)
                    except (ValueError,KeyError,IndexError,TypeError) as exc:
                        print('[现场故事] 补充检索异常，保留原候选：'+type(exc).__name__,flush=True)
                    if proposals:
                        print(f'[现场故事] 从原片问答以外找回{len(proposals)}组亲历候选，逐条核查',flush=True)
                    if speech_mode and args.slug.startswith('ly-spoken-'):
                        try:
                            extra_stories=spoken_recovery.proposals(cues,proposals+source_picks,
                                work/'selection_diagnostics_speech.json')
                            print('[原声复核] 连续亲历候选',[(p['start'],p['end']) for p in extra_stories],flush=True)
                        except (ValueError,KeyError,TypeError,IndexError,RuntimeError,OSError) as exc:
                            print('[原声复核] 补充回查不可用，保留原选题',type(exc).__name__,flush=True)
                            extra_stories=[]
                candidates=extra_stories if only_experiences else proposals+source_picks+extra_stories
                if camera_replay and camera_replay.get('caption_only') and only_experiences:
                    requested={(s[0],s[1]) for s in camera_replay['shots']}
                    candidates=[p for p in candidates if (p['start'],p['end']) in requested]
                story_candidates,excluded=story_selection_inputs(cues,candidates,source_report,
                    os.environ.get('SOURCE_ORIGIN_URL',''),publication_state or {})
                if archive_gap and (excluded or story_candidates!=source_picks):
                    raise VisualQualityError('指定补选已与发布记录重叠')
                if story_candidates:
                    def story_call(prompt,schema):
                        return llm([{'role':'user','content':prompt}],api_key,temperature=0,
                            max_tokens=1600,budget_sec=text_budget(240),response_schema=schema,
                            read_cache=not (archive_gap and 'correction' in gap_receipt))
                    story_review=choose_stories(cues,story_candidates,story_call,work/'story_selection.json')
                selected_stories=story_review.get('selected',[])
                if (selected_stories and automatic_only() and not args.only_selected_parts
                        and not args.only_reviewed_parts and not args.include_full and not queued
                        and not os.environ.get('REPAIR_BVID')):
                    from story_market_subject import market_event
                    corrected=[market_event(cues,pick) for pick in selected_stories]
                    if corrected!=selected_stories:
                        story_review['before_market_subject_review']=selected_stories
                        story_review['selected']=selected_stories=corrected
                story_review.update(requested_profile=TREATMENT,source_duration_sec=mother_seconds,
                    candidates=story_candidates,excluded_published=excluded)
                (work/'story_selection.json').write_text(json.dumps(story_review,ensure_ascii=False,indent=2))
                if archive_gap:
                    if story_gap_input.completed_skip(story_review,story_candidates,cues):
                        # A model skip is not an infrastructure failure. Emit the
                        # actual verdict before the workflow's runtime fallback.
                        reason='指定补选已完成评审，未发现有充分原话依据的独立故事'
                        failure=dict(slug=args.slug,accepted=0,accepted_finals=[],retryable=False,
                            selection_completed=True,failure_stage='editorial-selection',
                            source_context={**{k:source_report.get(k) for k in
                                ('passed','source_sha256','duration_sec','resolution')},'source_url':gap_url},
                            rejected=[dict(stage='editorial-selection',category='selection',
                                error_type='NoGroundedStory',reason=reason,retryable=False)])
                        (out/'batch_report.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2))
                        raise VisualQualityError(reason)
                    story_gap_input.require_selection(story_review,story_candidates,cues)
                    source_picks=selected_stories
                elif only_experiences:
                    source_picks=selected_stories
                elif selected_stories:
                    if not args.only_selected_parts and not args.only_reviewed_parts:
                        from story_production_backups import plan
                        source_picks,baseline_backup_start=plan(source_picks,selected_stories)
                    else:source_picks=selected_stories
                else:print('[实验选题] 没有有证据的故事/公司案例，保留正常生产，不标成实验片',flush=True)
            except (ValueError,LocalTextUnavailable) as exc:
                story_review['unresolved']=[dict(error=str(exc))]
                (work/'story_selection.json').write_text(json.dumps(story_review,ensure_ascii=False,indent=2))
                if archive_gap:
                    raise VisualQualityError('指定补选未通过独立现场审核，禁止回退') from exc
                print('[实验选题] 未形成有效故事证据，保留正常质量路径：'+str(exc),flush=True)
        else:print('[实验选题] 母片不足20分钟，只能作为常规片，不计入长篇精选实验',flush=True)
    if only_experiences and (profile()!=TREATMENT or not source_picks or source_picks!=story_review.get('selected')):
        raise VisualQualityError('没有新的连续亲历选段通过原文及历史审核，不重试已尝试过的常规稿')
    from close_camera import DAILY as close_camera_daily
    if camera_replay is not None:
        if (not only_experiences or camera_replay.get('source_sha256')!=source_report['source_sha256']
                or spoken_recovery.camera_scope(cues,source_picks)!=camera_replay.get('shots')):
            raise VisualQualityError('取景重试与历史选段、原片或字幕不一致')
        print('[镜头复核] 原片、时间、候选原文与上次失败回执一致',len(source_picks),flush=True)
    # The dispatch digest locks archive cues. Do not run global spelling
    # changes on them. After the independent selection check, allow the
    # ordinary audio corroboration and measured camera fallback on that cut.
    gap_review = (archive_gap and profile()==TREATMENT and source_picks
        and source_picks==story_review.get('selected') and spoken_recovery.enabled(
            publication_state,args.slug,source_report,gap_url))
    if gap_review:
        os.environ['LINYUAN_SPOKEN_VERIFIED']='1'
    if (speech_mode or gap_review) and (close_camera_daily or camera_replay):
        source_report={**source_report,'measure_close_up':True}
    if archive_gap and (profile()!=TREATMENT or not source_picks or source_picks!=story_review.get('selected')):
        raise VisualQualityError('指定补选缺少有效现场选题，禁止回退')
    if profile()==TREATMENT and not any(p.get('story_selection') for p in source_picks):
        # A requested experiment that found no eligible example must use the
        # baseline writer too, not leak experimental copy into the controls.
        os.environ['LINYUAN_EDITORIAL_PROFILE']='baseline'
    if curated is not None:
        chunks=[(a,b) for a,b,_ in curated]
        print(f'[编辑选段] 已核对来源的连续完整观点：{len(chunks)}条；逐条重新质检')
    elif source_picks:
        # Plan on the source before mechanical chunking or model deduplication.
        # Publication-history and actual accepted-range dedup still run below.
        chunks=[(p['start'],p['end']) for p in source_picks]
    elif args.target_parts:
        if args.target_parts != 13:
            sys.exit("当前对标模式只支持已核验的 13 条结构")
        chunks = _chunk_by_duration_profile(cues, COMPETITOR_13_DURATION_PROFILE)
    else:
        chunks = _chunk_by_time(cues)
        # 去重：先字符级（逐字重复兜底），再 LLM 观点去重（语义重复）
        chunks = _dedup_chunks_char(chunks, cues)
        if os.environ.get('SOURCE_EDITORIAL_FIRST')!='true':
            chunks = _dedup_chunks_by_llm(chunks, cues, api_key, work)
        # Give the editor context across mechanical chunk boundaries. Final
        # outputs are still individual continuous arguments and content-deduped.
        expanded=[]
        for a,b in chunks:
            left,right=a,b
            while left>0 and cues[a]['start']-cues[left-1]['start']<=60:
                left-=1
            while right+1<len(cues) and cues[right+1]['end']-cues[b]['end']<=60:
                right+=1
            expanded.append((left,right))
        chunks=expanded
    if args.dry_run:
        # dry-run 只看金句，不切分
        p = source_picks or pick_highlights(cues, args.speaker, api_key, work)
        for pp in p:
            print(f"\n── {pp['reason']} ──")
            for i in range(pp["start"], pp["end"] + 1):
                print(f"  {cues[i]['text']}")
        return 0

    # 一个时间块可能含多个独立金句。逐条生产时先保留模型选出的完整范围，
    # 后续每个范围单独进入画面/字幕门禁和隔离目录；坏片不会拖死同块好片。
    selection_failures = ([dict(stage='editorial-service',part=0,error_type='KeynoteProposalIncomplete',
        reason='长演讲候选推理尚未完成；保留原始转写及实际响应，不判为全源无可用片段',retryable=True)]
        if keynote_review.get('unresolved') else [])
    work_items = curated if curated is not None else [(a, b, None) for a, b in chunks]
    if source_picks:
        work_items=[(p['start'],p['end'],[{**p,'start':0,'end':p['end']-p['start']}]) for p in source_picks]
        print(f'[原文选段] 保留{len(source_picks)}组连续原文，跳过模型选段及话题拆分',flush=True)
    if curated is None and args.split_highlights and not args.target_parts and not source_picks:
        work_items = []
        for block_no, (a, b) in enumerate(chunks, 1):
            block_cues = cues[a:b + 1]
            try:
                picks = pick_highlights(
                    block_cues, args.speaker, api_key, work,
                    suffix=f"_block_{block_no}", target_sec=TARGET_SEC,
                    allow_empty=True)
            except LocalTextUnavailable as exc:
                selection_failures.append(dict(stage='editorial-selection' if isinstance(exc,SelectionIncomplete)
                    else 'editorial-service',part=block_no,
                    reason=str(exc),error_type=type(exc).__name__,retryable=True))
                print(f'[完整观点] 运行故障，保留第{block_no}块原始转写：{exc}',flush=True)
                continue
            if not picks:
                structural=os.environ.get('SOURCE_EDITORIAL_FIRST')=='true'
                selection_failures.append(dict(stage='editorial-selection', part=block_no,
                    reason=(f'原文中未找到满足{editorial.MIN_SECONDS:g}秒且起止边界明确的连续候选；需核对边界或换源，重复模型请求无助于恢复'
                            if structural else f'本轮选段没有返回通过{editorial.MIN_SECONDS:g}秒和连续上下文检查的候选'),
                    error_type='NoStructuralCandidate' if structural else 'NoEligibleArgument', retryable=False))
            for pick in picks:
                lo, hi = int(pick["start"]), int(pick["end"])
                if 0 <= lo <= hi < len(block_cues):
                    whole = {**pick, "start": 0, "end": hi - lo}
                    work_items.append((a + lo, a + hi, [whole]))

    # 默认所有日常片遵循同一个2～3分钟完整观点目标；不按字幕数量强行拉长某条。
    mid_idx = None

    from batch_delivery import quarantine_part, write_json, organize_interview_series
    retry_parts=None
    if args.only_reviewed_parts:
        if curated is None or not re.fullmatch(r'[1-9][0-9]*(,[1-9][0-9]*)*',args.only_reviewed_parts):
            raise ValueError('按条补产仅接受已核对选段的正整数编号')
        retry_parts={int(n) for n in args.only_reviewed_parts.split(',')}
        if not retry_parts.issubset(set(range(1,len(work_items)+1))):
            raise ValueError('补产编号不在已核对选段中')
    if args.only_selected_parts:
        if args.only_reviewed_parts:
            raise ValueError('不能同时指定人工核对与自动选段编号')
        retry_parts=selected_part_numbers(args.only_selected_parts,work_items)
    metas, rejected = [], list(selection_failures)
    part_attempts = []
    # Persist complete metadata as soon as a part passes all checks. A later bad
    # part cannot erase earlier successes; diagnostics stay outside delivery.
    def checkpoint(complete=False):
        from publishing_experiment import production_result, SELECTION_REVISION
        experiment_result=production_result(requested_editorial_profile,metas,story_review)
        experiment_result['retryable_selection']|=bool(keynote_review.get('unresolved'))
        write_json(out/'experiment_production.json',experiment_result)
        story_family=(__import__('publishing_experiment').family_metadata(
            source_report.get('source_sha256'),float(source_report.get('duration_sec') or 0))
            if profile()==TREATMENT and any(m.get('editorial_profile')==TREATMENT for m in metas) else None)
        rows = [{"slug": args.slug, "source": str(src), "speaker": args.speaker,
                 "occasion": args.occasion, **m,
                 **({'cover_proof': {**m['cover_proof'], 'automatic_cover_policy': 2026121201}}
                    if m.get('cover_proof') and os.environ.get('COVER_STYLE','auto')=='auto' else {}),
                 **({'long_story_family':story_family} if story_family else {}),
                 **({'source_context': source_context} if source_context else {}),
                 "quality_gate_version": QUALITY_GATE_VERSION,
                 "automatic_only": automatic_only(),
                 **(dict(requested_editorial_profile=TREATMENT,experiment_selection_revision=SELECTION_REVISION)
                    if requested_editorial_profile==TREATMENT else {}),
                 "source_sha256": source_report.get('source_sha256'),
                 "mother_source_resolution": source_report.get('resolution'),
                 "source_platform": platform,
                 "watermark_cropped": bool(m.get("watermark_removed")),
                 "watermark_verified": bool(m.get("watermark_verified")),
                 "visual_identity": visual_report,
                 "subtitles_burned": True, "has_existing_subtitles": False,
                 "raw_has_existing_subtitles": bool(source_report.get("raw_has_existing_subtitles") or m.get("native_cleanup_proof")),
                 "clean_filter_verified": bool(source_report.get("clean_filter_verified")),
                 "vertical": m["resolution"]["height"] > m["resolution"]["width"],
                 "asr_model": ASR_BACKEND,
                 **_clip_text_metadata(m),
                 "generated_at": datetime.now().isoformat(timespec="seconds")}
                for m in metas]
        rows, series = organize_interview_series(rows,
            source_duration=float(source_report.get('duration_sec') or cues[-1]['end']),
            complete=complete,
            selective_retry=retry_parts is not None)
        if series:
            write_json(out / 'interview_series.json', series)
        if rows:
            write_json(out / "meta.json", rows[0] if len(rows) == 1 else rows)
        live = sum(m.get("render_mode") != "audio_card" for m in metas)
        write_json(out / "batch_report.json", {
            "slug": args.slug, "accepted": len(metas), "rejected": rejected,
            "source_context": {**{k:source_report.get(k) for k in (
                'passed','source_sha256','duration_sec','resolution')},
                'source_url':os.environ.get('SOURCE_ORIGIN_URL','')},
            "part_attempts": part_attempts,
            "retryable_parts": [r['part'] for r in rejected if r.get('retryable')
                                and r.get('stage') == 'part-quality'],
            "accepted_finals": [m["final"] for m in metas],
            "live_video": live, "audio_card": len(metas) - live,
            "live_ratio": live / len(metas) if metas else 0,
            "retryable": not metas and (any(r.get('retryable') for r in rejected)
                                        or experiment_result['retryable_selection']),
            "selection_completed": (not any(r.get('retryable') for r in selection_failures)
                                    and not experiment_result['retryable_selection']),
            "experiment_production":experiment_result,
            "quality_gate_version": QUALITY_GATE_VERSION})

    # New model-proposed keynote ranges previously yielded no candidates.
    # Stop after two actual accepted deliveries so another mother can fill the
    # other daily slots; failed proposals never consume this acceptance limit.
    # Explicit preview/recovery limits and all ordinary source plans remain.
    output_limit=args.max_outputs or (2 if keynote_review.get('picks') else 0)
    verified_stock_ranges=()
    inventory_path=BASE/'.automation'/'source_inventory.json'
    if publication_state and not os.environ.get('REPAIR_BVID') and inventory_path.is_file():
        verified_stock_ranges=editorial.verified_stock_ranges(
            json.loads(inventory_path.read_text()),source_report.get('source_sha256'),
            args.slug,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
    from exhausted_stories import exhausted_ranges
    turn_cues={}
    # Automatic, non-curated interview answers only. Never rewrite a story,
    # an explicit repair or a manually requested part. At most two bounded turn
    # recoveries per mother, with normal per-part verification.
    answer_route=(not camera_replay and automatic_only() and (not queued or transcript_retry)
        and not replay and args.speaker=='林园' and args.require_live_video
        and args.split_highlights and not args.include_full and not args.target_parts
        and not args.dry_run and not os.environ.get('REPAIR_BVID')
        and retry_parts is None and curated is None and bool(source_picks)
        and editorial.CONTENT_POLICY=='reference_v1' and source_report.get('passed') is True
        and publication_state and publication_state.get('published') and inventory_path.is_file())
    condition_checked=age_checked=False
    readback_parts=set()
    corner_attempted=readback_attempted=readback_accepted=False
    answer_retries=0
    # Only collect measured failures here. Explore them after the existing
    # story, normal and backup queues have all failed, without shifting ids.
    failed_story_frames=[]
    cutaway_reviews={}
    disputed_story_tails=[]
    disputed_turns=[]
    rejected_answers={}
    story_answer_parts=set()
    intro_attempted=False
    initial_work_count=len(work_items)
    for ci, (a, b, preselected_picks) in enumerate(work_items):
        if readback_accepted and ci in readback_parts:
            continue
        if ci in story_answer_parts and metas:
            break
        baseline_backup=(baseline_backup_start is not None and ci>=baseline_backup_start
                         and ci not in story_answer_parts)
        # Story candidates keep priority. Only a mother with ZERO accepted
        # outputs tries its original normal candidates, stopping after one
        # baseline acceptance. Requested T and actual C remain separate.
        if baseline_backup and metas:
            break
        # Keep backup complete answers after a picture failure. The old six
        # text picks could exhaust a mother despite later usable answers.
        if source_picks and len(metas)>=6:
            break
        if retry_parts is not None and ci+1 not in retry_parts:
            continue
        suffix = "" if len(work_items) == 1 else f"_{ci + 1}"
        seg_cues = turn_cues.get(ci,cues[a:b + 1])
        target_sec = (COMPETITOR_13_DURATION_PROFILE[ci]
                      if args.target_parts else
                      (TARGET_SEC_MID if ci == mid_idx else TARGET_SEC))
        if ci == mid_idx:
            print(f"[中视频] 第{ci+1}段做成 {TARGET_SEC_MID//60} 分钟话题片")
        standard_answer=(answer_route and not baseline_backup and profile()!=TREATMENT
            and ci not in turn_cues and len(preselected_picks or [])==1
            and preselected_picks[0].get('selection_method')=='source_question_answer_v2'
            and not preselected_picks[0].get('story_selection') and not preselected_picks[0].get('field_dialogue'))
        part_started = time.monotonic()
        try:
            if standard_answer and not age_checked:
                from answer_condition import age_candidate,age_repair,read_audio
                try:
                    age=age_candidate(cues,a,b)
                    if age:
                        age_checked=True
                        proof=read_audio(src,age[2],age[3],work)
                        correction=age_repair(cues,age,proof) if proof else None
                        if correction:
                            cues,note=correction
                            seg_cues=cues[a:b+1]
                            subtitle_changes.append(dict(kind='age_readback',**note))
                            write_json(work/'source_subtitle_repairs.json',
                                dict(source_sha256=source_report['source_sha256'],changes=subtitle_changes))
                            print('[原声校对] 四次复听一致，按原语音重审年龄',note['cue_start'],flush=True)
                except (KeyError,TypeError,IndexError,OSError,ImportError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
                    print('[原声校对] 无一致年龄证据',type(exc).__name__,flush=True)
            if standard_answer and not condition_checked:
                from answer_condition import candidate as possible_condition, recover as recover_condition
                try:
                    if possible_condition(cues,a,b):
                        condition_checked=True
                        result=recover_condition(src,cues,a,b,work)
                        if result:
                            revised,note=result
                            from historical_sections import discovery_state,fresh,fingerprint
                            inv=json.loads(inventory_path.read_text())
                            if not 0<=time.time()-inv.get('updated_at',0)<10800:
                                raise ValueError('待发库存已过期')
                            ledger=discovery_state(publication_state,inv,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
                            if fresh(revised,dict(start=a,end=b+1),source_report['source_sha256'],
                                     os.environ['SOURCE_ORIGIN_URL'],ledger,(),fingerprint):
                                subtitle_changes.append(dict(kind='time_condition',**note))
                                write_json(work/'source_subtitle_repairs.json',
                                    dict(source_sha256=source_report['source_sha256'],changes=subtitle_changes))
                                seg_cues=revised[a:b+2]
                                preselected_picks=[dict(preselected_picks[0],end=len(seg_cues)-1)]
                                standard_answer=False
                                print('[原声条件] 补回问答后连续的时间限定，重新完整核验',note['cue_start'],flush=True)
                except (KeyError,TypeError,IndexError,OSError,ImportError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
                    print('[原声条件] 无有效复听证据',type(exc).__name__,flush=True)
            if preselected_picks and publication_state:
                segments=[dict(start=seg_cues[p['start']]['start'],end=seg_cues[p['end']]['end'])
                          for p in preselected_picks]
                candidate_meta=dict(source_sha256=source_report.get('source_sha256'),segments=segments)
                history=publication_state
                if profile()==TREATMENT and all(p.get('story_selection') for p in preselected_picks):
                    from publishing_experiment import family_metadata, comparison_state
                    candidate_meta.update(editorial_profile=TREATMENT,long_story_family=family_metadata(
                        source_report.get('source_sha256'),float(source_report.get('duration_sec') or 0)))
                    history=comparison_state(candidate_meta,history,preflight=True)
                reuse_error=editorial.source_reuse_error(
                    candidate_meta,os.environ.get('SOURCE_ORIGIN_URL',''),history)
                if reuse_error:
                    raise VisualQualityError(reuse_error)
                # A different page or raw video SHA can carry the same speech.
                # Reuse the unchanged final publisher text rule BEFORE tracking,
                # independent audit and title generation. Full interviews use
                # their existing separate path, not this short-candidate gate.
                text_duplicate=published_transcript_error(seg_cues,preselected_picks,history)
                if text_duplicate:raise VisualQualityError(text_duplicate)
            # Context expansion can propose overlapping candidates; retain the
            # first accepted complete argument, never duplicate the same speech.
            if preselected_picks:
                ranges=[(seg_cues[p['start']]['start'],seg_cues[p['end']]['end']) for p in preselected_picks]
                if any(min(hi,s['end'])-max(lo,s['start'])>.3
                       for lo,hi in ranges for old in metas for s in old.get('segments',[])):
                    raise VisualQualityError('与本批已通过的完整观点时间段重叠，跳过重复选段')
            from story_production_backups import writer_profile, rejection_key
            if baseline_backup and rejected_answers and len(preselected_picks or [])==1:
                prior=rejected_answers.get(rejection_key(source_report['source_sha256'],seg_cues,preselected_picks[0]))
                if prior:
                    # Record the original hard rejection in the existing slot.
                    # Other pictures, writer failures and changed text still run.
                    repeated=VisualQualityError(prior['reason'])
                    repeated.same_review_part=prior['part']
                    raise repeated
            with writer_profile(baseline_backup):
                m = produce_part_with_budget(src, work, out, seg_cues, args.speaker, args.occasion,
                                 api_key, existing_subtitles, W, H, suffix,
                                 pick_cache_suffix=suffix, target_sec=target_sec,
                                 allow_empty=(len(chunks) > 1 and not args.target_parts),
                                 visual_report=visual_report,
                                 source_report=source_report,
                                 require_live_video=args.require_live_video,
                                 prefer_live_video=args.prefer_live_video and not (preselected_picks
                                     and all(p.get('stock_original_mode')=='audio_card' for p in preselected_picks)),
                                 existing_titles=[x["title"] for x in metas],
                                 preselected_picks=preselected_picks,
                                 verified_stock_ranges=verified_stock_ranges)
                if archive_gap and m is not None:
                    from publishing_experiment import proof_error
                    if proof_error(m):
                        raise VisualQualityError('指定补选没有通过现场成片证据审核')
        except (VisualQualityError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
            # LLM/part time budgets are local to one candidate.  They must not
            # abort the remaining candidates from the same mother video.
            service_timeout = isinstance(e, RuntimeError) and (
                '时间预算' in str(e) or 'LLM 调用' in str(e))
            failure = {"stage": "part-quality", "reason": str(e), "part": ci + 1,
                       "error_type": type(e).__name__,
                       "retryable":isinstance(e,EditorialReviewUnavailable) or service_timeout}
            from production_diagnostics import failure_category
            failure['category'] = failure_category(e)
            if hasattr(e,'same_review_part'):
                failure['same_review_part']=e.same_review_part
            if hasattr(e,'source_gap'):
                failure['source_gap']=e.source_gap
            if failure['category']=='framing' and hasattr(e,'frame_obstruction'):
                measured=e.frame_obstruction
                failure['frame_obstruction']=measured
                failure['reason']=(f"整段取景预检：源 {measured['source_time']:.2f}s，"
                                   +measured['reason'])
            if (failure['category'] == 'framing' and not baseline_backup and not queued
                    and automatic_only() and profile() == TREATMENT and args.require_live_video
                    and args.speaker == '林园' and len(preselected_picks or []) == 1
                    and preselected_picks[0].get('story_selection') and not args.dry_run
                    and publication_state and publication_state.get('published')):
                try:
                    from same_event import recovery_hint
                    origin = os.environ.get('SOURCE_ORIGIN_URL', '')
                    title = next((r['title'] for r in reversed(publication_state.get('dispatched') or [])
                                  if r.get('slug') == args.slug and r.get('source_url') == origin
                                  and r.get('title')), args.occasion)
                    seeds = json.loads((BASE/'bilibili_seeds.json').read_text())['seeds']
                    hint = recovery_hint(title, source_report, origin, seg_cues, preselected_picks[0], seeds)
                    if hint:
                        failure['recording_search'] = hint
                except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                    print('[同场取景] 未能生成备选线索', type(exc).__name__, flush=True)
            part_attempts.append(dict(part=ci+1, outcome='rejected',
                elapsed_seconds=round(time.monotonic()-part_started, 3),
                category=failure['category'], retryable=failure['retryable']))
            print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
            quarantine_part(out, suffix)
            rejected.append(failure)
            checkpoint()
            # Append at most one retry. Preserve every original candidate's
            # priority, part number, and whole-question review.
            if (answer_route and not intro_attempted and ci not in turn_cues
                    and (baseline_backup or profile()!=TREATMENT)
                    and len(preselected_picks or [])==1 and (not metas or transcript_retry)
                    and (not output_limit or len(metas)<output_limit)
                    and str(e).startswith(('成片动态窗口目标人物不足5/6帧：','独立文案重试未获有效结果'))):
                from interview_opening import recover as recover_opening
                try:
                    compressed=recover_opening(cues,a,b,preselected_picks[0],source_report['source_sha256'],
                        os.environ.get('SOURCE_ORIGIN_URL',''),publication_state,
                        json.loads(inventory_path.read_text()),time.time(),
                        lambda at:quiet_question_cut(src,source_report['source_sha256'],at))
                    if compressed:
                        x,retained,pick=compressed
                        write_json(work/f'interview_opening_{ci+1}.json',dict(
                            source_sha256=source_report['source_sha256'],original=[a,b],
                            interval=[x,b],proposal=pick,final_quality_approved=False))
                        intro_attempted=True
                        turn_cues[len(work_items)]=retained
                        work_items.append((x,b,[pick]))
                        print('[访谈复核] 保留完整提问与回答，从原声停顿重试',flush=True)
                except (ValueError,KeyError,TypeError,IndexError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
                    print('[访谈复核] 无法确认提问边界',type(exc).__name__,flush=True)
            # One nested complete turn per mother, only after an actual
            # negative ASR audit or measured framing conflict. The next
            # iteration runs publication, batch, cover and media checks anew.
            issues=getattr(e,'story_asr_issues',None)
            # Only after full-answer failure. Re-test a self-contained turn
            # within the same original segment through every production gate.
            unit_only=str(e).startswith(('完整观点验收未通过：','ASR中的完整嘉宾称呼与目标姓名不一致',
                                         '固定分屏第','固定分屏仍有未核验人物','单人取景可能裁切林园'))
            if (standard_answer and answer_retries<2 and (not output_limit or len(metas)<output_limit)
                    and (unit_only or issues or str(e)=='该镜头未核实林园，不能切换到其他人')):
                answer_retries+=1
                from answer_prefix import recover as recover_answer
                def check_prefix(prompt,schema):
                    return llm([dict(role='user',content=prompt)],api_key,temperature=0,
                               max_tokens=1200,budget_sec=text_budget(360),response_schema=schema)
                try:
                    shorter=recover_answer(cues,a,b,preselected_picks[0],issues,
                        source_report.get('source_sha256'),os.environ.get('SOURCE_ORIGIN_URL',''),
                        publication_state,retry_stock if transcript_retry else json.loads(inventory_path.read_text()),
                        time.time(),check_prefix,unit_only=unit_only,
                        picture_limit=getattr(e,'guest_end_limit',None))
                except (ValueError,TypeError,KeyError,IndexError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
                    print('[问答复核] 无法核实边界，保留原判',type(exc).__name__,flush=True)
                    shorter=None
                if shorter:
                    offset=shorter['start']
                    retained=seg_cues[offset:shorter['end']+1]
                    interval=[retained[0]['start'],retained[-1]['end']]
                    write_json(work/f'answer_prefix_{ci+1}.json',dict(
                        original=[seg_cues[0]['start'],seg_cues[-1]['end']],
                        original_text_sha256=hashlib.sha256(''.join(c['text'] for c in seg_cues).encode()).hexdigest(),
                        source_sha256=source_report['source_sha256'],issues=issues,
                        proposal=shorter,interval=interval,final_quality_approved=False))
                    turn_cues[ci+1]=retained
                    local_pick=dict(shorter,start=0,end=len(retained)-1)
                    work_items.insert(ci+1,(a+offset,a+shorter['end'],[local_pick]))
                    initial_work_count+=1
                    print('[问答复核] 重新核验完整前一问答',interval,flush=True)
                    continue
            from story_turn import framing_failure
            blocked_at=framing_failure(str(e))
            if (answer_route and not queued and not baseline_backup and profile()==TREATMENT
                    and not metas and not selection_failures and not failure['retryable']
                    and ci not in turn_cues and ci not in story_answer_parts
                    and story_review.get('selection_completed') is True
                    and len(preselected_picks or [])==1 and b-a+1==len(seg_cues)
                    and preselected_picks[0].get('story_selection')):
                from story_answer_retry import picture_blocked
                root_pick=dict(preselected_picks[0],start=a,end=b)
                record=getattr(e,'story_readback_record',None)
                if (root_pick in story_review.get('selected',[]) and record
                        and str(e).startswith(('原话存在影响观点的识别歧义','完整观点验收未通过：'))):
                    from story_clean_turn import disputed
                    try:
                        quotes=disputed(cues,root_pick,record,source_report['source_sha256'])
                        if quotes:
                            key=rejection_key(source_report['source_sha256'],seg_cues,preselected_picks[0])
                            rejected_answers[key]=failure
                            disputed_turns.append((root_pick,quotes))
                    except (ValueError,TypeError,KeyError,IndexError,AttributeError):
                        pass
                if (root_pick in story_review.get('selected',[])
                        and picture_blocked(e,seg_cues[0]['start'],seg_cues[-1]['end'])):
                    failed_story_frames.append(root_pick)
                    if str(e)=='该镜头未核实林园，不能切换到其他人':
                        try:
                            cutaway_reviews[(a,b)]=json.loads((work/f'editorial_review{suffix}.json').read_text())
                        except (ValueError,OSError):
                            pass
                elif (root_pick in story_review.get('selected',[]) and issues
                        and getattr(e,'disputed_tail_checked',False)):
                    disputed_story_tails.append((root_pick,getattr(e,'audio_objection',None),issues))
            if ((issues or blocked_at is not None) and not turn_cues and ci not in story_answer_parts
                    and not baseline_backup and not queued
                    and editorial.CONTENT_POLICY=='reference_v1'
                    and automatic_only() and profile()==TREATMENT and args.require_live_video
                    and args.split_highlights and args.speaker=='林园' and not args.include_full
                    and not args.target_parts and retry_parts is None and curated is None
                    and not args.dry_run and not os.environ.get('REPAIR_BVID')
                    and publication_state and publication_state.get('published')
                    and source_report.get('passed') is True and inventory_path.is_file()
                    and len(preselected_picks or [])==1 and preselected_picks[0].get('story_selection')):
                from story_turn import recover,before_cutaway
                try:
                    turn=(recover(seg_cues,preselected_picks[0],issues) if issues else
                          before_cutaway(seg_cues,preselected_picks[0],blocked_at))
                except (TypeError,ValueError,KeyError,IndexError) as problem:
                    print('[完整问答] 无法核实新边界',type(problem).__name__,flush=True)
                    turn=None
                updated=None
                if issues:
                    from story_readback import review as readback
                    retained,pick=turn or (seg_cues,preselected_picks[0])
                    try:
                        if LOCAL_LLM_MODEL == text_runtime.QWEN4_MODEL:
                            release_local_text_weights_for_asr('story_readback')
                        updated=readback(src,retained,pick,work,issues=None if turn else issues)
                    except (OSError,ImportError,ValueError,RuntimeError,TypeError,KeyError,IndexError,subprocess.SubprocessError) as exc:
                        print('[原声校对] 无补充证据，不修改文字',type(exc).__name__,flush=True)
                    if updated:turn=updated[:2]
                if turn:
                    retained,pick=turn
                    interval=(retained[0]['start'],retained[-1]['end'])
                    if not editorial.verified_stock_duplicate([interval],verified_stock_ranges):
                        if updated:
                            retained,pick,note=updated
                            source_report=dict(source_report,timed_readbacks=[
                                *source_report.get('timed_readbacks',[]),note])
                            subtitle_changes.append(dict(kind='year_modifier',**note))
                            write_json(work/'source_subtitle_repairs.json',
                                dict(source_sha256=source_report['source_sha256'],changes=subtitle_changes))
                            print('[原声校对] 两套识别器四次一致，补回漏字并重新审核',note['cue_start'],flush=True)
                        turn_cues[ci+1]=retained
                        work_items.insert(ci+1,(a,b,[dict(pick,recovered_story_turn=True)]))
                        if baseline_backup_start is not None:baseline_backup_start+=1
                        initial_work_count+=1
                        write_json(work/'story_turn.json',dict(original=[seg_cues[0]['start'],seg_cues[-1]['end']],
                            interval=interval,proposal=pick,issues=issues,blocked_at=blocked_at,final_quality_approved=False))
                        print('[完整问答] 保留原事件和细节，重新独立核验',interval,flush=True)
                        continue
            # No exception to the original checks. Enqueue a bounded set of
            # independent proposals, with new part ids and fresh text proofs.
            # A tracking change can expose an embedded corner image. Only the
            # last failed rescue may nominate a new cut, never a successful one.
            corner=getattr(e,'corner_change',None)
            retry_corner=(corner and not corner_attempted and ci in readback_parts
                and ci==max(readback_parts) and seg_cues==cues[a:b+1] and not readback_accepted)
            if ((retry_corner or (issues and ci not in turn_cues and not readback_attempted))
                    and answer_route and not queued and not baseline_backup and profile()!=TREATMENT
                    and len(preselected_picks or [])==1 and b-a+1==len(seg_cues)
                    and preselected_picks[0]['start']==0 and preselected_picks[0]['end']==b-a
                    and not preselected_picks[0].get('field_dialogue')
                    and not preselected_picks[0].get('story_selection')
                    and (not output_limit or len(metas)<output_limit)):
                from continuous_rescue import propose
                from historical_sections import discovery_state,fresh,fingerprint
                try:
                    inventory=json.loads(inventory_path.read_text())
                    if not 0<=time.time()-inventory['updated_at']<10800:
                        raise ValueError('待发库存已过期')
                    ledger=discovery_state(publication_state,inventory,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
                    if retry_corner:
                        from continuous_rescue import corner_sentence
                        q=corner_sentence(cues,a,b,corner['time'])
                        if not q:raise ValueError('无法定位画面变化对应的原句')
                        issues=[dict(quote=q,reason='取景变化导致角落图案进入画面',physical_evidence=corner)]
                    quotes=[x['quote'] for x in issues]
                    proposals=[]
                    changed=getattr(e,'revised_subtitles',None)
                    if changed:
                        revised,changes=changed
                        proposals.append((a,b,revised,dict(preselected_picks[0]),changes))
                    alternatives=propose(cues,dict(start=a,end=b),quotes)
                    if not retry_corner and not alternatives and (a or b<len(cues)-1):
                        alternatives=propose(cues,dict(start=0,end=len(cues)-1),quotes)
                    for pick in alternatives:
                        lo,hi=pick['start'],pick['end']
                        if retry_corner:
                            pick=dict(pick,reason='避开取景变化所在整句，重新跟踪并核验连续原话')
                        proposals.append((lo,hi,cues[lo:hi+1],dict(pick,start=0,end=hi-lo),[]))
                    retry=[]
                    for lo,hi,retained,local,edits in proposals:
                        if not fresh(retained,local,source_report['source_sha256'],
                                os.environ['SOURCE_ORIGIN_URL'],ledger,(),fingerprint):
                            continue
                        interval=(retained[0]['start'],retained[-1]['end'])
                        if editorial.verified_stock_duplicate([interval],verified_stock_ranges):
                            continue
                        if not edits and any(lo==x and hi==y for x,y,_ in work_items):
                            continue
                        retry.append((lo,hi,retained,local,edits))
                    if retry:
                        if retry_corner:
                            corner_attempted=True
                            retry=retry[:1]
                            print('[角落复核] 仅提议一次独立取景，完整核对原话与画面',corner['time'],flush=True)
                        readback_attempted=True
                        write_json(work/f'asr_recheck_candidates_{ci+1}.json',dict(
                            source_sha256=source_report['source_sha256'],original=[a,b],issues=issues,
                            candidates=[dict(start=x,end=y,corrections=z,
                                selection='other_topic' if y<a or x>b else 'same_range' if (x,y)==(a,b) else 'reselected')
                                for x,y,_,_,z in retry],
                            final_quality_approved=False))
                        for index,(lo,hi,retained,local,edits) in enumerate(retry,ci+1):
                            if hi<a or lo>b:
                                print('[原声复核] 同母片另选新题，独立核验',lo,hi,flush=True)
                            turn_cues[index]=retained
                            readback_parts.add(index)
                            work_items.insert(index,(lo,hi,[local]))
                            initial_work_count+=1
                        print('[原声复核] 追加独立候选，首条完整通过后停止补救',len(retry),flush=True)
                        continue
                except (OSError,ValueError,TypeError,IndexError,KeyError) as problem:
                    print('[原声复核] 无法核实替代区间',type(problem).__name__,flush=True)

            exhausted=()
            if (not camera_replay and not archive_gap and not replay and not queued and ci+1==initial_work_count and source_picks and not metas and not selection_failures
                    and automatic_only() and editorial.CONTENT_POLICY=='reference_v1'
                    and not retry_parts and not args.include_full and not os.environ.get('REPAIR_BVID')
                    and args.require_live_video
                    and (ordinary_retry_ready(requested_editorial_profile,initial_profile,profile(),
                                             story_review,source_picks,baseline_backup_start)
                         or (exhausted:=exhausted_ranges(cues,source_picks,rejected,baseline_backup_start,
                              story_review,requested_editorial_profile,initial_profile,profile())))
                    and eligible_duration(source_report.get('duration_sec'))):
                from keynote_proposals import failed_picture_ranges,failed_audit_ranges,propose
                audit_ranges=() if exhausted else failed_audit_ranges(cues,source_picks,rejected)
                removed=exhausted or audit_ranges or failed_picture_ranges(cues,source_picks,rejected)
                if not removed:
                    from keynote_proposals import disjoint_retry_ranges
                    removed=disjoint_retry_ranges(cues,source_picks,rejected)
                if removed:
                    def read_again(prompt,schema,budget):
                        return llm([dict(role='user',content=prompt)],api_key,temperature=0,
                            max_tokens=256,budget_sec=budget,response_schema=schema,read_cache=False)
                    kind='audit' if audit_ranges else 'picture'
                    picture_samples=[]
                    if not audit_ranges and 60<=source_report['duration_sec']<=5400:
                        from source_picture_windows import try_sample
                        from keynote_proposals import remaining_windows
                        try:
                            picture_samples=try_sample(src,_download_speaker_reference(args.speaker,work),
                                _local_face_models(),LOCAL_FACE_COSINE_THRESHOLD,source_report['duration_sec'],
                                mark_probe=lambda offset,length:selected_segment_exclusions(
                                    src,offset,length,work/'retry-preview-marks',
                                    source_report.get('detected_corner_logos') or ()),
                                cues=cues,groups=remaining_windows(cues,removed) if source_report['duration_sec']>810 else ())
                        except (ValueError,RuntimeError,OSError,VisualQualityError):
                            picture_samples=[]
                    read_again.text_runtime=_text_identity()
                    retry=propose(cues,source_report,read_again,work/f'selection_diagnostics_{kind}.json',
                                  budget_sec=360,excluded=removed,picture_retry=not audit_ranges,
                                  audit_retry=bool(audit_ranges),picture_samples=picture_samples)
                    if retry['unresolved']:
                        keynote_review.setdefault('unresolved',[]).extend(retry['unresolved'])
                    # Only one additional delivery, and never recurse through
                    # these backups. Each runs the ordinary part checks above.
                    output_limit=1
                    from keynote_proposals import distinct_picture_backups
                    from visual_selection import rank as rank_backups
                    backups=retry['picks']
                    preview=work/'visual-selection-backup'
                    if len(backups)>2:
                        backups=rank_backups(src,cues,backups,preview,
                            _download_speaker_reference(args.speaker,work),_local_face_models(),
                            _ocr(),verified_ocr_text_boxes,LOCAL_FACE_COSINE_THRESHOLD,
                            sample_budget=24,seconds_budget=45)
                    hinted=(retry.get('picture_preview') or {}).get('reader_picks') or []
                    preferred=[p for p in backups if [p['start'],p['end']] in hinted]
                    ordinary=[p for p in backups if [p['start'],p['end']] not in hinted]
                    attempts=preferred[:1]+distinct_picture_backups(ordinary)
                    if len(attempts)<2:attempts=distinct_picture_backups(preferred+ordinary)
                    audit=dict(ranges=[[p['start'],p['end']] for p in attempts],
                               final_quality_approved=False)
                    if exhausted:
                        audit['excluded_after_story_and_baseline']=exhausted
                    if (preview/'visual-selection.json').is_file() and len(backups)>2:
                        audit['preview']=json.loads((preview/'visual-selection.json').read_text())
                    (work/'selection_diagnostics_backup.json').write_text(
                        json.dumps(audit,ensure_ascii=False,indent=2))
                    for backup in attempts:
                        lo,hi=backup['start'],backup['end']
                        work_items.append((lo,hi,[{**backup,'start':0,'end':hi-lo}]))
                    checkpoint()
            if (not camera_replay and ci+1==len(work_items) and (failed_story_frames or disputed_story_tails or disputed_turns)
                    and not metas and not story_answer_parts):
                from story_answer_retry import (candidate, unpublished, reselect, append_retries,
                                                after_conclusion, confirm_conclusion, camera_turn)
                try:
                    inventory=json.loads(inventory_path.read_text())
                    pending=[]
                    for original in failed_story_frames:
                        proposed=candidate(cues,original)
                        if proposed:
                            pending.append((original,proposed))
                        if len(pending)==2:break
                    for original,review,objections in disputed_story_tails:
                        if len(pending)>=2:break
                        try:
                            proposed=after_conclusion(cues,original,review,objections)
                        except (ValueError,TypeError,IndexError,KeyError):
                            continue
                        if proposed:
                            pending.append((original,proposed))
                    for original in failed_story_frames:
                        if len(pending)>=2:break
                        prior=cutaway_reviews.get((original['start'],original['end']))
                        if not isinstance(prior,dict):continue
                        try:
                            proposed=camera_turn(cues,original,prior)
                        except (ValueError,TypeError,KeyError,IndexError):
                            continue
                        if proposed:pending.append((original,proposed))
                    if disputed_turns and len(pending)<2:
                        from story_clean_turn import candidates
                        seen={(lo,hi) for lo,hi,_ in work_items}
                        seen.update((p['start'],p['end']) for _,p in pending)
                        for original,quotes in disputed_turns:
                            if len(pending)>=2:break
                            for proposed in candidates(cues,original,quotes):
                                span=proposed['start'],proposed['end']
                                if span in seen:continue
                                if unpublished(cues,proposed,source_report,os.environ.get('SOURCE_ORIGIN_URL',''),
                                        publication_state,inventory,verified_stock_ranges,story_selection_inputs,time.time()):
                                    pending.append((original,proposed))
                                    seen.add(span)
                                    break
                    def select_answer(original,proposed):
                        if not unpublished(cues,proposed,source_report,os.environ.get('SOURCE_ORIGIN_URL',''),
                                publication_state,inventory,verified_stock_ranges,story_selection_inputs,time.time()):
                            return
                        path=work/f"story_answer_retry_{original['start']}.json"
                        if proposed.get('selection_method')=='story_clean_turn_v1':
                            from story_clean_turn import confirm
                            try:
                                return confirm(cues,original,proposed,story_call,
                                    work/f"story_answer_retry_clean_{original['start']}.json")
                            except (ValueError,KeyError,IndexError,TypeError,RuntimeError,OSError):
                                return
                        if proposed.get('selection_method') in ('story_conclusion_v1','story_camera_turn_v1'):
                            try:
                                return confirm_conclusion(cues,proposed,original,story_call,path)
                            except (ValueError,KeyError,IndexError,TypeError,RuntimeError,OSError):
                                return
                        return reselect(cues,proposed,original,story_call,path)
                    story_answer_parts=append_retries(work_items,pending,select_answer)
                    if story_answer_parts:
                        print('[现场故事] 原有候选均未通过，新增完整回答独立复核',len(story_answer_parts),flush=True)
                except (ValueError,KeyError,IndexError,TypeError,RuntimeError,OSError) as problem:
                    print('[现场故事] 无法核实独立回答，保留原判',type(problem).__name__,flush=True)
            continue
        if m is not None:
            m["part"] = ci + 1
            metas.append(m)
            if ci in readback_parts:readback_accepted=True
        part_attempts.append(dict(part=ci+1, outcome='accepted' if m else 'no_selection',
            elapsed_seconds=round(time.monotonic()-part_started, 3)))
        checkpoint()

        if output_limit and len(metas) >= output_limit:
            print(f'[自动验收] 已完成{len(metas)}条完整验收成片，达到本次输出上限')
            break

    if args.target_parts and len(metas) != args.target_parts:
        print(f"❌ 对标批次要求 {args.target_parts} 条，实际仅 {len(metas)} 条",
              file=sys.stderr)
        return 2

    if args.include_full:
        full_suffix = "_full"
        try:
            # Full interviews already have a defined range. A legacy bare-list
            # cache is invalidated by the selector and used to send the entire
            # transcript back through short-clip selection (incident #617).
            full_picks=[dict(start=0,end=len(cues)-1,score=10,reason='完整访谈原声')]
            editorial.range_seconds(cues,full_picks[0])
            full_meta = _produce_one(
                src, work, out, cues, args.speaker, args.occasion, api_key,
                existing_subtitles, W, H, "_14", pick_cache_suffix=full_suffix,
                target_sec=max(1, int(cues[-1]["end"] - cues[0]["start"])),
                allow_empty=False, visual_report=visual_report,
                source_report=source_report,
                require_live_video=args.require_live_video,
                prefer_live_video=args.prefer_live_video,
                existing_titles=[x["title"] for x in metas],
                preselected_picks=full_picks)
            if full_meta is None:
                raise VisualQualityError('完整版未生成')
        except (VisualQualityError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
            failure={"stage":"part-quality","reason":str(e),"part":"full",
                     "error_type":type(e).__name__,
                     "retryable":isinstance(e,EditorialReviewUnavailable)}
            print(json.dumps(failure,ensure_ascii=False),file=sys.stderr)
            quarantine_part(out, "_14")
            rejected.append(failure)
            checkpoint()
            if args.target_parts:
                return 2
        else:
            full_meta["content_type"] = "full_interview"
            metas.append(full_meta)

    checkpoint(complete=True)
    if not metas:
        print("❌ 本素材没有通过全部门禁的成片，换下一个候选", file=sys.stderr)
        return 2 if rejected else 1

    n = len(metas)
    print(f"\n✅ 出片完成: {n} 条")
    for i, m in enumerate(metas):
        print(f"   [{i+1}] {m['title']}  ({m['duration_sec']}s)")
    return 0


if __name__ == "__main__":
    # Direct CLI production follows the same default as scheduled production.
    # Legacy per-source repairs require an explicit opt-out.
    os.environ.setdefault("LINYUAN_AUTOMATIC_ONLY", "true")
    sys.exit(main())
