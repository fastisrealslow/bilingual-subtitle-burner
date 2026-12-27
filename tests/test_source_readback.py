from pathlib import Path
import hashlib
import json
import sys
import wave
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as pc
import source_readback as sr

Q = '她过去在外地工作，现在已经搬回来了。'
ROWS = [dict(start=4.,end=25.,text=Q)]
ISSUES = [dict(quote=Q,reason='口语代词')]


def readings(q=Q):
    return [dict(i=0,pad=p,lo=(4-p)*16000,hi=(25+p)*16000,hash=str(p)*64,
                 sv=q,para=q.replace('她','他')) for p in (1,3)]


def test_phonetic_only():
    obs=readings()
    assert sr.corroborated(ROWS,ISSUES,obs)
    assert sr.repairs(ROWS,ISSUES,obs)==(ROWS,[])
    obs[0]['sv']='她过去在外地工作，现在没有搬回来。'
    assert not sr.corroborated(ROWS,ISSUES,obs)


@pytest.mark.parametrize('field,value',[('hash','3'*64),('pad',3),('i',2),('hi',10),('lo',17)])
def test_clock_or_repeated_evidence(field,value):
    obs=readings()
    obs[0][field]=value
    assert not sr.corroborated(ROWS,ISSUES,obs)


@pytest.mark.parametrize('q,why',[
    ('公司增长百分之十以后才有机会。','断句'),('老师让她卖出以后再看看情况。','口语'),
    ('她今年已经工作十五年了。','重复'),(Q,'人名有误'),(Q,'否定方向'),(Q,'不明确的说话人')])
def test_material_disputes_need_other_evidence(q,why):
    assert not sr.corroborated([dict(ROWS[0],text=q)],[dict(quote=q,reason=why)],readings(q))


def test_missing_ambiguous_or_unrelated():
    assert not list(sr.windows(ROWS*2,ISSUES))
    assert not sr.corroborated(ROWS,ISSUES+[dict(quote='另一句',reason='错字')],readings())
    assert not sr.corroborated(ROWS,ISSUES,readings()[:1])


def test_actual_pcm_must_match(monkeypatch,tmp_path):
    src=tmp_path/'source'
    src.write_bytes(b'original')
    sha=hashlib.sha256(src.read_bytes()).hexdigest()
    def convert(cmd,**kw):
        with wave.open(cmd[-1],'wb') as w:
            w.setparams((1,2,16000,0,'NONE',''))
            w.writeframes(b'\0\0'*480000)
    monkeypatch.setattr(sr.subprocess,'run',convert)
    chunks=tmp_path/'asr_raw_chunks.json'
    chunks.write_text(json.dumps([dict(source_pcm_sha256='a'*64)]))
    for digest in [sha,'b'*64]:
        with pytest.raises(ValueError):
            sr.observe(src,ROWS,ISSUES,tmp_path,digest,lambda _:pytest.fail('waived mismatch'))
    chunks.write_text(json.dumps([dict(source_pcm_sha256=hashlib.sha256(bytes(960000)).hexdigest())]))
    monkeypatch.setattr(sr,'_decode',lambda wav,obs,root:None)
    result=sr.observe(src,ROWS,ISSUES,tmp_path,sha,lambda _:None)
    assert [o['lo'] for o in result['obs']]==[48000,16000]


def exercise(monkeypatch,tmp_path,*,passed=True,stamp=True,reject=False,complete=True):
    digest=sr.text_digest(Q)
    monkeypatch.setattr(pc,'automatic_only',lambda:True)
    first=pc.VisualQualityError('待复听')
    first.audio_objection=dict(audio_issues=ISSUES,transcript_sha256=digest,
        standalone_opening=complete,complete_argument=True,reasoning_present=True,natural_ending=True)
    def dispute(*a):
        raise first
    def independent(*a):
        return dict(transcript_sha256=digest if stamp else 'stale',passed=passed,
                    issues=[] if passed else ISSUES)
    def review(*a,**kw):
        assert kw['readback_context']==ISSUES
        if not passed or not stamp or not complete:
            pytest.fail('independent rejection bypassed')
        if reject:
            raise pc.VisualQualityError('复查仍有争议')
        return dict(version=pc.editorial.VERSION,summary='工作和搬家',transcript_sha256=digest,
                    issues=[],standalone_opening=True,complete_argument=True,reasoning_present=True,
                    natural_ending=True,requires_audio_review=False)
    monkeypatch.setattr(pc,'argument_record_for_render',dispute)
    monkeypatch.setattr(pc,'_independent_transcript',independent)
    monkeypatch.setattr(pc,'review_complete_argument',review)
    monkeypatch.setattr(sr,'observe',lambda *a:dict(sha='f'*64,pcm='a'*64,transcript_sha256=digest,obs=readings()))
    return pc._argument_with_readback(None,ROWS,[dict(start=0,end=0)],'嘉宾','',tmp_path,'',
                                     dict(passed=True,source_sha256='f'*64),[0])


