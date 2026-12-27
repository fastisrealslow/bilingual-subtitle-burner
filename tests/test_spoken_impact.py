import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as pc
import source_readback as sr
import spoken_impact as sp


def case():
    text='市场会自行调整。他会就他实际上是一种。市场经济。'
    rows=[dict(start=5.,end=18.,text=text)]
    item=dict(sentence_id=1,quote='他会就他实际上是一种。',reason='「他会就他实际上是一种」是否被截断需要复听')
    digest=sp.text_digest(text)
    proof=dict(version=pc.editorial.VERSION,automatic_only=True,review_protocol=2,
        evidence_protocol='source_sentence_ranges_v1',transcript_sha256=digest,
        review_model='m',review_model_digest='d',requires_audio_review=True,
        model_requires_audio_review=True,issues=[item['quote']],audio_issues=[item],
        issue_details=[item['reason']],claim_quote='市场会自行调整。',reasoning_quote=text,
        conclusion_quote='市场经济。',summary='市场能够自行调整',standalone_opening=True,
        reasoning_present=True,complete_argument=True,natural_ending=True)
    audit=dict(model='m',model_digest='d',verdict='clear',model_verdict='clear',passed=True,
        issues=[],method='independent_cpu_text_plausibility',transcript_sha256=digest)
    obs=[dict(i=0,lo=(5-pad)*16000,hi=(18+pad)*16000,pad=pad,hash=str(pad)*64,
              sv=text.replace('他','它'),para=text) for pad in (1,3)]
    return rows,proof,audit,obs


def mild(*args):
    return json.dumps(dict(item_0=dict(impact='minor',evidence=2,reason='下一句补足了名词，跨句连读意思明确')))


def test_cross_sentence_review_retains_source():
    args=case()
    original=copy.deepcopy(args)
    result=sp.assess(*args,mild)
    assert result['notes'][0]['exact']==4 and result['notes'][0]['context_evidence']=='市场经济。'
    assert args==original


@pytest.mark.parametrize('fault', ['wrong_row','bad_clock','repeat','missing','duplicate','no_term','one_decoder',
    'verdict','material','first_missing','structure','summary','provenance','unbound','more_issues','model','digest'])
def test_weak_support_does_not_reach_judgment(fault):
    rows,p,a,o=case()
    i=p['audio_issues'][0]
    if fault=='wrong_row':i['sentence_id']=2
    if fault=='bad_clock':o[0]['lo']+=1
    if fault=='repeat':o[0]['sv']*=2
    if fault=='missing':o.pop()
    if fault=='duplicate':o[1]['hash']=o[0]['hash']
    if fault=='no_term':i['reason']='「他是另外一个人」可能错误'
    if fault=='one_decoder':
        for x in o:x['para']='说了不同意思的话'
    if fault=='verdict':a['passed']=False
    if fault=='material':a['issues']=[i]
    if fault=='first_missing':del p['model_requires_audio_review']
    if fault=='structure':p['natural_ending']=False
    if fault=='summary':p['claim_quote']='没有这句话'
    if fault=='provenance':p['transcript_sha256']='other'
    if fault=='unbound':a['invalid_issue_evidence']=[i]
    if fault=='more_issues':p['audio_issues'].append(i)
    if fault=='model':a['model']='other'
    if fault=='digest':a['transcript_sha256']='other'
    assert not sp.assess(rows,p,a,o,lambda *_:pytest.fail('unauthorized waiver'))


@pytest.mark.parametrize('why',['公司名误写','存在否定歧义','剂量不确定','药名不明','说话人身份',
    '买卖方向有误','价格矛盾','年份不明','金额错误','单位不明','风险前提','我已经听过'])
def test_no_review_for_material_disputes(why):
    rows,p,a,o=case()
    p['audio_issues'][0]['reason']+=why
    assert not sp.prepare(rows,p,a,o)


@pytest.mark.parametrize('term',['投资九百万元','百分之三十','不能继续投','十几年以前','未出售股份',
    '他说要买入','不再推荐了','再吃五毫克','不一定能赚'])
def test_protected_literal(term):
    assert not sp.excerpt(dict(quote=term+'。',reason='「'+term+'」口头表达'))


@pytest.mark.parametrize('patch',[dict(evidence=-1),dict(evidence=True),dict(impact='uncertain'),
    dict(impact='material'),dict(reason='否定词缺失但仍可理解'),dict(reason='根据原音可以确认')])
def test_secondary_context_must_be_real(patch):
    d=json.loads(mild())
    d['item_0'].update(patch)
    assert not sp.assess(*case(),lambda *_:json.dumps(d))


@pytest.mark.parametrize('outcome',['minor','material','invalid','timeout'])
def test_resolve_keeps_both_checks_and_raw_evidence(tmp_path,monkeypatch,outcome):
    rows,p,a,o=case()
    original=copy.deepcopy(rows)
    sha='c'*64
    err=pc.VisualQualityError('原话疑点')
    err.audio_objection=p
    def judge(*args,**kw):
        assert '市场经济' in args[0][0]['content']
        if outcome=='timeout':raise RuntimeError('failure')
        if outcome=='invalid':return '{}'
        return mild().replace('minor',outcome)
    monkeypatch.setattr(pc,'llm',judge)
    monkeypatch.setattr(sr,'observe',lambda *_:dict(sha=sha,pcm='e'*64,obs=o,
        transcript_sha256=a['transcript_sha256']))
    monkeypatch.setattr(sr,'corroborated',lambda *_:False)
    def resolve():
        return pc._resolve_audio(None,rows,[dict(start=0,end=0)],'嘉宾','',tmp_path,'',
                                dict(passed=True,source_sha256=sha),err,a)
    if outcome=='minor':
        result=resolve()
        assert result['source_readback']['decision']=='minor_spoken_unchanged'
        assert not pc.editorial.review_error(result)
        assert result['transcript_audit']==a and result['minor_spoken_issues']['notes']
    else:
        with pytest.raises(pc.VisualQualityError):resolve()
    assert rows==original and err.audio_objection['requires_audio_review']
    saved=json.loads((tmp_path/'asr_recheck.json').read_text())
    assert saved['first']==p and saved['observations']['obs']==o
