from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import source_picture_windows as windows
import source_selection as selection
import keynote_proposals as proposals


def rows():
    return [dict(text=t,start=a,end=b) for t,a,b in [
        ('茅台是消费品嘛，消费品呢还要。',1.28,3.28),
        ('这是产生大牛股的一种基因，是吧？',4.96,8.08),
        ('还有一个就是我们说的，就是。',8.40,10.0),
        ('和人口有关，一健康医疗。',11.52,13.36),
        ('我说这些行业改变了我们的生活。',14.72,25.0),
        ('新能源也是一样的道理。',25.3,33.4),
        ('接下来是另一个行业的情况。',40,42)]]


def test_restore_first_sentence_to_measured_choices_but_do_not_approve(tmp_path, monkeypatch):
    c=rows()
    monkeypatch.setattr(proposals.editorial,"CONTENT_POLICY","reference_v1")
    monkeypatch.setattr(proposals.editorial,"MIN_SECONDS",20.0)
    samples=[(.64,False)]+[(1.88+i*1.25,True) for i in range(29)]
    seen=[]
    def reader(prompt,schema,budget):
        if '画面预览' in prompt:
            seen.extend(schema['properties']['picks']['items']['enum'])
            assert '茅台是消费品' in prompt
        return '{"picks":[]}'
    result=proposals.propose(c,dict(passed=True,source_sha256='b'*64,duration_sec=81),
        reader,tmp_path/'proposals.json',picture_retry=True,picture_samples=samples,excluded=[(6,6)])
    assert '0-5' in seen and not any(x.startswith(('1-','2-','3-')) for x in seen)
    assert not result['picks'] and not result['media_approved']


def test_do_not_cross_a_miss_or_exclusion_or_infer_a_first_sample():
    c=rows()
    for samples,removed in [
        ([(.64,False)]+[(2.1+i*1.25,True) for i in range(29)],()),
        ([(1.88+i*1.25,True) for i in range(29)],()),
        ([(.64,False)]+[(1.88+i*1.25,True) for i in range(29)],[(0,0)])]:
        groups=windows.stable_groups(c,proposals.remaining_windows(c,removed),samples,20,lambda *_:True)
        assert all(g[0]['start']!=0 for g in groups)


def test_no_dangling_conclusion_after_losing_premise():
    c=rows()
    for i in (1,2,3):
        assert selection.boundary_error(c,dict(start=i,end=5))
    assert not selection.boundary_error(c,dict(start=0,end=5))
    assert selection.refers_to_previous_answer('这就是形成竞争优势的关键因素。')
    assert not selection.refers_to_previous_answer('这是我第一次参加会议。')
    assert not selection.refers_to_previous_answer('和同行比，企业的优势在哪里？')
