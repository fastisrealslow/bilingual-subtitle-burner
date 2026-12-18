from pathlib import Path
import sys,pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from replay_evidence import mark_paused_repeats
from historical_queue import followup_batch,task


def test_same_interval():
    row,=[r for r in followup_batch() if r.get('previous_clause')]
    assert task(row['previous_clause'])['ranges']==row['ranges']


@pytest.mark.parametrize('hits,gap,ok',[(2,1,True),(1,1,False),(2,.4,False)])
def test_measured_restart(hits,gap,ok):
    text='她你说我那个，'
    chars=[[v,n+.25 if n else 0,n+1] for n,v in enumerate(text)]
    cues=[dict(text=text,start=0,end=6,caption_chars=chars),
          dict(text='她回答',start=6+gap,end=10,caption_chars=[['她',6+gap,8]])]
    reading=dict(quote=text[1:-1],agreement=text[1:-1],sensevoice=2,paraformer=hits,
                 cue_start=0,restart_ms=[250,1000])
    out,changes=mark_paused_repeats(cues,None,[reading])
    assert bool(changes)==ok
    assert cues[0]['text']==text
    assert out[0]['text']==('她，你说我那个，' if ok else text)
    assert [c for c in out[0]['caption_chars'] if c[0]!='，']==chars[:-1]
