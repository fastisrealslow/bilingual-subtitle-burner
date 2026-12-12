import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import transcript_audit as A
import title_rewrite as T

def review_json(value):
    """Explicit verdicts for review fixtures; raw JSON remains available for malformed-contract tests."""
    if isinstance(value,dict) and isinstance(value.get('issues'),list) and 'explanation' in value:
        value={'verdict':'needs_audio' if value['issues'] else 'clear',**value}
    return json.dumps(value)



def test_real_automatic_answer_is_available_for_independent_title_review():
    case=json.loads((Path(__file__).parent/'fixtures/linyuan_automatic_third_party_answer.json').read_text())
    units=T.answer_reading_units([x['text'] for x in case['source_cues']])
    assert units[2].startswith('他首先')
    assert T.explicit_host_cues(units)=={1}
    roles=['unknown','host']+['guest']*(len(units)-2)
    assert T.bind_answer_focus(dict(d_main_answer_quote=''.join(units[2:5])),units,roles)==[2,3,4]


@pytest.mark.parametrize('pronoun,starter', [('他','首先'),('她','主要'),('它','之所以'),('他们','最初')])
def test_declarative_third_party_answers_are_not_sticky_host_turns(pronoun,starter):
    units=['您觉得这家公司为什么成功？',f'{pronoun}{starter}有足够的现金流，是吧？','这让经营能够持续。']
    assert T.explicit_host_cues(units)=={0}
    reading=dict(d_main_answer_quote=''.join(units[1:]))
    assert T.bind_answer_focus(reading,units,['host','guest','guest'])==[1,2]
    with pytest.raises(ValueError):T.bind_answer_focus(reading,units,['host','host','guest'])


@pytest.mark.parametrize('followup',['他首先是不是靠运气？','她主要会不会依靠补贴？','它之所以成功是否因为运气？'])
def test_real_host_followup_questions_still_blocked(followup):
    assert 1 in T.explicit_host_cues(['您觉得为什么成功？',followup,'比如有人说是运气。'])


def test_issue_is_bound_to_untouched_source_and_cannot_be_overridden_by_passed_flag(tmp_path):
    text='我们暂时观察。这个词语无法理解。'
    response=dict(passed=True,issues=[dict(sentence_id=1,suspect_quote='词语',kind='unintelligible_term',reason='原词影响理解')],explanation='需复核原音')
    proof=A.review(text,'嘉宾','cpu-model',lambda *a:review_json(response),tmp_path/'audit.json')
    assert proof['passed'] is False and proof['audio_verified'] is False
    assert proof['issues'][0]['quote']=='这个词语无法理解。'
    assert not A.review(text,'嘉宾','cpu-model',lambda *a:pytest.fail('valid negative cache ignored'),tmp_path/'audit.json')['passed']


def test_changed_source_requires_new_review_and_cannot_reuse_previous_clear_result(tmp_path):
    calls=[]
    def call(prompt,schema):
        calls.append(prompt)
        return review_json(dict(issues=[],explanation='未发现影响理解的文字疑点'))
    path=tmp_path/'audit.json'
    A.review('企业现金流充足。','嘉宾','model',call,path)
    result=A.review('企业现金流不足。','嘉宾','model',call,path)
    assert len(calls)==2 and result['passed'] and not result['audio_verified']


def test_invalid_sentence_id_is_retried_but_never_guessed_or_clamped(tmp_path):
    calls=[]
    def call(prompt,schema):
        calls.append(prompt)
        return review_json(dict(issues=[dict(sentence_id=9,suspect_quote='原句',kind='unintelligible_term',reason='句意不明')],explanation='有疑点'))
    with pytest.raises(ValueError):A.review('一条真实原句。','嘉宾','model',call,tmp_path/'audit.json')
    assert len(calls)==2 and not (tmp_path/'audit.json').exists()


@pytest.mark.parametrize('quote',['现金现金','公司公司','机会机会','我们我们','嗯'])
def test_normal_disfluency_is_recorded_but_does_not_reject_untouched_speech(tmp_path,quote):
    text='原话：'+quote+'。'
    reply=dict(issues=[dict(sentence_id=0,suspect_quote=quote,kind='unintelligible_term',reason='不够流畅')],explanation='口吃')
    proof=A.review(text,'嘉宾','model',lambda *a:review_json(reply),tmp_path/'audit.json')
    assert proof['passed'] and proof['issues']==[]
    assert proof['ignored_style_objections'][0]['suspect_quote']==quote
    assert proof['transcript_sha256']==A.text_digest(text)


@pytest.mark.parametrize('quote',['不不','一万一万','未买未买','道琼市指数道琼市指数'])
def test_repetition_cannot_waive_negation_number_or_unrecognized_term(quote):
    assert not A.ordinary_disfluency(quote)


def test_unbound_suspect_quote_cannot_become_rejection_evidence(tmp_path):
    reply=dict(issues=[dict(sentence_id=0,suspect_quote='原文没有',kind='unintelligible_term',reason='坏词')],explanation='疑点')
    with pytest.raises(ValueError):A.review('这里有原话。','嘉宾','model',lambda *a:review_json(reply),tmp_path/'audit.json')


