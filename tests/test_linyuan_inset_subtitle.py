from pathlib import Path
import sys,ast,re
root=Path(__file__).resolve().parents[1]/'linyuan'
sys.path.insert(0,str(root))
from source_subtitle_repair import checked_cues


def test_inset_needs_three_aligned_same_frame_lines():
    tree=ast.parse((root/'produce_cn.py').read_text())
    fn=next(n for n in tree.body if getattr(n,'name',None)=='source_edge_text_exclusions')
    env={'re':re}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'edge','exec'),env)
    detect=env['source_edge_text_exclusions']
    rows=[dict(frame=1,text='今天的牛股都在我07年写的书里面',rect=[.08,y,.92,y+.028],confidence=.98)
          for y in [.245,.301,.357]]
    assert any(.385<r[3]<.40 for r in detect(rows,shot_crop=True))
    assert not detect(rows)
    assert not detect(rows[:2],shot_crop=True)
    rows[-1]['frame']=2
    assert not detect(rows,shot_crop=True)


def test_timed_subtitle_agreement_preserves_each_interval():
    text='我说我是风运气什么，'
    chars=[[t,i*.1,(i+1)*.1] for i,t in enumerate(text)]
    cues=[dict(text=text,caption_chars=chars,start=0,end=1)]
    line='说我是碰运气什么的'
    def good(t):return round(t*30),[(line,.999)]
    out,proof=checked_cues(cues,good)
    assert out[0]['text']=='我说我是碰运气什么，' and len(proof)==1
    assert chars[4][0]=='风' and out[0]['caption_chars'][4]==['碰',.4,.5]
    assert [c[1:] for c in chars]==[c[1:] for c in out[0]['caption_chars']]
    for read in [lambda t:(1,[(line,.999)]),lambda t:(round(t*30),[(line,.93)]),
                 lambda t:(round(t*30),[(line,.999),(text,.99)]),
                 lambda t:good(t) if t<.4 else (21,[])]:
        assert checked_cues(cues,read)==(cues,[])
