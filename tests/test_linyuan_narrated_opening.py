from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_selection as s


def test_narrative_needs_complete_source_and_reply(monkeypatch):
    monkeypatch.setattr(s.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(s.editorial,'MIN_SECONDS',20.)
    claim='很多人说：我买了不卖啊，那就是本事。'
    reply='你给我做做看，买了不卖，那也非常难的。'
    event='12年的时候，美国金融协会他有个年会，他请我去也像今天这样做做这个演讲嘉宾。'
    for first in [claim,event]:
        texts=[first,reply,'我讲了两个例子。','最后还是要把自己管理好。']
        cues=[dict(start=i*6,end=i*6+5,text=t) for i,t in enumerate(texts)]
        assert [(x['start'],x['end'])for x in s.select(cues,limit=None,whole_source=True)]==[(0,3)]
        assert not s.select(cues,whole_source=False)
    for first,second in [(claim,'我们先聊聊别的。'),(claim,'股票投资也非常难的。'),
            ('12年的时候，他请我去。',reply),(event.replace('请我','请他'),reply)]:
        assert not s.narrated_opening([dict(text=first),dict(text=second)])
