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


@pytest.mark.parametrize('phrase,other', [
    ('收益提高十个百分点','收益提高一个百分点'),
    ('合计三百多','合计三千多'), ('我们决定出售','我们决定购入'),
    ('公司利润大幅增加','公司利润大幅减少'),
    ('这个公司好转','这个公司亏损'),
])
def test_no_financial_or_direction_change(phrase,other):
    assert not sp.excerpt(dict(quote=phrase+'。',reason='“'+phrase+'”可能是“'+other+'”'))


@pytest.mark.parametrize('fourth',['公司利润大幅减少','不公司利润大幅增加','公司利润大幅下跌'])
def test_three_reads_cannot_override_reversed_fourth(fourth):
    text='公司利润大幅增加'
    rows,_,_,obs=case()
    rows[0]['text']=text
    for r in obs:r.update(sv=text,para=text)
    obs[1]['para']=fourth
    assert sp.aligned(rows,(0,len(text)),dict(quote=text,sentence_id=0),text,obs) is None


def test_a_partial_time_window_is_not_a_match():
    rows=[dict(text=s,start=5*i,end=5*i+4) for i,s in enumerate(('大家','再谈谈','业绩','持续改善。'))]
    obs=[dict(i=0,lo=0,hi=(14+p)*16000,pad=p,hash=str(p)*64,sv='业绩持续改善',para='业绩持续改善')
         for p in (1,3)]
    assert not sp.aligned(rows,(5,12),dict(quote='业绩持续改善。',sentence_id=0),'业绩持续改善',obs)


def test_missing_model_and_unrelated_context(tmp_path):
    rows,p,a,o=case()
    del a['model_digest'],p['review_model_digest']
    assert not sp.prepare(rows,p,a,o)
    rows,p,a,o=case()
    rows[0]['text']=rows[0]['text'].replace('市场经济。','今天的天气不错。')
    a['transcript_sha256']=p['transcript_sha256']=sp.text_digest(rows[0]['text'])
    p['reasoning_quote']=rows[0]['text']
    p['conclusion_quote']='今天的天气不错。'
    assert not sp.assess(rows,p,a,o,lambda *_:json.dumps({'item_0':dict(
        impact='minor',evidence=2,reason='这里是一种很平常的口语')}))


def test_material_recheck_cannot_fall_through_to_old_approval(tmp_path,monkeypatch):
    rows,p,a,o=case()
    err=pc.VisualQualityError('原话疑点')
    err.audio_objection=p
    monkeypatch.setattr(pc,'llm',lambda *a,**kw:mild().replace('minor','material'))
    monkeypatch.setattr(sr,'observe',lambda *_:dict(sha='c'*64,pcm='e'*64,obs=o,
        transcript_sha256=a['transcript_sha256']))
    monkeypatch.setattr(sr,'corroborated',lambda *_:pytest.fail('material verdict ignored'))
    with pytest.raises(pc.VisualQualityError):
        pc._resolve_audio(None,rows,[dict(start=0,end=0)],'嘉宾','',tmp_path,'',
                          dict(passed=True,source_sha256='c'*64),err,a)


def conclusion_case(monkeypatch, tail='那么下一个问题，您平时怎样运动？'):
    import publishing_experiment as story
    monkeypatch.setattr(pc.editorial,'CONTENT_POLICY','reference_v1')
    monkeypatch.setattr(pc.editorial,'MIN_SECONDS',20)
    lines=['请问您当初是怎么认识茅台的？','我第一次了解茅台是在朋友的介绍会上。',
           '我后来走访了当地经销商，了解了他们几年的销量。',tail]
    cues=[dict(start=12*i,end=12*i+11,text=t) for i,t in enumerate(lines)]
    pick=dict(start=0,end=3,selection_method='source_question_answer_v2',score=7,reason='原始问答')
    selected=story.validate_choices(cues,[pick],{'candidate_0':dict(kind='company_case',
        subject_sentence=0,event_sentence=1,detail_sentence=2)})[0]
    issues=[dict(quote=tail,sentence_id=3,reason='转写有误')]
    proof=dict(case()[1],transcript_sha256=sp.text_digest(''.join(lines)),claim_quote=lines[1],
               reasoning_quote=lines[2],conclusion_quote=lines[2],audio_issues=issues,issues=[tail])
    return cues,selected,proof,issues


@pytest.mark.parametrize('danger',['risk','correction','qualifier','no_pause','changed','missing','early','dialogue','structure'])
def test_cannot_omit_material_or_unbound_audio(monkeypatch,danger):
    import story_answer_retry as rt
    args=conclusion_case(monkeypatch,dict(risk='这件事有风险。',correction='我说错了。',
        qualifier='但只适用于当时。').get(danger,'那谈谈下一个话题吧。'))
    cues,pick,proof,issues=args
    if danger=='no_pause':cues[-1]['start']=cues[-2]['end']
    if danger=='changed':cues[2]['text']='这是改动。'
    if danger=='missing':issues[0]['sentence_id']=4
    if danger=='early':issues.append(dict(quote=cues[1]['text'],sentence_id=1,reason='早期存疑'))
    if danger=='dialogue':pick['field_dialogue']=True
    if danger=='structure':proof['reasoning_present']=False
    assert not rt.after_conclusion(*args)


def test_unchanged_conclusion_requires_all_independent_checks(tmp_path,monkeypatch):
    import story_answer_retry as rt
    cues,pick,proof,issues=conclusion_case(monkeypatch)
    kept=rt.after_conclusion(cues,pick,proof,issues)
    assert kept['start']==0 and kept['end']==2
    assert kept['story_selection']['detail_quote']==pick['story_selection']['detail_quote']
    flags=dict(new_topic=True,complete_story=True,unchanged_meaning=True,no_omitted_qualification=True)
    def review():
        return rt.confirm_conclusion(cues,kept,pick,lambda *_: json.dumps(
            dict(flags,reason='原故事已经讲完，后面是独立提问')),tmp_path/'tail.json')
    assert review()==kept
    for key in flags:
        flags[key]=False
        assert review() is None
        flags[key]=True
