from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_selection as s


def rows():
    return [dict(text=t,start=i*5,end=i*5+4) for i,t in enumerate([
        '那如果我们不用药是不是更好？','那可不，那是想象不可能。','需要帅小伙儿。',
        '好，我们为葛总争取一下，葛总手举的最高了啊。','我一直在举啊，没轮到。',
        '林元老师好，啊，我是二零二零年的时候买的。',
        '我做海参产业二十年了。','想请问您如何看待最近的消费市场？',
        '我的看法是关键要看消费需求。','老年人的需求是持续的。',
        '这个需求还会继续增长。','我的判断就是这样的。',
        '分享同时呢，也如此有趣和生动的互动答疑。谢谢您，谢谢，请入座。感谢。',
        '尊敬的各位导师、各位同学。'])]


def test_two_speakers():
    c=rows()
    assert s.audience_handoffs(s.sentence_units(c),c)==[(3,5)]
    assert '换人提问' in s.boundary_error(c,dict(start=0,end=6))
    assert s.OUTRO.search(c[12]['text'])
    assert not s.OUTRO.search('许多公司的股东大会没有互动答疑。')


def test_no_handover_for_unrelated_greeting():
    c=rows()
    c[5]['start']+=12
    assert not s.audience_handoffs(s.sentence_units(c),c)
    c=rows()
    c[3]['text']='公司管理人员素质很高。'
    assert not s.audience_handoffs(s.sentence_units(c),c)


def test_next_premise_belongs_to_the_next_question():
    c=rows()
    for i,t in enumerate(['基金下跌的时候不要怪别人。','这个是人性决定的。','我们做事要想清楚。','不要变来变去。','没办法，搞不成。',
                           '那么林总，您也是作为投资人嘛，您曾经三次抓住了资产的跃升机遇。','那您认为下一个可能的历史性机会会在哪里呢？','历史性机会就在今天。']):
        c[i]['text']=t
    assert '片尾' in s.boundary_error(c,dict(start=0,end=5))
    assert not s.boundary_error(c,dict(start=0,end=4))
    assert '提问前提' in s.boundary_error(c,dict(start=6,end=7))


def test_open_floor_requires_real_invitation_and_a_new_speaker():
    cues=[dict(text=t,start=i*4,end=i*4+3) for i,t in enumerate([
        '此前我持有美股。','我不再买入','哎，好的，谢谢林总。',
        '大家看下还有没有其他问题，','我想呃请教刚才林总讲到那个',
        '养老产业，能不能具体一点？','我说的是有独特疗效的药品。'])]
    units=s.sentence_units(cues)
    assert list(s.open_floor_turns(cues))==[(2,4)]
    assert units[1]['text']=='我不再买入'
    assert units[4]['start']==4 and units[4]['end']==5
    assert s.audience_handoffs(units,cues)==[(2,4)]
    assert s.boundary_error(cues,dict(start=0,end=6))
    for n,t in [(2,'还有一个原因。'),(3,'我想追问同一个问题。'),(4,'没有其他问题。')]:
        other=[dict(c) for c in cues]
        other[n]['text']=t
        assert not list(s.open_floor_turns(other))
