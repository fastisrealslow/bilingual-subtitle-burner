from hashlib import sha256
from pathlib import Path
import sys,pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import transcript_retry as R


def test_only_bound_candidates_and_no_stock_overlap(monkeypatch):
    monkeypatch.setattr(R,'boundary_error',lambda *a:None)
    monkeypatch.setattr(R,'fingerprint',lambda *a:{})
    c=[dict(start=30,end=65,text='测试完整回答。')]
    p=dict(start=0,end=0,selection_method='source_question_answer_v2')
    s='1'*64
    selected=dict(start=30,end=65,text_sha=sha256(c[0]['text'].encode()).hexdigest())
    row=dict(source_sha256=s,url='https://example.org/1',ranges=[selected])
    r=dict(passed=True,source_sha256=s)
    old=dict(status='verified',source_sha256=s,segments=[dict(start=90,end=120)])
    stock=dict(updated_at=40,artifacts=[dict(expires_at='2031',parts=[old])])
    state=dict(published={'a':dict(bvid='BV1other')})
    def run(picks=(p,),report=r,data=row,history=state,inv=stock):
        return R.select_bound(c,picks,data,report,row['url'],history,inv,50)[0]
    assert run()==[p]
    R.verify_result(c,[p],row)
    for inp in ([],[p,p],[dict(p,selection_method='fallback')]):
        assert run(inp)==[]
    for opts in (dict(history={}),dict(report=dict(r,passed=False)),dict(inv={}),
                 dict(data=dict(row,source_sha256='2'*64)),dict(data=dict(row,url='other'))):
        with pytest.raises(ValueError):run(**opts)
    old['segments'][0]['start']=50
    assert not run()
    old['segments'][0]['start']=90
    c[0]['text']='另一份转写。'
    assert not run()
    for bad in ([],[p]):
        with pytest.raises(ValueError):R.verify_result(c,bad,row)
    with pytest.raises(ValueError):R.request('ly-asr-invalid')
