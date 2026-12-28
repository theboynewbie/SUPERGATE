"""Offline provider quota integration tests. Run with python test_quota.py."""
import os
import asyncio
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
os.environ.update(ADMIN_USERNAME='demo',ADMIN_PASSWORD='a'*16,MASTER_KEY='b'*40,DB=':memory:')
import app
import quota

c=TestClient(app.app,base_url='https://testserver')
c.headers['X-Supergate-Portal']='1'
assert c.post('/admin/login',json={'username':'demo','password':'a'*16}).is_success
client=c.post('/admin/clients',json={'name':'test','quota':500}).json()['key']

def ask(model):
    return c.post('/v1/chat/completions',headers={'Authorization':'Bearer '+client},
                  json=dict(model=model,messages=[dict(role='user',content='test')]))

def dashboard():
    return c.get('/admin').json()

def configure(rid,mode,**kw):
    response=c.post('/admin/pool',json=dict(id=rid,tier='free',mode=mode,**kw))
    assert response.is_success,response.text

def quick(secret):
    result=c.post('/admin/quick',json=dict(secret=secret,confirmed=True))
    assert result.is_success,result.text
    return result.json()['id']

remaining=7
router_used=20
status=200
async def provider(self,request,**kwargs):
    router=request.url.host=='openrouter.ai'
    if request.url.path.endswith('/key'):
        return httpx.Response(200,json={'data':dict(limit=123,limit_remaining=120,
            free_model_daily_requests=dict(limit=50,used=router_used))})
    if request.method=='GET':
        return httpx.Response(200,json=dict(data=[dict(id='vendor/chat:free' if router else 'llama-test')]))
    headers={} if router else {'x-ratelimit-limit-requests':'10',
        'x-ratelimit-remaining-requests':str(remaining),'x-ratelimit-reset-requests':'2m59.56s'}
    return httpx.Response(status,headers=headers,json={'choices':[{'message':{'content':'ok'}}]})

with patch.object(httpx.AsyncClient,'send',provider):
    first=quick('gsk_mock-key-one')
    second=quick('gsk_mock-key-two')
    assert dashboard()['budgets']['Groq']['pool']['rpd']==10
    configure(second,'auto',account='org-2')
    assert ask('llama-test').is_success
    # The second account has no measurement until its own key is used.
    assert c.post('/admin/routes',json={'id':first}).is_success
    assert ask('llama-test').is_success
    assert c.post('/admin/routes',json={'id':first}).is_success
    group=dashboard()['budgets']['Groq']['pool']
    assert group['rpd']==20 and group['ready']==14
    remaining=0
    assert ask('llama-test').is_success
    assert app.candidates('llama-test','')[0]['id']==second
    assert ask('llama-test').is_success
    assert ask('llama-test').status_code==429
    app.sql('UPDATE quota_reading SET expires=0')
    assert dashboard()['budgets']['Groq']['pool']['unknown']==2
    remaining=5
    assert ask('llama-test').is_success
    configure(first,'adaptive')
    assert all(r['source']=='adaptive' for r in app.routes_list())
    app.sql("UPDATE budgets SET used=500,day=date('now') WHERE provider='Groq'")
    assert ask('llama-test').is_success
    configure(first,'manual',rpd=50,rpm=0)
    assert ask('llama-test').status_code==429
    configure(first,'auto')
    assert ask('llama-test').is_success
    status=429
    assert ask('llama-test').status_code==429
    assert 55<=app.routes_list(first)[0]['quota_wait']<=60
    app.sql('UPDATE quota_history SET resume=0')
    assert ask('llama-test').status_code==429
    assert 115<=app.routes_list(first)[0]['quota_wait']<=120
    status=200
    rid=quick('sk-or-v1-mock-key-test')
    assert dashboard()['budgets']['OpenRouter']['pool']['ready']==29
    assert ask('vendor/chat:free').is_success
    assert dashboard()['budgets']['OpenRouter']['pool']['ready']==28
    router_used=50
    assert c.post('/admin/discover',json={'id':rid}).is_success
    assert ask('vendor/chat:free').status_code==429
    router_used=0
    assert c.post('/admin/discover',json={'id':rid}).is_success
    assert ask('vendor/chat:free').is_success
    assert 'sk-or-v1-mock-key-test' not in c.get('/admin').text
retry_info={'@type':'type.googleapis.com/google.rpc.RetryInfo','retryDelay':'34.2s'}
busy=httpx.Response(429,json={'error':{'details':[retry_info]}})
assert asyncio.run(quota.retry_hint('Gemini',busy))=='35'
busy.headers['retry-after']='90'
assert asyncio.run(quota.retry_hint('Gemini',busy))=='90'
assert quota.groq({'x-ratelimit-limit-requests':'10','x-ratelimit-remaining-requests':'11'}) is None
assert quota.openrouter(httpx.Response(200,json={'data':{'limit':500,'limit_remaining':20}})) is None
assert quota.openrouter(httpx.Response(200,json={'data':{'free_model_daily_requests':{'used':60,'limit':50}}}))[1]==0
app.sql("DELETE FROM quota_mode")
app.sql("UPDATE budgets SET rpd=100,rpm=0 WHERE provider='Groq'")
app.sql("UPDATE budgets SET rpd=120 WHERE provider='OpenRouter'")
quota.Quotas(app.sql)
assert app.budgets()['Groq']['mode']=='auto' and app.budgets()['Groq']['rpd']==0
assert app.budgets()['OpenRouter']['mode']=='manual' and app.budgets()['OpenRouter']['rpd']==120
configure(first,'manual',rpd=100,rpm=0)
quota.Quotas(app.sql)
assert app.budgets()['Groq']['rpd']==100
print('Provider quota sync, account grouping, failover, backoff, reset and migration OK')
