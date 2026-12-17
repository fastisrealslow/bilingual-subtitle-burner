import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from historical_queue import retry_batch, task
from replay_evidence import guest_window, mark_paused_repeats, retained_portraits
from PIL import Image


def test_three_original_intervals():
    batch=retry_batch()
    assert len(batch)==3 and len({r['child'] for r in batch})==3
    assert all(len(r['ranges'])==1 for r in batch)
    for r in batch:
        assert task(r['child'])==r


def test_pause_requires_audio_and_timing(monkeypatch):
    import replay_evidence
    row=dict(quote='二三二三年',window=[1,8],sensevoice=2,paraformer=2)
    monkeypatch.setattr(replay_evidence,'recognition_notes',
                        lambda key,*args:[row] if key=='known' else [])
    c=dict(start=2,end=4,text='二三二三年',caption_chars=[
        ['二',2,2.2],['三',2.2,2.4],['二',2.9,3.1],['三',3.1,3.4],['年',3.4,4]])
    assert not mark_paused_repeats([c],'unknown')[1]
    fixed,changes=mark_paused_repeats([c],'known')
    assert changes and fixed[0]['text']=='二三，二三年'
    assert [v for v in fixed[0]['caption_chars'] if v[0]!='，']==c['caption_chars']
    c['caption_chars'][2][1]=2.45
    assert not mark_paused_repeats([c],'known')[1]


def test_guest_requires_columns_and_stable_face():
    faces=[dict(face=[806,384,102,136]) for _ in range(12)]
    marks=[(.20,.11,.23,.395),(.728,.1,.758,.416)]
    assert not guest_window(faces,[],1334,750,(632,470))
    x,y,w,h=guest_window(faces,marks,1334,750,(632,470))
    assert x>=640 and x+w<.728*1334 and y>312 and w>=316 and h>=235
    faces[0]['face'][0]=500
    assert not guest_window(faces,marks,1334,750,(632,470))


def test_extra_portraits_require_group_check(tmp_path):
    def extract(t,n):
        assert 0<t<150
        p=tmp_path/(n+'.png')
        Image.new('RGB',(350,300)).save(p)
        return p
    def identify(paths):
        return paths[0],(50,30,150,200),dict(sharpness=80,cosine_score=.6)
    assert not retained_portraits(0,150,extract,identify,lambda paths:len(paths)>1,ValueError)
    assert retained_portraits(0,150,extract,identify,lambda paths:False,ValueError)[2]['source_second']<150
