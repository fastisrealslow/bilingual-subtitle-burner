import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from story_turn import recover, sentence_edge
from publishing_experiment import VERSION,digest
from story_replay import task


@pytest.fixture(autouse=True)
def daily_limit(monkeypatch):
    import story_turn
    from editorial_policy import DURATION_POLICIES
    monkeypatch.setattr(story_turn,"MIN_SECONDS",DURATION_POLICIES["reference_v1"])


def example():
    parts=['你觉得茅台现在的估值怎么样？','此前的某个错词。','你后来还买入茅台了吗？',
           '我以前就买过茅台。','后来一直持有。','一半是以前买的。','那您觉得别的股票呢？','另一个错词。']
    rows=[dict(start=i*7,end=i*7+6,text=t) for i,t in enumerate(parts)]
    claim=dict(version=VERSION,subject_quote=parts[0],event_quote=parts[4],detail_quote=parts[5],
               kind='company_case',transcript_sha256=digest(''.join(parts)))
    return rows,dict(start=0,end=len(rows)-1,story_selection=claim,selection_method='source_question_answer_v2')


def test_complete_question_preserves_event_and_detail():
    rows,p=example()
    result,pick=recover(rows,p,[{'suspect_quote':'错词'}])
    assert result==rows[2:6]
    assert pick['story_selection']['subject_quote']==rows[2]['text']
    for key in ('event_quote','detail_quote'):
        assert pick['story_selection'][key]==p['story_selection'][key]
    assert pick['story_selection']['transcript_sha256']==digest(''.join(r['text'] for r in result))
    assert task('ly-story-replay-b41816afd9-r3')==task('ly-story-replay-b41816afd9')


@pytest.mark.parametrize('bad',['不存在','持有','一半','茅台','买过'])
def test_no_splice_through_fault_or_changed_transcript(bad):
    rows,p=example()
    assert not recover(rows,p,[{'suspect_quote':bad}])
    rows[-1]['text']='不同内容。'
    assert not recover(rows,p,[{'suspect_quote':'错词'}])


def test_exact_pause_or_no_split():
    row=dict(start=1,end=2,text='好。你',caption_chars=[['好',1,1.3],['。',1.3,1.3],['你',1.6,2]])
    part=sentence_edge(row,2)
    assert part['end']==1.3 and part['text']=='好。' and len(part['caption_chars'])==2
    assert not sentence_edge(dict(row,caption_chars=[]),2)
    assert not sentence_edge(dict(row,text='好。您'),2)
    row['caption_chars'][2][1]=1.33
    assert not sentence_edge(row,2)



@pytest.mark.parametrize('later,retain',[
    ('我记得有一年我去调研。',True),
    ('不过我记得有一年我去调研。',False),
    ('这笔投资有一个前提。',False),
    ('我记得风险很大。',False)])
def test_framing_break_only_after_a_finished_answer(later,retain):
    from story_turn import before_cutaway,framing_failure
    rows,p=example()
    rows=rows[2:6]+[dict(start=42,end=47,text=later),dict(start=48,end=54,text='当时我去了贵州看了好几天。')]
    q=dict(p['story_selection'],subject_quote=rows[0]['text'],
           transcript_sha256=digest(''.join(x['text'] for x in rows)))
    p=dict(p,end=5,story_selection=q)
    cut=framing_failure('整段取景预检：源 46.77s，逐帧取景：来源角标无法避开且保留完整人脸，须换取景或素材')
    assert cut==46.77 and framing_failure('无法确认说话人身份') is None
    assert not before_cutaway(rows,p,37)
    result=before_cutaway(rows,p,cut)
    assert bool(result)==retain
    if retain:
        assert result[0]==rows[:4]
        q['detail_quote']=rows[-1]['text']
        assert not before_cutaway(rows,p,cut)


def test_audience_member_is_not_a_company_and_cannot_authorize_forecasts():
    from story_market_subject import market_event
    subject='这位投资者想问一下您：您偏股还是偏债呢？'
    detail='其实没有别的，因为我们对每一个公司要去搞清楚是不容易的。'
    for event,kind in [('我们过去一年买了少量的债。','personal_story'),
                       ('如果我们过去一年买了少量的债。','company_case')]:
        text=subject+event+detail
        pick=dict(start=0,end=0,story_selection=dict(version=VERSION,kind='company_case',
            subject_quote=subject,event_quote=event,detail_quote=detail,transcript_sha256=digest(text)))
        changed=market_event([dict(text=text,start=0,end=33)],pick)
        assert changed['story_selection']['kind']==kind


@pytest.mark.parametrize('bad',['none','warning','unbound','inside','joined','revised','short','repeated'])
def test_complete_followup_between_two_disputed_turns(bad):
    lines=['前面那句指代有误。','现在我们经常讨论什么时候应该做决定。',
           '选择产品的时候怎么判断要继续还是停止呢？',
           '我自己有过这样的经历。','那时我一直拿着没动。','我还留着当年的单据。',
           '好，今天嘉宾分享了这些经历，结尾称谓有误。']
    if bad=='warning':lines[-1]='好，今天嘉宾分享了这些经历，但要注意风险。'
    if bad=='repeated':lines[3]=lines[0]
    rows=[dict(start=i*7,end=i*7+6,text=t) for i,t in enumerate(lines)]
    if bad=='joined':rows[-1]['start']=rows[-2]['end']
    if bad=='short':
        for r in rows:r.update(start=r['start']/2,end=r['end']/2)
    claim=dict(version=VERSION,subject_quote=lines[3],event_quote=lines[4],detail_quote=lines[5],
               kind='personal_story',transcript_sha256=digest(''.join(lines)))
    pick=dict(start=0,end=6,story_selection=claim,selection_method='source_question_answer_v2')
    issues=[dict(quote=lines[0]),dict(quote=lines[-1])]
    if bad=='unbound':issues[0]['quote']='未出现的另一句。'
    if bad=='inside':issues.append(dict(quote=lines[4]))
    if bad=='revised':rows[0]['text']='修改过的文字。'
    result=recover(rows,pick,issues)
    assert bool(result)==(bad=='none')
    if result:
        assert result[0]==rows[1:-1]
        assert result[1]['story_selection']['transcript_sha256']==digest(''.join(lines[1:-1]))


def test_repeated_followup_retains_whole_first_answer_and_never_deletes_conditions():
    def run(next_question='后来关于这家企业还有了解过吗？',answer='我后来了解过另一家公司。',gap=1.5):
        text=['您是什么时候买过茅台的股票？','我们在十几年前就买过茅台的股票。',
              '我还去他们的生产车间看过好几次。','那后来了解过吗？',next_question,answer]
        rows=[dict(start=i*10,end=i*10+10-gap,text=t) for i,t in enumerate(text)]
        claim=dict(version=VERSION,subject_quote=text[0],event_quote=text[1],detail_quote=text[2],
                   kind='company_case',transcript_sha256=digest(''.join(text)))
        pick=dict(start=0,end=5,story_selection=claim,selection_method='source_question_answer_v2')
        return recover(rows,pick,[dict(quote=answer)])
    retained,pick=run()
    assert len(retained)==3 and pick['end']==2
    assert not run(gap=.1)
    assert not run(next_question='不过您这个说法有个问题。')
    assert not run(next_question='后来又去别的地方看过吗？')
    assert not run(answer='不过刚才我说错了，应该是去年。')
