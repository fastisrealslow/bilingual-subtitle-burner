from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from reviewed_asr_corrections import apply_reviewed_corrections

SHA='1e71077ebd396d55671ba2a1071eb67d2f09471fa441660b71cd2747c2198133'

def transcript(text,t):
    return [dict(text=c,start=t+i*.15,end=t+(i+1)*.15) for i,c in enumerate(text)]

def test_bound_to_interview_and_phrase_time():
    left=transcript('国家的片',1799.58)
    right=transcript('林源总',2018.16)
    raw=left+right
    out,changes=apply_reviewed_corrections(raw,SHA)
    assert ''.join(w['text'] for w in raw)=='国家的片林源总'
    assert ''.join(w['text'] for w in out)=='国家的名片林园总'
    assert out[0]==dict(text='国家的名片',start=left[0]['start'],end=left[-1]['end'])
    assert [w['start'] for w in out[1:]]==[w['start'] for w in right]
    assert {x['timing'] for x in changes}=={'original_phrase_interval','original_character_intervals'}
    assert apply_reviewed_corrections(raw,'0'*64)==(raw,[])

def test_other_occurrences_and_correct_words_untouched():
    raw=transcript('国家的片林源总',600)+transcript('国家的名片',1799.58)+transcript('林园总',2018.16)
    assert apply_reviewed_corrections(raw,SHA)==(raw,[])
