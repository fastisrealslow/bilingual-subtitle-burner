"""One profile-driven, isolated media replay. No live accounts or publishing.

Only synthetic fixtures can enter this prototype. Native production commands
are *descriptions*, not executable dispatch. Use existing clip.py for both
profiles, not a duplicate renderer. Evidence labels test the contract, not
real voice identification or machine translation.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROFILE_DIR = Path(__file__).resolve().parent / "profiles"
SLUG = re.compile(r"[a-z][a-z0-9-]{0,39}\Z")
SAFE_PATH = re.compile(r"/[A-Za-z0-9_.\-/]+\Z")
FIELDS = {
    "schema", "id", "display_name", "aliases", "source_language", "translation",
    "subtitle_mode", "native_adapter", "research_domains", "rights_requirement",
    "account_namespace", "target_daily", "production_enabled",
}
ROUTES = {
    "linyuan-cn": ("zh", "none", "zh_only"),
    "bilingual-existing": ("en", "en2zh", "bilingual"),
}


class ProfileError(ValueError):
    pass


def _unique(pairs):
    data = {}
    for k, v in pairs:
        if k in data:
            raise ProfileError("duplicate profile field")
        data[k] = v
    return data


def _slug(value):
    if type(value) is not str or not SLUG.fullmatch(value):
        raise ProfileError("unsafe profile or job identifier")
    return value


def _name(value):
    return (type(value) is str and 1 <= len(value) <= 80 and value == value.strip()
            and not any(ord(c) < 32 for c in value))


@dataclass(frozen=True)
class Profile:
    id: str
    display_name: str
    aliases: tuple[str, ...]
    source_language: str
    translation: str
    subtitle_mode: str
    native_adapter: str
    research_domains: tuple[str, ...]
    target_daily: int

    @property
    def account_namespace(self):
        return self.id


def load_profile(profile_id, directory=PROFILE_DIR):
    name = _slug(profile_id)
    path = Path(directory) / (name + ".json")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8192:
        raise ProfileError("unknown or invalid profile")
    obj = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if (type(obj) is not dict or set(obj) != FIELDS or type(obj["schema"]) is not int
            or obj["schema"] != 1 or obj["id"] != name
            or obj["account_namespace"] != name or obj["production_enabled"] is not False
            or obj["rights_requirement"] != "explicit-reuse-authorization"):
        raise ProfileError("profile schema or isolation policy invalid")
    alias = obj["aliases"]
    if (not _name(obj["display_name"]) or type(alias) is not list or not 1 <= len(alias) <= 12
            or not all(_name(v) for v in alias) or obj["display_name"] not in alias
            or len({v.casefold() for v in alias}) != len(alias)):
        raise ProfileError("invalid speaker aliases")
    route = obj["native_adapter"]
    if (type(route) is not str or ROUTES.get(route) !=
            (obj["source_language"], obj["translation"], obj["subtitle_mode"])):
        raise ProfileError("language/adapter mismatch")
    domains = obj["research_domains"]
    if (type(domains) is not list or not domains
            or not all(type(d) is str and re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)+", d)
                       for d in domains)):
        raise ProfileError("invalid research-only domain list")
    if type(obj["target_daily"]) is not int or not 1 <= obj["target_daily"] <= 4:
        raise ProfileError("invalid daily target")
    return Profile(name, obj["display_name"], tuple(alias), obj["source_language"],
                   obj["translation"], obj["subtitle_mode"], route, tuple(domains),
                   obj["target_daily"])


def native_plan(profile, job):
    job = _slug(job)
    slug = profile.id + "-" + job
    # Never invoke these. CN still uses its original relative work tree; the
    # English adapter's editorial/identity gates still require integration.
    if profile.native_adapter == "linyuan-cn":
        cmd = ["linyuan/produce_cn.py", "--source", "<authorized-local-media>",
               "--slug", slug, "--speaker", profile.display_name, "--dry-run"]
    else:
        cmd = ["produce.py", "--source", "<authorized-local-media>", "--slug", slug,
               "--speaker", profile.display_name, "--language", profile.source_language,
               "--out", f"<isolated-root>/{profile.id}/{job}/deliver",
               "--work", f"<isolated-root>/{profile.id}/{job}/work", "--no-llm-cache"]
    return {"profile": profile.id, "account_namespace": profile.account_namespace,
            "target_daily": profile.target_daily, "language": profile.source_language,
            "translation": profile.translation, "subtitle_mode": profile.subtitle_mode,
            "research_domains": profile.research_domains,
            "native_adapter_preview_only": cmd,
            "namespaces": {k: f"{profile.id}/{job}/{k}" for k in ("deliver","work","cache","ledger")},
            "publish_allowed": False, "rights_verified": False,
            "production_equivalent": False}


def check_fixture_evidence(profile, digest, evidence, segments):
    """Reject wrong, unreviewed or unknown labels, not actual voice recognition."""
    if (not isinstance(evidence, dict) or set(evidence) !=
            {"synthetic", "source_sha256", "language", "reviewed"}
            or evidence["synthetic"] is not True or evidence["reviewed"] is not True
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or evidence["source_sha256"] != digest
            or evidence["language"] != profile.source_language):
        raise ProfileError("synthetic evidence not bound to profile/source")
    if not isinstance(segments, list) or not segments:
        raise ProfileError("missing reviewed synthetic segment")
    aliases = {a.casefold() for a in profile.aliases}
    last = 1.0
    for seg in segments:
        if (not isinstance(seg, dict) or set(seg) != {"start","end","speaker","text","translation"}
                or type(seg["speaker"]) is not str or seg["speaker"].casefold() not in aliases
                or type(seg["start"]) not in (float,int) or type(seg["end"]) not in (float,int)
                or not last <= seg["start"] < seg["end"] <= 5.0
                or not _name(seg["text"])):
            raise ProfileError("unknown/other speaker or invalid timing")
        if profile.translation == "en2zh":
            if (not _name(seg["translation"]) or not re.search(r"[\u4e00-\u9fff]",seg["translation"])
                    or re.search(r"[\u4e00-\u9fff]",seg["text"])):
                raise ProfileError("missing or mismatched translation")
        elif seg["translation"] != "" or not re.search(r"[\u4e00-\u9fff]",seg["text"]):
            raise ProfileError("wrong language or unexpected translation")
        last = seg["end"]


def _workdir(root, profile, job):
    # Existing clip.py embeds the ASS pathname into an ffmpeg filter.
    root = Path(root)
    if not root.is_absolute() or not SAFE_PATH.fullmatch(str(root)) or ".." in root.parts:
        raise ProfileError("use an absolute, simple isolated scratch path")
    allowed={Path(tempfile.gettempdir()).resolve()}
    if os.environ.get("RUNNER_TEMP"):
        allowed.add(Path(os.environ["RUNNER_TEMP"]).resolve())
    if (root.resolve() != root or root == REPO or REPO in root.parents
            or not any(base in root.parents for base in allowed)):
        raise ProfileError("use dedicated scratch, not linked or production output")
    root.mkdir(parents=True, exist_ok=True)
    parent = root / _slug(profile.id)
    parent.mkdir(exist_ok=True)
    if parent.is_symlink() or parent.resolve() != parent:
        raise ProfileError("profile namespace must not be redirected")
    work = parent / _slug(job)
    work.mkdir()  # Never overwrite a previous job, even across reruns.
    return work


def _exec(argv, *, binary=False):
    return subprocess.run(argv, check=True, capture_output=True, text=not binary,
                          timeout=120).stdout


def _srt_time(t):
    ms = int(round(t*1000))
    return f"{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d},{ms%1000:03d}"


def _fixture(profile):
    display_alias = profile.aliases[0]
    # Never attribute these deliberately artificial sentences to real speakers.
    if profile.source_language == "en":
        text = [("Synthetic test. This is not an actual quote.", "合成测试，不是真实人物原话。"),
                ("Check the caption clock only.", "仅用于检查字幕时间轴。")]
    else:
        text = [("这是一段合成测试，并非人物真实发言。", ""),
                ("这段内容仅用于验证字幕时间轴。", "")]
    return [{"start":start,"end":end,"speaker":display_alias,"text":pair[0],
             "translation":pair[1]}
            for (start,end),pair in zip(((1.25,2.75),(3.0,4.5)),text)]


def run_synthetic(profile, root, job, layout="landscape"):
    """Generate only silent colour bars, not a person or a downloaded source."""
    if layout not in {"landscape","portrait"}:
        raise ProfileError("unsupported layout")
    plan = native_plan(profile,job)
    dest = _workdir(root,profile,job)
    for folder in ("work","cache","ledger","deliver"):
        (dest / folder).mkdir()
    source = dest / "work" / "synthetic.mp4"
    _exec(["ffmpeg","-hide_banner","-loglevel","error","-y","-f","lavfi","-i",
           "color=c=0x203040:s=640x360:r=25:d=6","-an","-c:v","libx264",
           "-pix_fmt","yuv420p",str(source)])
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rows = _fixture(profile)
    check_fixture_evidence(profile,digest,{"synthetic":True,"source_sha256":digest,
                                         "language":profile.source_language,"reviewed":True},rows)
    srt = dest / "work" / "transcript.srt"
    srt.write_text("\n\n".join(f"{i}\n{_srt_time(r['start'])} --> {_srt_time(r['end'])}\n{r['text']}"
                              for i,r in enumerate(rows,1))+"\n\n",encoding="utf-8")
    # The original clip backend can infer language; explicitly reject mismatch
    # before calling. Strict subtitle index/start binding prevents its fallback
    # fuzzy matching from hiding missing English-to-Chinese translations.
    from scripts.clip import detect_srt_lang, srt_filter, merge_translation
    if detect_srt_lang(str(srt)) != profile.source_language:
        raise ProfileError("caption language proof failed")
    entries = srt_filter(str(srt),1.0,5.0,profile.source_language)
    if len(entries) != len(rows) or [e["orig_index"] for e in entries] != list(range(1,len(rows)+1)):
        raise ProfileError("caption index proof failed")
    translate_args = []
    if profile.translation == "en2zh":
        bi = dest / "work" / "bilingual.json"
        bi.write_text(json.dumps([{"index":i,"start":_srt_time(r["start"]),
                                   "end":_srt_time(r["end"]),"en":r["text"],"zh":r["translation"]}
                                  for i,r in enumerate(rows,1)],ensure_ascii=False),encoding="utf-8")
        merged=merge_translation(entries,str(bi),1.0,"en")
        if [e["zh"] for e in merged] != [r["translation"] for r in rows]:
            raise ProfileError("translation alignment proof failed")
        translate_args=["--bilingual",str(bi)]
    manifest=dest/"work"/"manifest.json"
    manifest.write_text(json.dumps([{"rank":1,"title":"synthetic-test-only",
        "clip_start_sec":1.0,"clip_end_sec":5.0,"clip_start":"00:00:01","clip_end":"00:00:05"}]),
        encoding="utf-8")
    command=[sys.executable,str(REPO/"scripts"/"clip.py"),"--video",str(source),
             "--manifest",str(manifest),"--srt",str(srt),"--output-dir",str(dest/"deliver"),
             "--srt-lang",profile.source_language,"--sub-mode",profile.subtitle_mode]
    if layout == "portrait":
        command += ["--vertical","--vertical-size","360x640"]
    _exec(command+translate_args)
    video=dest/"deliver"/"01_synthetic-test-only.mp4"
    if not video.is_file():
        raise ProfileError("no output clip")
    probe=json.loads(_exec(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(video)]))
    vs=[x for x in probe["streams"] if x["codec_type"]=="video"]
    expected=(640,360) if layout=="landscape" else (360,640)
    duration=float(probe["format"]["duration"])
    if (len(vs)!=1 or (vs[0]["width"],vs[0]["height"])!=expected
            or not 3.9<=duration<=4.1 or any(x["codec_type"]=="audio" for x in probe["streams"])):
        raise ProfileError("render media proof failed")
    # Colour-only source is intentionally dark. A decoded bright subtitle
    # frame, versus a caption-free frame, independently proves burned glyphs.
    def bright(at):
        raw=_exec(["ffmpeg","-v","error","-ss",str(at),"-i",str(video),
                   "-frames:v","1","-f","rawvideo","-pix_fmt","rgb24","-"],binary=True)
        if len(raw)!=expected[0]*expected[1]*3:
            raise ProfileError("could not decode caption proof frame")
        return sum(min(raw[i:i+3])>180 for i in range(0,len(raw),3))
    empty, visible=bright(0.05),bright(0.8)
    if empty>10 or visible<20 or visible<=empty+20:
        raise ProfileError("no visible timed subtitle evidence")
    receipt={**plan,"synthetic":True,"real_speaker_identified":False,
             "asr_executed":False,"translation_model_executed":False,
             "caption_translation":"predeclared synthetic fixture" if translate_args else "not needed",
             "layout":layout,"duration":duration,"dimensions":expected,
             "caption_cues":len(entries),"caption_frame_bright_pixels":visible,
             "empty_frame_bright_pixels":empty,"media_sha256":hashlib.sha256(video.read_bytes()).hexdigest(),
             "source_sha256":digest,"common_renderer":"scripts/clip.py"}
    (dest/"ledger"/"proof.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
    return receipt


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("profile");p.add_argument("--job",default="fixture")
    p.add_argument("--root");p.add_argument("--layout",choices=("landscape","portrait"),default="landscape")
    p.add_argument("--synthetic-replay",action="store_true")
    a=p.parse_args()
    profile=load_profile(a.profile)
    if a.synthetic_replay and not a.root:
        p.error("--root required for synthetic replay")
    result=run_synthetic(profile,a.root,a.job,a.layout) if a.synthetic_replay else native_plan(profile,a.job)
    print(json.dumps(result,ensure_ascii=False,sort_keys=True))


if __name__ == "__main__":
    main()
