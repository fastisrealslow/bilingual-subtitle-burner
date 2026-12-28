import sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import answer_prefix as ap
from transcript_impact import generic_role


def test_no_internal_splice_or_cut_before_exception(monkeypatch):
    monkeypatch.setattr(ap,'MIN_SECONDS',20)
    monkeypatch.setattr(ap,'boundary_error',lambda *args:None)
    monkeypatch.setattr(ap,'transcript_integrity_error',lambda text:None)
    rows=[dict(start=0,end=10,text='请问您平常怎么学习？'),
          dict(start=10,end=40,text='我每天先看报纸，接着就是挑两本喜欢的书看一看。我从小就是这样，每天都看一会儿。'),
          dict(start=41,end=53,text='然后那个张先生也来了。')]
    issues=[dict(quote=rows[-1]['text'],suspect_quote='张先生')]
    answer=dict(reason='第一问的办法和细节均已讲清，随后提到了其他人。',
                complete=True,same_meaning=True,all_conditions=True,speaker_clear=True,end=1)
    def run(**opts):return ap.propose(rows,issues,lambda *_:json.dumps(dict(answer,**opts)))
    assert run()['end']==1
    for k in ['complete','same_meaning','all_conditions','speaker_clear']:
        assert not run(**{k:False})
    for bad in [-1,2,True]:
        assert not run(end=bad)
    assert not ap.endpoints(rows,issues+[dict(quote=rows[0]['text'],suspect_quote='请问')])
    rows[-1]['text']='但是'+rows[-1]['text']
    assert not run()
    assert not ap.endpoints(rows,[dict(quote='别处',suspect_quote='别')])


def test_indexed_whole_objection_requires_exact_sentence_and_context(monkeypatch):
    monkeypatch.setattr(ap,'MIN_SECONDS',20)
    rows=[dict(start=0,end=4,text='请问您是怎么学习会计知识的？'),
          dict(start=5,end=29,text='我每天先看报纸，接着就是挑两本喜欢的书看一看。我从小就是这样，每天都看一会儿。'),
          dict(start=30,end=36,text='然后那个李先生也来了。')]
    item=dict(quote=rows[2]['text'],sentence_id=3,reason='后文称谓需核实')
    def stops(**change):
        return ap.endpoints(rows,[dict(item,**change)])
    assert stops()==[1]
    for bad in [dict(sentence_id=2),dict(sentence_id=True),dict(quote='李先生也来了。'),
                dict(reason=' '),dict(suspect_quote=''),dict(quote_binding='sentence_context_only')]:
        assert not stops(**bad)
    verdict=dict(reason='第一问已经完整回答，后续人名不影响这段学习经历。',
                 complete=True,same_meaning=True,all_conditions=True,speaker_clear=True,end=1)
    def run(**opts):
        return ap.propose(rows,[item],lambda *a:json.dumps(dict(verdict,**opts)))
    assert run()['end']==1
    for field in ['complete','same_meaning','all_conditions','speaker_clear']:
        assert not run(**{field:False})
    for suffix in [item['quote'],'但有一个例外。','我说错了。','只有这个条件成立才可以。']:
        assert not ap.endpoints(rows+[dict(start=38,end=40,text=suffix)],[item])


def test_role_must_be_generic_and_repeated():
    def test(q,tail='他测算了一下。',r='疑似将人名或职位识别错误'):
        return generic_role(dict(sentence_id=0,quote=q+'，有人不认同。',suspect_quote=q,reason=r),[q,tail])
    assert test('但是也有行业分析师测算')
    assert not test('张先生测算')
    assert not test('首席测算','后来他没有说过。')
    assert not test('行业分析师测算',r='误认人名或职位，单位错误')


def test_retry_rechecks_the_absolute_answer_against_stock(monkeypatch):
    import historical_sections as hist
    monkeypatch.setattr(ap,'boundary_error',lambda *a:None)
    monkeypatch.setattr(ap,'propose',lambda *a:dict(start=0,end=1))
    monkeypatch.setattr(hist,'fingerprint',lambda text:{})
    c=[dict(start=i*10,end=i*10+9,text='原文。') for i in range(6)]
    p=dict(start=0,end=3,selection_method='source_question_answer_v2')
    stock=dict(updated_at=200,artifacts=[dict(expires_at='2035',parts=[])])
    def run(**change):
        return ap.recover(c,2,5,dict(p,**change),[{}],'a'*64,'https://example.org/1',
                          dict(published={'x':{'bvid':'BVabc'}}),stock,220,None)
    assert run()['end']==1
    assert not run(end=2) and not run(story_selection=True) and not run(prefix_review={'end':2})
    stock['artifacts'][0]['parts']=[dict(source_sha256='a'*64,status='verified',segments=[dict(start=25,end=29)])]
    assert not run()
    stock['updated_at']=300
    assert not run()


