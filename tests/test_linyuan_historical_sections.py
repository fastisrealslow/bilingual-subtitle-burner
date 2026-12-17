from pathlib import Path
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[1]/sub) for sub in ('linyuan/fc','linyuan')]
import historical_sections as H
from publication_fingerprints import iter_published_parts, transcript_duplicate

SHA = 'a'*64
URL = 'https://www.bilibili.com/video/BVunit'
NOW = '2026-12-17T00:00:00Z'


def test_receipt_never_lends_its_fingerprint_to_a_sibling():
    fp = dict(sha256=SHA)
    entry = dict(bvid='BV2', fingerprints=fp, parts=[dict(bvid='BV1'),dict(bvid='BV2')])
    assert [p['fingerprints'] for _,p in iter_published_parts(dict(published=dict(x=entry)))] == [{},fp]


def interview():
    return [dict(start=i*32,end=i*32+31,text=text) for i,text in enumerate([
        '医药行业未来的市场有多大？','因为人口结构变化，医药需求会不断上升。',
        '过去我们可以从身边的人看到这种变化。','所以我认为医药行业还有长期增长的空间。'])]


def test_continuous_unused_argument_and_exclusions():
    cues=interview()
    state=dict(published=dict(other=dict(bvid='BVother')))
    def run(old=(),records=()):
        return H.discover(cues,SHA,URL,state,dict(artifacts=list(records)),old,NOW)
    picks=run()
    assert [(p['start'],p['end']) for p in picks]==[(0,3)]
    assert not run(picks)
    stock=dict(status='verified',source_sha256=SHA,segments=[dict(start=80,end=90)])
    assert not run(records=[dict(expires_at='2027-01-01',parts=[stock])])
    state['published']['other'].update(source_sha256=SHA,source_segments=[dict(start=5,end=8)])
    assert not run()
    del state['published']['other']['source_segments']
    assert not run()
    state['published']['other']=dict(bvid='BVother',fingerprints=H.fingerprint(''.join(c['text'] for c in cues)))
    assert not run()
    state['published']['other']=dict(bvid='BVother')
    cues[2]['text']='另外，您怎么看银行股？'
    assert not run()


def test_same_duplicate_threshold():
    fp=lambda n:dict(transcript_ngrams=list(range(n)))
    assert transcript_duplicate(fp(85), fp(12))
    assert not transcript_duplicate(fp(85), fp(7))
