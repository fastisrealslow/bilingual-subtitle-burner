from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from publishing_experiment import digest,VERSION
from story_readback import apply,candidate


def case():
    parts=['你后来还买入茅台了吗？','我以前就买过茅台。','二零一九年以前买的。','后来一直持有。','一半是以前买的。']
    rows=[dict(start=i*7,end=i*7+6,text=t) for i,t in enumerate(parts)]
    rows[2]['caption_chars']=[[ch,14+j*.5,14+(j+1)*.5] for j,ch in enumerate(parts[2])]
    claim=dict(version=VERSION,subject_quote=parts[0],event_quote=parts[3],detail_quote=parts[4],
               kind='company_case',transcript_sha256=digest(''.join(parts)))
    return rows,dict(start=0,end=4,story_selection=claim,selection_method='source_question_answer_v2')


def test_year_modifier_preserves_number_quotes_and_timing():
    rows,p=case()
    assert candidate(rows,p)[-2:]==(8,23)
    proof=dict(quote='二零一九年底以前买的',window=[8,23],pcm16le_16k_padded_sha256='e'*64,sensevoice=2,paraformer=2)
    out,pick,note=apply(rows,p,proof)
    assert out[2]['text']=='二零一九年底以前买的。'
    assert rows[2]['text']=='二零一九年以前买的。'
    assert note['display_time_interpolated']
    assert out[2]['caption_chars'][6][2]==rows[2]['caption_chars'][5][2]
    assert pick['story_selection']['transcript_sha256']==digest(''.join(r['text'] for r in out))
    for change in (dict(window=[9,23]),dict(quote='二零一八年底以前买的'),dict(paraformer=1),
                   dict(sensevoice=0),dict(pcm16le_16k_padded_sha256='')):
        assert not apply(rows,p,dict(proof,**change))
    p['story_selection']['detail_quote']=rows[2]['text']
    assert not apply(rows,p,proof)


def test_dated_answer_can_replace_only_generic_measure_evidence():
    from story_readback import dated_detail
    def evaluate(detail='产品数量并不多。',event='后来我一直持有。',middle='当时就买了。',hits=2):
        subject='长江电力什么时候买的？'
        date='二零一九年底以前买的。'
        rows=[dict(start=i*7,end=i*7+6,text=q) for i,q in enumerate((subject,date,middle,event,detail))]
        claim=dict(kind='company_case',subject_quote=subject,event_quote=event,detail_quote=detail,
                   transcript_sha256=digest(''.join(c['text'] for c in rows)))
        pick=dict(start=0,end=4,selection_method='source_question_answer_v2',story_selection=claim)
        note=dict(cue_start=7,quote=date[:-1],sensevoice=2,paraformer=hits)
        result=dated_detail(rows,pick,note)
        assert result['story_selection']['event_quote']==event
        assert result['story_selection']['transcript_sha256']==claim['transcript_sha256']
        assert pick['story_selection']['detail_quote']==detail
        return result['story_selection']['detail_quote']==date and note['previous_detail_quote']==detail
    assert evaluate()
    assert not evaluate(middle='那另一家呢？')
    assert not evaluate(event='我也没有记下来。')
    assert not evaluate(detail='理由是水电站的经营稳定。')
    assert not evaluate(hits=1)


def test_title_draft_requires_original_date_and_action_in_guest_turn():
    from story_readback import dated_drafts
    units=['格力是什么时候买的？','说到格力。','最后一次买是什么时候？','二零一七年底以前买的。','后来一直满仓持有。']
    claim=dict(kind='company_case',subject_quote=units[0],event_quote=units[-1],
               detail_quote=units[3],transcript_sha256=digest(''.join(units)))
    def run(ids,rows=units):
        schema=dict(properties=dict(c_candidates={},b_focus=dict(properties=dict(
            b_evidence_ids=dict(items=dict(enum=ids))))))
        return dated_drafts(claim,rows,schema,'林园')
    draft=run([1,3,4])
    assert draft['b_focus']['b_evidence_ids']==[1,3,4]
    assert len(draft['c_candidates'])==3 and all('格力' in c['title'] and '年底以前' in c['title'] for c in draft['c_candidates'])
    assert not any('数量' in c['title'] for c in draft['c_candidates'])
    for missing in ([1,4],[3,4],[1,3],[]):assert not run(missing)
    assert not run([1,3,4],units+['后来又卖了。'])
    assert not dated_drafts(claim,units,dict(properties=dict(reviews={})), '林园')
