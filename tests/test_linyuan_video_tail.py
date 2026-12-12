from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from video_tail import eligible_prefix


def sample():
    return ([dict(start=.24,end=27,text='以前只注重融资。'),
             dict(start=27.24,end=50.94,text='那没有办法比的。'),
             dict(start=53.28,end=55.32,text='我非常期待那一个时刻的到。')],
            [dict(codec_type='video',nb_frames='1657',start_time='0',duration='55.233333',
                  avg_frame_rate='30/1',r_frame_rate='30/1'),
             dict(codec_type='audio',start_time='0',duration='55.357007')])


def test_real_clock_bounds():
    c,t=sample()
    proof=eligible_prefix(c,t,20)
    assert proof['keep']==2 and proof['candidate_end']==50.94
    assert len(c)==3 and c[-1]['end']==55.32


def test_do_not_guess_or_change_unrelated_clocks():
    for edit in [dict(start_time='0.04'),dict(r_frame_rate='60/1'),
                 dict(duration='54.900'),dict(nb_frames='1659',duration='55.3')]:
        c,t=sample()
        t[0].update(edit)
        assert eligible_prefix(c,t,20) is None
    for audio in ['56.00','55.245']:
        c,t=sample()
        t[1]['duration']=audio
        assert eligible_prefix(c,t,20) is None


def test_never_cut_mid_sentence_or_leave_unanswered_question():
    for text in ['那么，','您怎么看？']:
        c,t=sample()
        c[1]['text']=text
        assert eligible_prefix(c,t,20) is None
    c,t=sample()
    assert eligible_prefix(c,t,51) is None
    c[2]['start']=50
    assert eligible_prefix(c,t,20) is None
