"""Four decodes may invite review but can never substitute for its verdict."""
from pathlib import Path
import json
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as pc
import source_readback as sr
from spoken_estimate import price_context,price_in_copy


@pytest.fixture
def evidence():
    q='当时也卖过，印象中是五六十元，五十元卖的啊，五十几元卖的。'
    rows=[dict(start=4.,end=12.,text=q)]
    proof=dict(audio_issues=[dict(sentence_id=0,quote=q,reason='两处价格是否有误')],
               reasoning_quote=q,review_prompt_version=11,transcript_sha256=sr.text_digest(q),
               standalone_opening=True,complete_argument=True,reasoning_present=True,natural_ending=True)
    audit=dict(verdict='clear',model_verdict='clear',issues=[],passed=True,transcript_sha256=sr.text_digest(q))
    obs=[dict(i=0,lo=(4-pad)*16000,hi=(12+pad)*16000,pad=pad,hash=str(pad)*64,
              sv=q.replace('啊','还'),para=q.replace('啊','和')) for pad in (1,3)]
    return rows,proof,audit,obs


def test_estimate_window(evidence):
    item=price_context(*evidence)
    assert item['spoken_prices']==['五六十元','五十元','五十几元']
    assert len(item['readings'])==4 and 'approved' not in item


@pytest.mark.parametrize('bad', ['六十几元卖的','五十几元买的','五十几美元卖的',
                                 '不是五十几元卖的','五十几元没卖的','五十几元卖的九十元'])
def test_slightest_number_direction_change(evidence,bad):
    evidence[-1][1]['sv']=evidence[-1][1]['sv'].replace('五十几元卖的',bad)
    assert not price_context(*evidence)


@pytest.mark.parametrize('i,change',[(1,dict(review_prompt_version=10)),(2,dict(passed=False)),
        (2,dict(issues=['疑点'])),(2,dict(model_verdict='minor')),(2,dict(invalid_issue_evidence=[{}]))])
def test_negative_audit_or_wrong_review_route(evidence,i,change):
    evidence[i].update(change)
    assert not price_context(*evidence)


def test_binding(evidence):
    evidence[3][0]['hi']+=1
    assert not price_context(*evidence)
    evidence[3][0]['hi']-=1
    evidence[1]['audio_issues'][0]['sentence_id']=1
    assert not price_context(*evidence)


@pytest.mark.parametrize('field,text',[('title','五十几元卖的'),('cover_title','59块钱买入'),('desc','买入价五十')])
def test_no_price_extract(field,text):
    assert price_in_copy({field:text}) and not price_in_copy(dict(title='曾经去工厂调研'))


@pytest.mark.parametrize('reject',[True,False])
def test_fresh_negative_is_final(evidence,monkeypatch,tmp_path,reject):
    rows,proof,audit,obs=evidence
    failure=pc.VisualQualityError('原声存疑')
    failure.audio_objection=proof
    pick=dict(start=0,end=0,recovered_story_turn=True)
    called=[]
    def review(*args,**kw):
        called.append(kw['readback_context'])
        if reject:raise pc.VisualQualityError('复核仍有异议')
        return dict(proof,version=pc.editorial.VERSION,summary='回忆交易',
                    audio_issues=[],issues=[],requires_audio_review=False)
    monkeypatch.setattr(sr,'observe',lambda *a:dict(sha='a'*64,pcm='b'*64,
                          transcript_sha256=proof['transcript_sha256'],obs=obs))
    monkeypatch.setattr(pc,'review_complete_argument',review)
    def run():
        return pc._resolve_audio(None,rows,[pick],'嘉宾','',tmp_path,'',
                                 dict(passed=True,source_sha256='a'*64),failure,audit)
    if reject:
        with pytest.raises(pc.VisualQualityError,match='复核仍有异议'):run()
    else:
        result=run()
        assert result['spoken_estimate'] and not result['issues']
    assert len(called)==1 and len(called[0]['readings'])==4
    assert rows[0]['text']==proof['reasoning_quote']
    assert json.loads((tmp_path/'asr_recheck.json').read_text())['first']==proof
