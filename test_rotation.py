"""Offline rotation and same-request failover tests for multiple CoArena keys."""
import os
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient

os.environ.update(ADMIN_USERNAME='testadmin',ADMIN_PASSWORD='a'*16,MASTER_KEY='b'*40,DB=':memory:')
import app

c=TestClient(app.app,base_url='https://testserver')
c.headers['X-Supergate-Portal']='1'
assert c.post('/admin/login',json={'username':'testadmin','password':'a'*16}).is_success
client=c.post('/admin/clients',json={'name':'test','quota':100}).json()['key']
model='deepseek-v4-1-flash-1017'
keys=['coa_demo_key_1','coa_demo_key_2']
calls=[]
fault=None

async def provider(self,request,**kwargs):
    if request.method=='GET':
        return httpx.Response(200,json={'data':[{'id':model}]})
    key=request.headers['authorization'][7:]
    calls.append(key)
    if key==keys[0] and fault:
        if fault=='timeout':
            raise httpx.ReadTimeout('simulated')
        if fault=='denied':
            return httpx.Response(200,json={'error':{'code':'api_key_revoked'}})
        return httpx.Response(fault,headers={'retry-after':'120'})
    return httpx.Response(200,json={'choices':[{'message':{'content':'OK'}}]})

def ask(name='pool',session=''):
    return c.post('/v1/chat/completions',headers={'Authorization':'Bearer '+client,
        'X-Supergate-Session':session},json=dict(model=name,messages=[dict(role='user',content='hello')]))

with patch.object(httpx.AsyncClient,'send',provider):
    for key in keys:
        assert c.post('/admin/quick',json=dict(secret=key,confirmed=True)).is_success
    for strategy in ('smart','round'):
        assert c.post('/admin/pool',json=dict(strategy=strategy)).is_success
        for name in ('pool','auto',model):
            calls.clear()
            assert all(ask(name).is_success for _ in range(8))
            assert calls==keys*4
    assert c.post('/admin/pool',json=dict(strategy='smart')).is_success
    calls.clear()
    assert all(ask(session='same').is_success for _ in range(3))
    assert len(set(calls))==1
    assert c.post('/admin/pool',json=dict(strategy='priority')).is_success
    snapshot=app.db.serialize()
    for fault in (429,402,408,503,401,403,'timeout','denied'):
        app.db.deserialize(snapshot)
        calls.clear()
        before=app.sql('SELECT used FROM clients').fetchone()[0]
        assert ask().is_success and calls==keys,fault
        assert app.sql('SELECT used FROM clients').fetchone()[0]==before+1
        assert ask().is_success and calls==keys+[keys[1]],fault
        assert app.budgets()['CoArena']['wait']==0
        app.sql('UPDATE quota_history SET resume=0')
        app.sql('UPDATE route_turn SET until_ts=0')
        if fault not in (401,403,'denied'):
            assert app.candidates('pool','')[0]['id']==1
    app.db.deserialize(snapshot)
    for rid in (1,2):
        assert c.post('/admin/pool',json=dict(id=rid,tier='free',mode='auto',account='same')).is_success
    fault=429
    calls.clear()
    assert ask().status_code==429 and calls==keys[:1]
    assert all(x['quota_wait']>100 for x in app.routes_list())
print('CoArena rotation, session affinity, failover, recovery and account grouping OK')
