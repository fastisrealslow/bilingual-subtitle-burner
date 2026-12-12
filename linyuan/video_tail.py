"""Bound automatic candidate discovery to complete sentences covered by video."""
from fractions import Fraction
import json
import math
import subprocess


def eligible_prefix(cues, tracks, minimum):
    from source_selection import STOP, unresolved_question_tail
    videos=[t for t in tracks if t.get('codec_type')=='video']
    audios=[t for t in tracks if t.get('codec_type')=='audio']
    if len(videos)!=1 or len(audios)!=1 or len(cues)<2:return None
    v,a=videos[0],audios[0]
    fps=Fraction(v['avg_frame_rate'])
    if not 1<=fps<=120 or fps!=Fraction(v['r_frame_rate']):return None
    if any(abs(float(t['start_time']))>.001 for t in [v,a]):return None
    frames=int(v['nb_frames'])
    video_end=float(frames/fps)
    audio_end=float(a['duration'])
    last=float(cues[-1]['end'])
    if not all(map(math.isfinite,[video_end,audio_end,last])):return None
    if not abs(float(v['duration'])-video_end)<.002:return None
    if not (0<audio_end-video_end<=.5 and video_end<last<=audio_end+.025):return None
    if round(last*float(fps))-frames<=2:return None
    # Never rewrite word times or split a cue. Leave the original recording
    # and full ASR intact for review. Do not infer a pause from silence alone.
    for n in range(len(cues)-2,-1,-1):
        c=cues[n]
        if c['end']>video_end:continue
        if last-c['end']>12 or c['end']-cues[0]['start']<minimum:break
        if not STOP.search(c['text']) or unresolved_question_tail(c['text']):continue
        if any(not 0<=x['start']<x['end']<=video_end for x in cues[:n+1]):return None
        if any(x['start']<c['end'] for x in cues[n+1:]):return None
        return dict(keep=n+1,video_end=video_end,audio_end=audio_end,
                    original_end=last,candidate_end=c['end'],frames=frames,fps=str(fps))
    return None


def selection_input(src,cues,report,work,minimum):
    evidence=work/'selection_video_tail.json'
    evidence.unlink(missing_ok=True)
    if not cues or not report.get('passed') or not report.get('source_sha256'):return cues
    if float(report.get('duration_sec') or 0)-cues[-1]['end']>.55:return cues
    try:
        data=subprocess.check_output(['ffprobe','-v','error','-show_entries',
            'stream=codec_type,start_time,duration,nb_frames,r_frame_rate,avg_frame_rate',
            '-of','json',str(src)],timeout=20)
        proof=eligible_prefix(cues,json.loads(data)['streams'],minimum)
    except (OSError,subprocess.SubprocessError,ValueError,TypeError,KeyError,ArithmeticError):
        return cues
    if not proof:return cues
    proof.update(source_sha256=report['source_sha256'],original_count=len(cues))
    evidence.write_text(json.dumps(proof,indent=2))
    return cues[:proof['keep']]