def test_requires_fresh_review_and_independent_approval(tmp_path,monkeypatch):
    result=exercise(monkeypatch,tmp_path)
    assert not pc.editorial.review_error(result)
    assert result['transcript_audit']['passed']
    assert result['source_readback']['transcript_sha256']==sr.text_digest(Q)
    assert json.loads((tmp_path/'asr_recheck.json').read_text())['first']['audio_issues']==ISSUES


@pytest.mark.parametrize('bad',[dict(passed=False),dict(stamp=False),dict(reject=True),dict(complete=False)])
def test_single_pass_not_enough(tmp_path,monkeypatch,bad):
    with pytest.raises(pc.VisualQualityError) as exc:
        exercise(monkeypatch,tmp_path,**bad)
    assert exc.value.story_asr_issues


def test_never_reinterpret_a_different_quality_failure(tmp_path,monkeypatch):
    def reject(*a):
        raise pc.VisualQualityError('不是完整回答')
    monkeypatch.setattr(pc,'argument_record_for_render',reject)
    monkeypatch.setattr(pc,'_independent_transcript',lambda *a:pytest.fail('not an ASR failure'))
    with pytest.raises(pc.VisualQualityError,match='不是完整回答'):
        pc._argument_with_readback(None,ROWS,[dict(start=0,end=0)],'林园','',tmp_path,'',{},[0])


@pytest.mark.parametrize('q',['其实这家公司根本不赚钱。','我的意思就是要买这家公司的股票。'])
def test_single_character_direction(q):
    assert not sr.corroborated([dict(ROWS[0],text=q)],[dict(quote=q,reason='口语')],readings(q))


def test_scope_is_suspect_not_sentence():
    from test_audio_consensus import sample
    rows,obs=sample()
    item=dict(quote=rows[1]['text'],suspect_quote='方发',reason='口语')
    assert sr.repairs(rows,[item],obs)[1][0]['display']=='法'
    for modified in (dict(item,suspect_quote='大家'),dict(item,reason='疑似人名')):
        assert not sr.repairs(rows,[modified],obs)[1]


def test_crossing_sentence_requires_a_separate_matching_audio_pair():
    rows=[dict(start=1.,end=2.,text='开始。'),dict(start=2.,end=3.,text='接着说。'),
          dict(start=4.,end=15.,text=Q[:6]),dict(start=15.,end=25.,text=Q[6:])]
    obs=[dict(r,i=2,sentence_end=4) for r in readings()]
    assert not sr.corroborated(rows,ISSUES,readings())
    assert sr.corroborated(rows,ISSUES,obs)
    obs[0]['hi']-=1
    assert not sr.corroborated(rows,ISSUES,obs)


@pytest.mark.parametrize('change', ['none','audio','unknown','raw','audit','weak','value','negative','name','missing','ambiguous'])
def test_restart_is_only_for_confirmed_speech(change):
    term={'value':'三三个月','negative':'没没有听见'}.get(change,'看看这个东西')
    q='有机会的时候大家'+term+'就明白了。'
    rows=[dict(ROWS[0],text=q)]
    obs=readings(q)
    reason=f'「{term}」口语重复，不影响整体理解。'
    if change=='name':reason+='但有疑似人名。'
    if change=='weak':reason='重复发音。'
    if change=='audio':obs[0]['para']=q.replace(term,term[1:])
    if change=='ambiguous':obs[1]['sv']=q+q
    if change=='missing':obs.pop()
    proof=dict(issues=[q],audio_issues=[dict(quote=q,reason=reason)],model_requires_audio_review=False)
    if change=='raw':proof['model_requires_audio_review']=True
    if change=='unknown':del proof['model_requires_audio_review']
    audit=dict(passed=True,issues=[],verdict='clear',model_verdict='clear')
    if change=='audit':audit.update(model_verdict='needs_audio',minor_issues=[{'reason':'不确定'}])
    assert bool(sr.confirmed_restarts(rows,proof,audit,obs))==(change=='none')