def test_transcript_issue_is_not_a_duplicate_video_due_to_quoted_word_repeat():
    from production_diagnostics import failure_category
    assert failure_category('原始ASR存在影响理解的疑点：重复两个字')=='asr_transcript'


def test_audit_prompt_distinguishes_spoken_choices_and_metaphors_without_waiving_a_real_issue(tmp_path):
    prompts=[]
    text='我们拥抱这个行业。原词是道琼市指数。'
    def call(prompt,schema):
        prompts.append(prompt)
        return review_json(dict(issues=[dict(sentence_id=1,suspect_quote='道琼市指数',
            kind='unintelligible_term',reason='专名错写影响理解')],explanation='具体专名需复核'))
    proof=A.review(text,'嘉宾','model',call,tmp_path/'audit.json')
    assert '明确的备选比例' in prompts[0] and '泛指少量' in prompts[0]
    assert '真正不认识的行业词' in prompts[0]
    assert not proof['passed'] and proof['issues'][0]['suspect_quote']=='道琼市指数'


def test_old_style_audit_cache_requires_new_actual_review(tmp_path):
    path=tmp_path/'audit.json';text='企业现金流充足。';calls=[]
    path.write_text(review_json(dict(version=2,transcript_sha256=A.text_digest(text),
        speaker='嘉宾',model='model',issues=[],passed=True)))
    def call(prompt,schema):
        calls.append(1)
        return review_json(dict(issues=[],explanation='已按当前规范重新核对'))
    proof=A.review(text,'嘉宾','model',call,path)
    assert calls==[1] and proof['version']==4 and not proof['audio_verified']


def test_valid_negative_issue_survives_misclassified_extra_issue(tmp_path):
    text='林元谈投资。否则叫剁胳膊剁腿。'
    reply=dict(issues=[
        dict(sentence_id=0,suspect_quote='林元',kind='unintelligible_term',reason='人名存在识别疑点'),
        dict(sentence_id=1,suspect_quote='剁胳膊剁腿',kind='ambiguous_number_or_negation',reason='普通比喻')],
        explanation='人名需核实，比喻不属于数字疑点')
    calls=[]
    proof=A.review(text,'林园','model',lambda *a:calls.append(a) or review_json(reply),tmp_path/'audit.json')
    assert len(calls)==1 and not proof['passed']
    assert proof['issues'][0]['suspect_quote']=='林元'
    assert proof['invalid_issue_evidence'][0]['suspect_quote']=='剁胳膊剁腿'
    assert not proof['audio_verified']


def test_invalid_only_classification_never_becomes_a_pass(tmp_path):
    reply=dict(issues=[dict(sentence_id=0,suspect_quote='剁胳膊剁腿',kind='ambiguous_number_or_negation',
        reason='普通比喻')],explanation='没有数字')
    calls=[]
    with pytest.raises(ValueError,match='数字或否定'):
        A.review('否则叫剁胳膊剁腿。','林园','model',lambda *a:calls.append(a) or review_json(reply),tmp_path/'audit.json')
    assert len(calls)==2 and not (tmp_path/'audit.json').exists()


def test_old_policy_negative_cache_is_not_reused_and_source_is_untouched(tmp_path):
    path=tmp_path/'audit.json';text='几块钱的是五六块钱。';calls=[]
    path.write_text(review_json(dict(version=4,transcript_sha256=A.text_digest(text),
        speaker='林园',model='model',issues=[dict(suspect_quote='五六块钱')],passed=False)))
    def call(prompt,schema):
        calls.append(prompt)
        assert '不得凭空另造' in prompt and '截断数值' in prompt
        return review_json(dict(issues=[],explanation='原样保留口语范围，不声称核实音频'))
    proof=A.review(text,'林园','model',call,path)
    assert len(calls)==1 and proof['passed'] and proof['audio_verified'] is False
    assert proof['transcript_sha256']==A.text_digest(text)
    assert proof['spoken_range_policy_version']==A.SPOKEN_RANGE_POLICY_VERSION
    A.review(text,'林园','model',lambda *a:pytest.fail('Current policy cache ignored'),path)


def test_range_prompt_never_waives_a_returned_numeric_or_name_issue(tmp_path):
    text='几块钱的是五六块钱。后面提到了TCATCA。'
    reply=dict(issues=[dict(sentence_id=0,suspect_quote='五六块钱',
        kind='ambiguous_number_or_negation',reason='待核对数字'),
        dict(sentence_id=1,suspect_quote='TCATCA',kind='unintelligible_term',reason='乱码词')],
        explanation='保留实际负面证据，不能以范围规则免审数字')
    proof=A.review(text,'林园','model',lambda *a:review_json(reply),tmp_path/'audit.json')
    assert not proof['passed'] and len(proof['issues'])==2
    assert not proof['ignored_style_objections']


@pytest.mark.parametrize('disavowal',['并非识别错误','非识别错误','不是识别污染','不构成识别疑点',
    '此处无具体识别污染，无需修正','未发现实际识别错误','没有明确的识别疑点','不存在任何识别污染',
    '未构成识别污染','故此项暂不列为错误','此处不算识别错误'])
