from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import keynote_proposals as k


def test_only_completed_local_rejections_can_request_a_separate_answer(monkeypatch):
    monkeypatch.setattr(k.editorial,'MIN_SECONDS',20)
    monkeypatch.setattr(k.editorial,'CONTENT_POLICY','reference_v1')
    c=[dict(start=i*11,end=i*11+10,text=t) for i,t in enumerate([
        '今天很高兴来到这里。','谢谢大家来看我们的新书。',
        '机器人行业前景是一个问题。','现在还很难判断具体哪个公司能走到最后。'])]
    reason='完整观点验收未通过：standalone_opening；完整性理由：只有寒暄。；原文问题：[]'
    def retry(end=1,**kw):
        f=dict(part=1,stage='part-quality',reason=reason,retryable=False)
        return k.disjoint_retry_ranges(c,[dict(start=0,end=end)],[{**f,**kw}])
    assert retry()==((0,1),)
    assert not retry(end=2) and not retry(end=3)
    for bad in [dict(reason=reason[:-2]),dict(reason=reason[:-2]+'["原声有歧义"]'),
                dict(retryable=True),dict(part=2),dict(stage='service'),
                dict(reason=reason.replace('standalone_opening','speaker_identity'))]:
        assert not retry(**bad)
    groups=k.remaining_windows(c,retry())
    assert all(row['start']>1 for group in groups for row in group)


def test_two_reads_prioritize_new_material_without_extending_boundaries():
    cues=[dict(start=i*10,end=i*10+9) for i in range(24)]
    first=[dict(start=0,end=10)]
    repeated=[dict(start=4,end=13)]
    later=[dict(start=14,end=22)]
    groups=[repeated,later,first]
    assert k.retry_windows(cues,groups)==[first,later]
    assert groups==[repeated,later,first]
    assert k.retry_windows(cues,[first])==[first]
    assert not k.retry_windows(cues,[])
