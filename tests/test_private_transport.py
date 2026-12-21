"""Read a mocked private Release via the real transport worker, including durable replay."""
import io
import pytest
from test_linyuan_fc_cost import worker_case,transport

@pytest.mark.parametrize('case',['ok','wrong_id','wrong_name','changed_digest','corrupt','revoked'])
def test_private_worker(worker_case,monkeypatch,tmp_path,case):
    fake,event,entry,ledger,calls,gates=worker_case
    event['asset_id']=entry['upload_transport']['asset_id']=222
    fake.TOKEN='test'
    raw=(tmp_path/'bundle.zip').read_bytes()
    old=fake.gh
    def gh(method,path,*a,**kw):
        if path!='/releases/assets/222':return old(method,path,*a,**kw)
        if case=='revoked':raise PermissionError
        return dict(id=223 if case=='wrong_id' else 222,name='fake.zip' if case=='wrong_name' else event['task_id']+'.zip',
                    browser_download_url=event['bundle_url'],state='uploaded',size=len(raw),
                    digest='sha256:'+('1'*64 if case=='changed_digest' else event['bundle_sha256']))
    def get(req,timeout):
        assert req.full_url==f'https://api.github.com/repos/{fake.REPO}/releases/assets/222'
        assert 'Authorization' not in req.headers
        assert req.unredirected_hdrs['Authorization']=='Bearer test'
        f=io.BytesIO(raw if case!='corrupt' else raw[:-1]);f.geturl=lambda:'https://release-assets.githubusercontent.com/test'
        return f
    fake.gh=gh
    monkeypatch.setattr('urllib.request.urlopen',get)
    result=transport.worker(fake,event)
    assert result['upload_called']==(case=='ok'),result
    assert transport.worker(fake,event)==result
    assert len(calls)==int(case=='ok')
    if case=='ok':assert gates==['metadata','quality','subtitles','cover']
