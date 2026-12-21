import json
import pathlib
import sys
from types import SimpleNamespace as NS
import pytest
root=pathlib.Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'linyuan/fc'),str(root/'linyuan')]
import reviewed_upload_client as client

@pytest.mark.parametrize('ok,sha,expected',[(True,'current',True),(False,'current',False),(True,'other',False)])
def test_require_private_ledger(monkeypatch,ok,sha,expected):
    calls=[]
    def invoke(name,req,*args):
        route=json.loads(req.body.read())['triggerName']
        calls.append(route)
        data={'code_sha256':'current','fc_cost_policy':{'upload_protocol':client.VERSION}}
        if route=='diagnose-production':
            data=({'ok':True,'daily_publish':{},'source_inventory':{},'code_sha256':sha}
                  if ok else {'errorType':'RuntimeError'})
        return NS(status_code=200,body=json.dumps(data))
    monkeypatch.setattr(client,'compatible_upload_health',lambda r:True)
    monkeypatch.setattr(client,'connection',lambda:(NS(invoke_function_with_options=invoke),'fc',
        NS(InvokeFunctionHeaders=NS,InvokeFunctionRequest=NS),None))
    assert client.capability() is expected
    assert calls==['diagnose-config','diagnose-production']
