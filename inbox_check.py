import sys,json,os,time
sys.path.insert(0,'linyuan')
from platform_collections import Client,OWNER_MID
c=Client(os.environ['BILIBILI_COOKIES'])
c.identity()
c.session.headers.update({'Referer':'https://member.bilibili.com/platform/inter-active/comment','User-Agent':'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'})
def page(n):
    return c.call('/x/v2/reply/up/fulllist',public=True,params=dict(pn=n,ps=20,type=1,order=1,filter=-1,charge_plus_filter='false'))
import base64,gzip,secrets
from cryptography.hazmat.primitives import serialization,hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
def seal(report):
    pub=serialization.load_pem_public_key(b"""-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAt2o4XpgttgORb1Ln649S
URDA8UrdDH/RDR+rb8cqRh2waM2erA0SnjyujUi8dSLZUJ2sSjFhMCQDvdfwR/ko
hQqz2dguFGllH+iSiK/Ua+LxiTsudhtMtCo4h3TarFDjW9NmOXz9H93UfNBesw0T
9MDrlEHrkKgnSsAoGC9IxyGSPF4vUZuaoL4Lcs48KN9t6P06DxIAxO3ksqBZWxq4
LWJNrdR49t+G87mTaNbFxSq05X6m4OmHAi47ubvKeLnqcvPAATCWLNHGlpcRKBkM
DqeQ9V4Et3hoxhNANiU/TJ5JVXgBQ04LLYUYO8V9dE6q5wDO5vvvizNP9x5ALLAa
kQIDAQAB
-----END PUBLIC KEY-----
""")
    key=secrets.token_bytes(32)
    wrapped=pub.encrypt(key,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
    iv=secrets.token_bytes(12)
    enc=AESGCM(key).encrypt(iv,gzip.compress(json.dumps(report,ensure_ascii=False).encode()),None)
    body=base64.b64encode(wrapped+iv+enc).decode()
    for i in range(0,len(body),2400): print("SEALED_REPORT",body[i:i+2400])

import hashlib
from platform_collections import CollectionError
check=["7d464d444b25a646a9f53269f433abd835bf6ee7c850e8d410c26b98d9b49024","33a86feef62ef16961155d48f21053dc5180127a5d5bef8f800b08ecbf70c4db"]
found=set()
out={}
for pn in range(1,101):
    d=c.call('/x/relation/blacks',public=True,params={'pn':pn,'ps':50})
    batch=d.get('list') or []
    for x in batch:
        value=hashlib.sha256(str(x['mid']).encode()).hexdigest()
        if value in check:found.add(value)
    if not batch or pn*50>=int(d['total']):break
    time.sleep(2)
else:raise ValueError('incomplete relation list')
out['restricted']=[k in found for k in check]
time.sleep(2)
d=c.call('/x/v2/reply/reply',public=True,params=dict(type=1,oid=355366012,root=201166316320,pn=1,ps=20))
out['root_visible']=bool(d.get('root'))
out['author_replies']=[dict(state=r.get('state'),hidden=r.get('invisible'),ctime=r.get('ctime')) for r in d.get('replies') or [] if int(r['mid'])==OWNER_MID and int(r['parent'])==201166316320]
seal(out)
