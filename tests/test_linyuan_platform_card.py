from pathlib import Path
from types import SimpleNamespace
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from video_tail import platform_card,before_platform_card


def rows(*lines):
    return [(None,t,.97) for t in lines]


def test_require_separate_recognized_card_lines():
    assert platform_card(rows('抖音','来抖音 发现更多有趣创作者','抖音号：abc'))
    assert platform_card(rows('大家都在','抖音','搜索','抖音搜索页扫一扫'))
    assert not platform_card(rows('抖音','搜索'))
    assert not platform_card(rows('抖音','来抖音发现更多有趣创作者')+[(None,'抖音号：abc',.76)])


def test_keep_original_transcript_and_never_pad_short_answer(tmp_path,monkeypatch):
    cues=[dict(start=0,end=19.86,text='这都是我们说的价值投资，'),dict(start=23.04,end=24.22,text='抖音。')]
    report=dict(source_sha256='a'*64,passed=True,duration_sec=25.1)
    cap=SimpleNamespace(set=lambda *a: True,get=lambda *a:23630,read=lambda:(True,SimpleNamespace(shape=(960,540))),release=lambda:None)
    monkeypatch.setitem(sys.modules,'cv2',SimpleNamespace(VideoCapture=lambda src:cap,CAP_PROP_POS_MSEC=0,resize=lambda v,size:v))
    def check(lines):return before_platform_card('src',cues,report,tmp_path,20,lambda:lambda *a,**k:(lines,None))
    card=rows('抖音','来抖音发现更多有趣创作者','抖音号：abc')
    assert check([])==cues
    assert check(card)==cues[:1] and len(cues)==2 and cues[0]['text'].endswith('，')
    cues[-1]['text']='我们也研究抖音。'
    assert check(card)==cues
    cues[-1].update(text='抖音。',start=20)
    assert check(card)==cues
