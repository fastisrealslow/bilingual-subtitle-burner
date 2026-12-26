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

