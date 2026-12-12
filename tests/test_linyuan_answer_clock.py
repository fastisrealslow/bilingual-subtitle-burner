from copy import deepcopy
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_selection as ss


def answer():
    return [dict(start=0,end=4,text='您怎么看待现在的市场估值？'),
            dict(start=5,end=18,text='市场估值有高有低，要根据行业的情况去判断。'),
            dict(start=18,end=32,text='消费品的需求相对稳定，盈利也比较稳定。'),
            dict(start=34,end=38,text='还有几分钟。这',caption_chars=[['这',35,38]]),
            dict(start=41.5,end=45,text='个问题我们再展开说。',caption_chars=[['个',41.5,42]]),
            dict(start=45,end=51,text='我们还要看企业长期的利润增长。')]


def test_answer_before_broken_word(monkeypatch):
    monkeypatch.setattr(ss.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(ss.editorial,'MIN_SECONDS',20)
    c=answer()
    original=deepcopy(c)
    assert [(p['start'],p['end']) for p in ss.select(c,whole_source=True)]==[(0,2)]
    assert c==original
    c[3]['caption_chars']=[['这',37.9,38]]
    assert ss.select(c,whole_source=True)[0]['end']==5


def test_missing_window_only_inside_sentence(monkeypatch):
    monkeypatch.setattr(ss.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(ss.editorial,'MIN_SECONDS',20)
    c=answer()
    for x in c[4:]:
        x['start']+=25
        x['end']+=25
        x.pop('caption_chars',None)
    assert ss.select(c,whole_source=True)[0]['end']==2
    c[3]['text']='新的问题稍后再说。'
    assert ss.select(c,whole_source=True)[0]['end']==5
