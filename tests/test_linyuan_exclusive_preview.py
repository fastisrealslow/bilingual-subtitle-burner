import io,json,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import ci_fetch_bilibili as f


class Responses:
    def __init__(self,seconds,length,allowed=False):
        self.seconds=seconds
        self.length=length
        self.allowed=allowed
        self.calls=[]
    def open(self,url,timeout):
        self.calls.append(url)
        if 'web-interface/view' in url:
            data=dict(is_upower_exclusive=True,is_upower_play=self.allowed,
                      pages=[dict(page=1,cid=12,duration=self.seconds)])
        else:
            assert 'playurl?' in url and 'cid=12' in url
            data=dict(timelength=self.seconds*1000,durl=[dict(url='media',length=self.length)])
        return io.BytesIO(json.dumps(dict(code=0,data=data)).encode())


@pytest.mark.parametrize('seconds,length',[(551,60133),(2777,359994),(3027,359979),(78,14967),(3308,600300)])
def test_preview_never_downloaded_or_retried_as_embed(seconds,length,monkeypatch,tmp_path):
    op=Responses(seconds,length)
    report=tmp_path/'failure.json'
    monkeypatch.setattr(f,'opener',lambda:op)
    monkeypatch.setattr(f,'download',lambda *a,**kw:pytest.fail('preview downloaded'))
    monkeypatch.setattr(sys,'argv',['fetch','--url','https://www.bilibili.com/video/BV123',
        '--out',str(tmp_path/'video.mp4'),'--failure-report',str(report)])
    with pytest.raises(SystemExit):f.main()
    value=json.loads(report.read_text())
    assert not value['retryable'] and value['failure_stage']=='source-quality'
    assert '专属内容预览' in value['reason'] and len(op.calls)==2


@pytest.mark.parametrize('length,allowed',[(550656,False),(60133,True),(None,False)])
def test_full_or_unknown_streams_still_use_real_validation(length,allowed):
    op=Responses(551,length,allowed)
    page=f.via_view(op,'BV123',1,True)
    streams=f.playurl_for_page(op,'BV123',page)
    assert streams['expected_duration']==551
    with pytest.raises(f.SourceMediaMismatch):f.validate_expected_duration(60,streams['expected_duration'])