def test_handoff_requires_prior_thanks_and_fresh_question(monkeypatch):
    monkeypatch.setattr(ap,'MIN_SECONDS',20)
    monkeypatch.setattr(ap,'transcript_integrity_error',lambda text:None)
    rows=[dict(start=0,end=10,text='这是上一问。谢谢林总的回答。'),
          dict(start=10,end=20,text='下一位投资者想问一下，您看书吗？'),
          dict(start=21,end=90,text='天天看。')]
    assert ap.after_handoff(rows)['start']==1
    for t in ['上一个问题。','但是还有风险。','上一问呢？谢谢林总的回答。']:
        rows[0]['text']=t
        assert not ap.after_handoff(rows)


def test_host_change_needs_independent_context_and_unchanged_conclusion(monkeypatch):
    import answer_unit as u
    monkeypatch.setattr(u,'MIN_SECONDS',20)
    monkeypatch.setattr(u,'boundary_error',lambda *a:None)
    monkeypatch.setattr(u,'transcript_integrity_error',lambda *a:None)
    rows=[dict(start=10,end=16,text='您能不能举个例子？'),
          dict(start=16,end=41,text='举一个例子，你想这就说明需求下降了，所以我认为不行。'),
          dict(start=42,end=58,text='好，那接下来我想问另一个嘉宾。')]
    approved=dict(reason='原先的问题已经完整作答，后面是下一个嘉宾的话题。',choice=0,guest_clear=True,
                  whole_thought=True,same_meaning=True,all_qualifications=True,no_missing_context=True)
    def run(**v):return u.independent(rows,0,2,lambda *_:json.dumps(dict(approved,**v)))
    assert run()['end']==1
    for k,v in approved.items():
        if v is True:assert not run(**{k:False})
    assert not run(choice=-1) and not run(choice=True)
    rows[-1]['text']='但是有一个前提，那就是消费仍然在减少。'
    assert not run()


def test_new_subject_requires_explicit_handoff_and_question(monkeypatch):
    import answer_unit as u
    monkeypatch.setattr(u,'MIN_SECONDS',20)
    monkeypatch.setattr(u,'boundary_error',lambda *a:None)
    monkeypatch.setattr(u,'transcript_integrity_error',lambda *a:None)
    def options(tail):
        rows=[dict(start=0,end=9,text='您怎么了解一家公司的生意？'),
              dict(start=9,end=32,text='我会自己去看消费，最重要的是亲自去。'),
              dict(start=33,end=55,text=tail)]
        return u.alternatives(rows,0,2)
    assert options('我们再聊聊另外一个话题。您平常读什么书？')
    for tail in ['我们再聊聊另外一个话题。','不过还有另一个问题，这个判断有什么前提？',
                 '如果换一个行业，这个结论还成立吗？','我们再谈谈这个问题，风险在哪里？']:
        assert not options(tail)


def test_measured_guest_cut_must_follow_a_reviewed_conclusion(monkeypatch):
    monkeypatch.setattr(ap,'MIN_SECONDS',20)
    monkeypatch.setattr(ap,'boundary_error',lambda *a:None)
    monkeypatch.setattr(ap,'transcript_integrity_error',lambda *a:None)
    rows=[dict(start=100,end=111,text='如何看待市场？'),
          dict(start=111,end=135,text='因为有几个原因。总的来说，我的看法没有变化。'),
          dict(start=136,end=161,text='再讲另一个话题。')]
    assert ap.endpoints(rows,[],picture_limit=146)==[1]
    for v in (None,120,135,161,float('nan')):
        assert not ap.endpoints(rows,[],picture_limit=v)
    rows[-1]['text']='但是还需要一个前提。'
    assert not ap.endpoints(rows,[],picture_limit=146)
