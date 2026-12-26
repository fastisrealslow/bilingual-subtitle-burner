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

out={'rows':[]}
for n in range(1,501):
    d=page(n)
    rows=d.get('list') or []
    if n==1:
        out['page']=d['page']
        print('page',d['page'],len(rows),flush=True)
        if rows:out['fields']=[list(rows[0]),list(rows[0].get('reply_control',{}))]
    for r in rows:
        a={k:r.get(k) for k in ('rpid','root','parent','mid','ctime','oid','type','title','bvid','state','rcount','count','is_reply','is_up_reply')}
        a['msg']=r['content']['message']
        a['own']=str(r.get('mid') or r['member']['mid'])==str(OWNER_MID)
        a.pop('mid')
        out['rows'].append(a)
    if not rows or len(out['rows'])>=d['page']['total']:break
    time.sleep(1)
print('rows',len(out['rows']))
seal(out)