def test_self_disavowed_numeric_issue_requires_new_independent_decision(tmp_path,disavowal):
    text='几块钱的是五六块钱。';calls=[]
    def call(prompt,schema):
        calls.append(prompt)
        assert list(schema['properties'])==['verdict','issues','explanation']
        if len(calls)==1:
            return review_json(dict(issues=[dict(sentence_id=0,suspect_quote='五六块钱',
                kind='ambiguous_number_or_negation',reason='正常口语范围，'+disavowal)],explanation='无污染'))
        assert '明确否认识别错误' in prompt
        return review_json(dict(issues=[],explanation='重审后未发现实际文字识别疑点'))
    proof=A.review(text,'林园','model',call,tmp_path/'audit.json')
    assert len(calls)==2 and proof['passed'] and not proof['audio_verified']
    assert proof['transcript_sha256']==A.text_digest(text)


def test_repeated_self_disavowal_fails_closed_not_auto_pass(tmp_path):
    reply=dict(issues=[dict(sentence_id=0,suspect_quote='五六块钱',
        kind='ambiguous_number_or_negation',reason='正常口语范围，并非识别错误。')],explanation='无污染')
    calls=[]
    with pytest.raises(ValueError,match='明确否认识别错误'):
        A.review('几块钱的是五六块钱。','林园','model',
                 lambda *a:calls.append(a) or review_json(reply),tmp_path/'audit.json')
    assert len(calls)==2 and not (tmp_path/'audit.json').exists()


def test_real_corrupt_term_survives_an_extra_self_disavowed_issue(tmp_path):
    reply=dict(issues=[
        dict(sentence_id=0,suspect_quote='TCATCA',kind='unintelligible_term',reason='公司名乱码'),
        dict(sentence_id=1,suspect_quote='五六块钱',kind='ambiguous_number_or_negation',
             reason='正常范围，并非识别错误')],explanation='保留真实公司名疑点')
    proof=A.review('TCATCA是后来的。几块钱的是五六块钱。','林园','model',
                   lambda *a:review_json(reply),tmp_path/'audit.json')
    assert not proof['passed'] and [i['suspect_quote'] for i in proof['issues']]==['TCATCA']
    assert proof['invalid_issue_evidence'][0]['suspect_quote']=='五六块钱'


def test_real_corrupt_term_keeps_initial_protocol_without_retry(tmp_path):
    calls=[]
    def call(prompt,schema):
        calls.append(prompt)
        assert list(schema['properties'])==['verdict','issues','explanation']
        return review_json(dict(issues=[dict(sentence_id=0,suspect_quote='道琼市指数',
            kind='unintelligible_term',reason='专名错写需核实')],explanation='真实具体错词'))
    proof=A.review('道琼市指数影响投资。','林园','model',call,tmp_path/'audit.json')
    assert len(calls)==1 and not proof['passed']


@pytest.mark.parametrize('reason',[
    '并非已知企业名称，疑似识别错误',
    '不存在此专有名词，具体识别污染需核实',
    '不是普通口语范围，而是数字相互矛盾',
    '无明确单位，数字含义不明',
])
def test_true_contamination_reason_is_not_mistaken_for_a_no_error_statement(reason):
    assert not A.NO_CONTAMINATION.search(reason)


def test_financial_homophone_requires_audio_before_reusing_cached_clear(tmp_path):
    text='买医药，特别是三大病。我们就重点投掷这三大病的预防。'
    path=tmp_path/'audit.json'
    path.write_text(json.dumps(dict(version=A.VERSION,transcript_sha256=A.text_digest(text),
        speaker='林园',model='test',spoken_range_policy_version=A.SPOKEN_RANGE_POLICY_VERSION,
        verdict='clear',issues=[])))
    out=A.review(text,'林园','test',lambda *args:pytest.fail('do not guess'),path)
    assert not out['passed'] and not out['audio_verified']
    assert out['issues'][0]['quote']=='重点投掷这'
    assert '投资' not in path.read_text()


def test_disputed_return_verb_needs_audio_and_preserves_exact_source_range(tmp_path):
    phrase='十倍，给你震了'
    text='我就去买了那些美国的金融股、保险银行。你回头一看，都是最少'+phrase+'。'
    result=A.review(text,'林园','test',lambda *a:pytest.fail('no free-form correction'),tmp_path/'audit.json')
    assert not result['passed'] and not result['audio_verified']
    issue,=result['issues']
    assert issue['quote']==issue['suspect_quote']==phrase
    assert '挣' not in json.dumps(result,ensure_ascii=False)


@pytest.mark.parametrize('text',['这是十倍，给你震了。','股票涨了十倍，给你挣了。','投资回报率十倍，给你震撼了。'])
def test_other_context_still_requires_normal_review(tmp_path,text):
    class OriginalReview(Exception):pass
    def read(*args):raise OriginalReview
    with pytest.raises(OriginalReview):
        A.review(text,'林园','test',read,tmp_path/'audit.json')
