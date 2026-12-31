"""Offline Gemini Web bridge, model test and failover contract."""
import os
import json
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient

os.environ.update(DB=':memory:', ADMIN_USERNAME='demo', ADMIN_PASSWORD='p'*20,
                  MASTER_KEY='m'*40, SG_WEB_KEY='x'*64, SG_WEB_ADMIN='y'*64)
import app

c=TestClient(app.app,base_url='https://testserver')
path='/admin/gemini-web/'
assert c.get(path+'status').status_code==403
c.headers['X-Supergate-Portal']='1'
assert c.post(path+'manage',json={}).status_code==401
assert c.post('/admin/login',json=dict(username='demo',password='p'*20)).is_success
client=c.post('/admin/clients',json={'name':'web','quota':50}).json()['key']
model='gemini-3.5-flash-lite'
calls=[]
failure=0
config={'strict_model':True,'multi_turn':False,'retry_attempts':2}
def ok(body):
    return httpx.Response(200,json=body)

async def fake(self,request,**kwargs):
    p=request.url.path
    auth=request.headers['authorization']
    local=request.url.host=='127.0.0.1'
    if p.startswith('/admin/'):
        assert local and request.url.port==8083 and auth=='Bearer '+'y'*64
        if p.endswith('/config'):
            if request.method=='PUT':
                new=json.loads(request.content)
                assert new['retry_attempts']==2
                config.update(new)
            return ok(dict(config=config))
        if p.endswith('/requests'):
            return ok(dict(items=[dict(account_id=1,prompt_tokens=25,output_tokens=5,error='PRIVATE'),
                                  dict(account_id=0)]))
        if p.endswith('/cookies') and request.method=='GET':
            return ok(dict(items=[dict(id=1,health='ok',status='enabled',label='demo',
                           cookie='PRIVATE',note='PRIVATE',last_error='PRIVATE',sapisid_tail='PRIVATE')]))
        if p.endswith('/cookies') and request.method=='POST':
            assert json.loads(request.content)==dict(label='demo',cookie='PRIVATE',authuser=0)
            return ok({'id':1})
        if p.endswith('/1/check'):
            return ok(dict(ok=False,detail='PRIVATE'))
        assert p.endswith('/cookies/1') and request.method in ('PATCH','DELETE')
        return ok({'ok':True})
    assert auth==('Bearer '+'x'*64 if local else 'Bearer coa_test_backup')
    if request.method=='GET':
        return ok({'data':[{'id':model if local else 'backup'}]})
    calls.append(request.url.host)
    if failure and local:
        return httpx.Response(failure,headers={'retry-after':'30'})
    return ok({'choices':[{'message':{'content':'OK'}}]})

def manage(**body):
    return c.post(path+'manage',json=body)
def ask():
    return c.post('/v1/chat/completions',headers={'Authorization':'Bearer '+client},
                  json=dict(model='pool',messages=[dict(role='user',content='hello')]))

with patch.object(httpx.AsyncClient,'send',fake):
    assert manage(action='add',session='PRIVATE',index=10,label='demo').status_code==400
    assert manage(action='add',session='PRIVATE',label='demo').is_success
    a=c.get(path+'status')
    assert 'PRIVATE' not in a.text and a.json()['accounts'][0]['tokens']==30
    assert a.json()['anonymous']==1
    checked=manage(action='check',id=1)
    assert checked.json()['ok'] is False and checked.json()['code']=='unknown'
    assert 'PRIVATE' not in checked.text
    for detail,code in [('出口被上游限流','limited'), ('拿不到出口','capacity'),
                        ('cookie 缺 OSID','incomplete'), ('cookie 已失效','login'),
                        ('dial tcp: lookup example: no such host','dns'),
                        ('x509: certificate signed by unknown authority','tls'),
                        ('context deadline exceeded','timeout'), ('HTTP 403','denied'),
                        ('connection reset by peer','network'), ('HTTP 502','upstream')]:
        result=app.web.check_summary({'ok':False,'detail':detail+' PRIVATE'})
        assert result['code']==code and 'PRIVATE' not in str(result)
    assert app.web.check_summary({'ok':True,'detail':'PRIVATE'})['code']=='valid'
    assert manage(action='enable',id=1,enabled=False).is_success
    assert manage(action='delete',id=1).is_success
    assert manage(action='strict',enabled=False).is_success and not config['strict_model']
    assert manage(action='delete',id='../config').status_code==400
    params=dict(provider='Gemini Web',model=model,chat_only=True,confirmed=True)
    assert c.post('/admin/discover',json={'provider':'Gemini Web'}).is_success
    res=c.post('/admin/quick',json=params)
    assert res.is_success,res.text
    assert c.post('/admin/quick',json=params).status_code==409
    assert app.vault.decrypt(app.sql('SELECT secret FROM routes').fetchone()[0]).decode()==app.web.REFERENCE
    assert c.post('/admin/quick',json=dict(secret='coa_test_backup',confirmed=True)).is_success
    assert 'x'*64 not in c.get('/admin').text and 'y'*64 not in c.get('/admin').text
    assert c.post('/admin/pool',json={'strategy':'priority'}).is_success
    calls.clear()
    assert ask().is_success and calls==['127.0.0.1']
    failure=429
    calls.clear()
    assert ask().is_success and calls==['127.0.0.1','coarena.ai'],calls
    with patch.object(app.web,'ENABLED',False):
        assert c.get(path+'status').status_code==503
        assert all(x['provider']!='Gemini Web' for x in app.candidates('pool',''))
print('Gemini Web admin, account isolation, model test, authenticated chat and failover OK')
