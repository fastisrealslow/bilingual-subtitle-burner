from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_selection as s


def test_host_restatement_closes_answer_before_other_speaker(monkeypatch):
    monkeypatch.setattr(s.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(s.editorial,'MIN_SECONDS',20.)
    texts=['但是你怎么能够确定他始终能挣钱呢？','就是背后的刚需支持他。',
           '比如说我们判断这个健康大产业。','你要抓住刚需，这个非常重要。',
           '企业后面一定是有刚需的。','嗯，那我就理解，其实，在您的判断过程当中还是有很大的不确定性。',
           '这个不确定性对我来说很容易。','今天我们三位就聊到这里。']
    cues=[dict(start=i*6,end=i*6+5,text=t) for i,t in enumerate(texts)]
    assert [(x['start'],x['end'])for x in s.select(cues,limit=None,whole_source=True)]==[(0,4)]
    assert not s.HOST_BRIDGE.search('所以我理解，在我的判断过程当中还是有很大的不确定性。')
    assert not s.HOST_BRIDGE.search('那我就理解，在您的投资中还是有很大的不确定性，但是我会解释。')