def test_raw_model_verdict_cannot_be_lost(monkeypatch,tmp_path):
    q='比如大家都知道的那个故事，你再读读这个故事就能明白了。'
    rows=[dict(ROWS[0],text=q)]
    item=dict(quote=q,reason='「读读这个故事」是口语重复，不影响整体理解')
    proof=dict(standalone_opening=True,complete_argument=True,reasoning_present=True,
        natural_ending=True,requires_audio_review=True,model_requires_audio_review=False,
        audio_issues=[item],issues=[q],summary='重读故事有助于理解',version=pc.editorial.VERSION,
        transcript_sha256=sr.text_digest(q))
    audit=dict(passed=True,issues=[],model_verdict='clear',verdict='clear',transcript_sha256=sr.text_digest(q))
    error=pc.VisualQualityError('pending')
    error.audio_objection=proof
    monkeypatch.setattr(sr,'observe',lambda *a:dict(sha='a'*64,pcm='b'*64,obs=readings(q),transcript_sha256=sr.text_digest(q)))
    result=pc._resolve_audio(None,rows,[dict(start=0,end=0)],'林园','',tmp_path,'',
                             dict(passed=True,source_sha256='a'*64),error,audit)
    assert result['source_readback']['decision']=='confirmed_restart'
    assert result['issues']==[] and not pc.editorial.review_error(result)
    assert result['transcript_sha256']==sr.text_digest(q)
    assert proof['requires_audio_review'] and proof['issues']==[q]
    assert json.loads((tmp_path/'asr_recheck.json').read_text())['first']==proof


@pytest.mark.parametrize('detail,accepted', [
    ("存在'看'与'会看'的歧义", True),
    ('「看」和「会看」之间的歧义', True),
    ('仍有歧义', False),
    ('“看”和“会想”的歧义', False),
    ('“说”和“会说”的歧义', False),
    ('“看”和“会看”的歧义，另有歧义', False),
    ('“看”和“会看”的歧义，含义不同', False),
    ('“看”和“会看”的歧义，缺失条件', False),
    ('“看”和“会看”的歧义，否定方向不明', False),
])
def test_restart_only_when_both_fragments_are_spoken(detail,accepted):
    q='在这个时候我们大家看会看得很清楚。'
    rows=[dict(ROWS[0],text=q)]
    reason=f'「看会看得很清楚」疑似口吃，{detail}，不影响整体理解。'
    proof=dict(issues=[q],audio_issues=[dict(quote=q,reason=reason)],model_requires_audio_review=False)
    audit=dict(passed=True,issues=[],verdict='clear',model_verdict='clear')
    obs=readings(q)
    assert bool(sr.confirmed_restarts(rows,proof,audit,obs)) is accepted
    obs[1]['para']=q.replace('看会看','会看')
    assert not sr.confirmed_restarts(rows,proof,audit,obs)


@pytest.mark.parametrize('bad',['none','model','second','clock','different','risk','warning','changed','ambiguous'])
def test_repeated_word_requires_clear_completion_and_consensus(bad):
    word='减持' if bad=='risk' else '经验'
    q='这里说的是平时积累的'+word*2+'，后来我们一直都记在心里。'
    reason='「'+word*2+'」重复，不影响理解，无需听音复核。'
    if bad=='warning':reason+='但风险没有说清。'
    rows=[dict(ROWS[0],text=q)]
    proof=dict(issues=[q],audio_issues=[dict(quote=q,reason=reason)],model_requires_audio_review=bad=='model')
    audit=dict(passed=True,issues=[],verdict='clear',model_verdict='clear')
    if bad=='second':audit['model_verdict']='needs_audio'
    stumble={'ambiguous':'经不验','changed':'经历'}.get(bad,'经呀验')
    obs=readings(q.replace(word*2,stumble+word+'嗯'))
    if bad=='clock':obs[1]['lo']-=1
    if bad=='different':obs[1]['para']=q
    result=sr.confirmed_restarts(rows,proof,audit,obs)
    assert bool(result)==(bad=='none')
    if result:
        assert result[0]['reads']==4
        assert rows[0]['text']==q and proof['issues']==[q]
