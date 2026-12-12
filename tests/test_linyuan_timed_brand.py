from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from source_subtitle_repair import brand_cues


def test_brand_needs_distinct_frames_and_same_source_support():
    text='对症治疗，像偏仔癀这种，他就没有说是'
    chars=[[v,i*.1,(i+1)*.1] for i,v in enumerate(text)]
    cues=[dict(text=text,caption_chars=chars,start=0,end=2),
          dict(text='谈到片仔癀',start=10),dict(text='片仔癀上市',start=32)]
    def read(t,*args):
        return dict(frame=round(25*t),subtitle='像片仔廣这种',verified_prefix='像片仔',confidence=.989)
    out,proof=brand_cues(cues,read)
    assert out[0]['text']==text.replace('偏','片') and len(proof)==1
    assert chars[6][0]=='偏' and out[0]['caption_chars'][6][0]=='片'
    assert [x[1:] for x in out[0]['caption_chars']]==[x[1:] for x in chars]
    for fn in [lambda *a:None,lambda *a:dict(read(*a),confidence=.96),
               lambda *a:dict(read(*a),frame=1),lambda *a:read(*a) if a[0]<.6 else None]:
        assert brand_cues(cues,fn)==(cues,[])
    assert brand_cues(cues[:2],read)==(cues[:2],[])
    assert brand_cues(out,read)==(out,[])
    bad=[dict(cues[0],caption_chars=chars[:-1])]+cues[1:]
    assert brand_cues(bad,read)==(bad,[])


def test_unavailable_source_frame_keeps_original(monkeypatch):
    import types
    from source_subtitle_repair import verify_source
    cap=types.SimpleNamespace(get=lambda key:25,set=lambda *args:False,release=lambda:None)
    monkeypatch.setitem(sys.modules,'cv2',types.SimpleNamespace(VideoCapture=lambda path:cap,
        CAP_PROP_FPS=1,CAP_PROP_POS_FRAMES=2,error=RuntimeError))
    chars=[[v,i*.1,(i+1)*.1] for i,v in enumerate('像偏仔癀这种')]
    cues=[dict(text='像偏仔癀这种',start=0,end=1,caption_chars=chars),
          dict(text='片仔癀',start=3),dict(text='片仔癀',start=6)]
    assert verify_source('missing',cues,None)==(cues,[])
