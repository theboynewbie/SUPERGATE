import os
os.environ.update(ADMIN_USERNAME='testadmin',ADMIN_PASSWORD='a'*12, ADMIN_TOKEN='z'*40, MASTER_KEY='b'*40, DB=':memory:')
from fastapi.testclient import TestClient
import app, httpx
from unittest.mock import patch
c=TestClient(app.app,base_url='https://testserver')
c.headers['X-Supergate-Portal']='1'
creds={'username':'testadmin','password':'a'*12}
assert c.post('/admin/login',json={**creds,'password':'z'*40}).status_code==401
assert c.post('/admin/login',json={**creds,'username':'wrong'}).status_code==401
res=c.post('/admin/login',json=creds)
assert res.is_success and 'HttpOnly' in res.headers['set-cookie'] and 'Secure' in res.headers['set-cookie']
assert c.get('/admin').is_success
assert c.get('/admin',headers={'X-Supergate-Portal':'0'}).status_code==403
sid=c.cookies[app.COOKIE]
assert c.post('/admin/logout').is_success
assert c.get('/admin',headers={'cookie':f'sg_session={sid}'}).status_code==401
assert c.get('/admin',headers={'Authorization':'Bearer '+app.admin}).status_code==401
assert c.get('/admin').status_code==401
assert c.post('/admin/login',json=creds).is_success
assert c.post('/admin/safety',json=dict(free_only=False)).is_success
for p in ['Groq','OpenAI']:
    assert c.post('/admin/routes',json=dict(provider=p,model=p,secret='fake')).is_success
key=c.post('/admin/clients',json=dict(name='test',quota=2)).json()['key']
assert key.startswith("sg_")
assert key not in c.get('/admin').text
c.headers['Authorization']='Bearer '+key
assert len(c.get('/v1/models').json()['data'])==3
async def mock(self,request,**kw):
    if 'groq' in request.url.host:
        return httpx.Response(429)
    if b'"stream":true' in request.content:
        return httpx.Response(200,text='data: [DONE]\n\n',headers={'content-type':'text/event-stream'})
    return httpx.Response(200,json={'usage':{'total_tokens':5}})
with patch.object(httpx.AsyncClient,'send',mock):
    def call(stream=False):
        return c.post('/v1/chat/completions',json=dict(model='auto',messages=[dict(role='user',content='Hi')],stream=stream))
    assert call().headers['x-supergate-provider']=='OpenAI'
    assert '[DONE]' in call(True).text
    assert call().status_code==429
assert c.post('/admin/login',json=creds).is_success
assert c.get('/admin').json()['daily'][0]['total']==3
assert c.post('/admin/clients',json={'id':1}).is_success
c.headers['Authorization']='Bearer '+key
assert c.get('/v1/models').status_code==401
print('OK')
c.headers.pop('Authorization',None)
for i in [1,2]:
    assert c.post('/admin/pool',json=dict(id=i,tier='free' if i==1 else 'paid',coding=True,rpd=3,rpm=0)).is_success
assert c.get('/admin').json()['routes'][0]['quota_wait']>0
key=c.post('/admin/clients',json=dict(name='pool',quota=50)).json()['key']
def ask(model='pool'):
    c.headers['Authorization']='Bearer '+key
    return c.post('/v1/chat/completions',json=dict(model=model,messages=[dict(role='user',content='Hi')]))
with patch.object(httpx.AsyncClient,'send',mock):
    assert ask().status_code==429
    c.headers.pop('Authorization',None)
    assert c.post('/admin/pool',json=dict(strategy='smart',paid=True)).is_success
    assert ask('coding').status_code==200
    assert ask().status_code==429
    assert ask('OpenAI').status_code==429
    assert app.budgets()['OpenAI']['used']==3
    assert app.budgets()['OpenAI']['tpm']==10
    app.sql("UPDATE budgets SET day='2020-01-01',until_ts=0")
    app.sql("UPDATE quota_history SET resume=0")
    assert ask().status_code==200
    assert app.routes_list(1)[0]['quota_wait']>0 and app.budgets()['Groq']['wait']==0
    assert app.budgets()['OpenAI']['used']==1
    app.sql('UPDATE budgets SET rpm=1')
    assert ask().status_code==429
print('Pool OK')
app.sql('UPDATE quota_history SET resume=0')
app.sql('UPDATE budgets SET rpm=0,until_ts=0,used=0')
app.sql("UPDATE members SET tier='free'")
app.sql("UPDATE policy SET strategy='round'")
for expected in ['Groq','OpenAI','Groq']:
    route=app.candidates('pool','')[0]
    assert route['provider']==expected
    assert app.reserve(route,'pool')
app.sql("UPDATE policy SET strategy='smart'")
assert app.candidates('pool','')[0]['provider']=='OpenAI'
assert app.candidates('coding','s1')==app.candidates('coding','s1')
assert app.reserve(app.candidates('pool','')[0],'pool')
assert app.reserve(app.candidates('pool','')[0],'pool')
last=app.candidates('pool','')[0]
assert app.reserve(last,'pool')
assert app.reserve(last,'pool') is None
print('Routing OK')
c.headers.pop('Authorization',None)
assert c.post('/admin/safety',json=dict(free_only=True)).is_success
app.sql("UPDATE members SET tier='paid'")
app.sql("UPDATE budgets SET until_ts=0,used=0,rpm=0")
for name in ['pool','coding','auto','Groq','OpenAI']:
    assert ask(name).status_code==404
assert [x['id'] for x in c.get('/v1/models').json()['data']]==['auto']
assert app.budgets()['Groq']['used']==0
print('Free only OK')

# Quick setup uses a mocked catalog and a real routing decision for each attempt.
c.headers.pop('Authorization',None)
a,b='AIza-test-first','AIza-test-second'
calls=[]
limit=False
async def gemini(self,request,**kw):
    assert request.url.host=='generativelanguage.googleapis.com'
    if request.method=='GET':
        return httpx.Response(200,json={'data':[{'id':'models/gemini-3.1-flash-lite'}]})
    if b'ping' in request.content:
        return httpx.Response(200,json={'choices':[{'message':{'tool_calls':[{'function':{'name':'ping'}}]}}]})
    key=request.headers['Authorization'][7:]
    calls.append(key)
    if limit:
        return httpx.Response(429,headers={'retry-after':'60'})
    return httpx.Response(401 if key==a else 200,json={'choices':[]})

with patch.object(httpx.AsyncClient,'send',gemini):
    assert c.post('/admin/quick',json=dict(secret=a)).status_code==400
    assert c.post('/admin/routes',json=dict(provider='Gemini',secret=a,model='old')).is_success
    assert c.post('/admin/quick',json=dict(id=3,confirmed=True)).json()['coding']
    assert c.post('/admin/quick',json=dict(secret=b,confirmed=True)).is_success
    assert c.post('/admin/quick',json=dict(secret=b,confirmed=True)).status_code==409
    assert a not in c.get('/admin').text and b not in c.get('/admin').text
    assert ask('coding').is_success and calls==[a,b]
    limit=True
    assert ask('pool').status_code==429 and calls==[a,b,b]
    assert ask('auto').status_code==429 and calls==[a,b,b]
    assert app.budgets()['Gemini']['used']==5
print('Gemini quick setup OK')

app.sql("UPDATE policy SET strategy='priority'")
# A and B share a project, C is independent. A 120s cooldown must not hold the client.
c.headers.pop('Authorization',None)
app.sql("UPDATE budgets SET until_ts=0 WHERE provider='Gemini'")
app.sql('UPDATE keyinfo SET blocked=0')
third='AIza-test-third'
with patch.object(httpx.AsyncClient,'send',gemini):
    assert c.post('/admin/quick',json=dict(secret=third,project='222222222222',confirmed=True)).is_success
for i in [3,4]:
    assert c.post('/admin/project',json=dict(id=i,project='111111111111')).is_success
assert c.post('/admin/project',json=dict(id=4,project='xxx')).status_code==400
calls.clear()
async def failover(self,request,**kw):
    k=request.headers['Authorization'][7:]
    calls.append(k)
    if k!=third:
        return httpx.Response(429,headers={'Retry-After':'120'})
    return httpx.Response(200,json={'choices':[]})
with patch.object(httpx.AsyncClient,'send',failover):
    before=app.sql('SELECT used FROM clients WHERE id=2').fetchone()[0]
    assert ask('coding').status_code==200 and calls==[a,third]
    assert app.sql('SELECT used FROM clients WHERE id=2').fetchone()[0]==before+1
    assert app.project_wait('Gemini','111111111111')>100
    assert app.project_wait('Gemini','')>100
    assert ask('auto').status_code==200 and calls==[a,third,third]
    c.headers.pop('Authorization',None)
    assert c.post('/admin/project',json=dict(id=3,project='333333333333')).status_code==409
    app.sql('UPDATE gemini_wait SET until_ts=0')
    assert ask('pool').status_code==200 and calls[-2:]==[a,third]
print('Project failover OK')

# Three keys, two independent projects. The earlier unassigned attempts
# remain in today's total. Exercise routing and the dashboard together.
app.sql('UPDATE gemini_wait SET until_ts=0')
c.headers.pop('Authorization',None)
auto=c.get('/admin').json()['budgets']['Gemini']
assert auto['mode']=='auto' and auto['rpd']==0 and auto['pool']['unknown']==2
assert c.post('/admin/pool',json=dict(id=3,tier='free',coding=True,mode='manual',rpd=100,rpm=0)).is_success
dashboard=c.get('/admin').json()['budgets']['Gemini']
assert dashboard['combined']['rpd']==dashboard['pool']['rpd']==200
assert dashboard['combined']['used']==dashboard['used']
assert dashboard['pool']['ready']==200-dashboard['used']
app.sql("SAVEPOINT quota_test")
calls.clear()
async def transient(self,request,**kw):
    key=request.headers['Authorization'][7:]
    calls.append(key)
    return httpx.Response(503 if key==a else 200,json={'choices':[]})
with patch.object(httpx.AsyncClient,'send',transient):
    assert ask('auto').status_code==200 and calls==[a,b]
    assert app.routes_list(3)[0]['project_wait']>0
    assert not app.routes_list(4)[0]['project_wait']
app.sql('ROLLBACK TO quota_test')
app.sql("DELETE FROM gemini_daily")
app.sql("DELETE FROM traffic")
app.sql("DELETE FROM route_turn")
app.sql("UPDATE budgets SET used=0,rpd=2,rpm=0 WHERE provider='Gemini'")
app.sql("UPDATE policy SET strategy='round'")
def take(model):
    route=app.candidates(model,'')[0]
    assert app.reserve(route,model)
    return route['id']
assert [take('auto'),take('auto'),take('auto'),take('auto')]==[3,4,5,5]
try:
    app.candidates('auto','')
    raise AssertionError('Exhausted projects must not accept more calls')
except app.HTTPException as exc:
    assert exc.status_code==429
app.sql("UPDATE budgets SET rpd=100,rpm=1 WHERE provider='Gemini'")
app.sql('DELETE FROM traffic')
app.sql("UPDATE policy SET strategy='smart'")
assert take('pool') in (3,4)
assert take('pool')==5
app.sql('ROLLBACK TO quota_test')
app.sql('RELEASE quota_test')
app.sql("UPDATE policy SET strategy='smart'")
print('Combined Gemini RPD, RPM, shared projects and rotation OK')

# A new model is only on page two. Invalid or failed selections preserve the current route.
app.sql('UPDATE gemini_wait SET until_ts=0')
app.sql('UPDATE budgets SET until_ts=0,used=0,rpm=0')
c.headers.pop('Authorization',None)
sent=[]
async def catalog_mock(self,request,**kw):
    if request.method=='GET':
        assert request.url.path=='/v1beta/models' and request.headers['x-goog-api-key']==a
        if 'pageToken' not in request.url.params:
            return httpx.Response(200,json={'models':[dict(name='models/not-chat',supportedGenerationMethods=['embedContent'])],'nextPageToken':'next'})
        assert request.url.params['pageToken']=='next'
        return httpx.Response(200,json={'models':[dict(name='models/'+m,supportedGenerationMethods=['generateContent']) for m in ['new-unlisted-model','reject-me']]})
    payload=app.json.loads(request.content)
    if payload['messages'][0]['content']=='Reply OK.':
        assert 'tools' not in payload and 'tool_choice' not in payload
    sent.append(payload['model'])
    if sent[-1]=='reject-me':
        return httpx.Response(400)
    return httpx.Response(200,json={'choices':[{'message':{'content':'ok'}}]})
with patch.object(httpx.AsyncClient,'send',catalog_mock):
    def choose(m):
        return c.post('/admin/quick',json=dict(id=3,model=m,confirmed=True))
    assert c.post('/admin/quick',json=dict(id=3,confirmed=True)).json()['model']=='new-unlisted-model'
    assert choose('missing').status_code==422
    assert choose('not-chat').status_code==422
    assert choose('reject-me').status_code==422
    assert app.routes_list(3)[0]['model']=='new-unlisted-model'
    assert sent==['new-unlisted-model','reject-me']
    assert choose('new-unlisted-model').is_success
    assert c.post('/admin/quick',json=dict(id=3,model='new-unlisted-model',chat_only=True,confirmed=True)).is_success
    assert not app.routes_list(3)[0]['coding']
print('Dynamic model discovery and selection OK')

# Gemini setup retries only transient 503s, never exceeding three chat probes.
setup_snapshot=app.db.serialize()
probe_models=['gemini-first','gemini-second']
probes=[]
waits=[]
async def fake_wait(delay):
    waits.append(delay)
async def busy(self,request,**kw):
    if request.method=='GET':
        return httpx.Response(200,json={'data':[{'id':'models/'+m} for m in probe_models]})
    model=app.json.loads(request.content)['model']
    probes.append(model)
    if model=='gemini-second':
        return httpx.Response(200,json={'choices':[{'message':{'content':'OK'}}]})
    return httpx.Response(503,headers=retry_headers,json={'error':{'message':'private upstream detail'}})
retry_headers={}
with patch.object(httpx.AsyncClient,'send',busy),patch.object(app.asyncio,'sleep',fake_wait):
    def add_busy():
        return c.post('/admin/quick',json=dict(secret='AIza-simulated-busy',confirmed=True))
    before=app.budgets()['Gemini']['used']
    result=add_busy()
    assert result.is_success and result.json()['model']=='gemini-second'
    assert probes==probe_models and waits==[1]
    assert app.budgets()['Gemini']['used']==before+2
    app.db.deserialize(setup_snapshot)
    probes.clear()
    waits.clear()
    previous=app.routes_list(3)[0]['model']
    assert choose('gemini-first').status_code==503
    assert probes==['gemini-first'] and not waits and app.routes_list(3)[0]['model']==previous
    probe_models.pop()
    probes.clear()
    count=len(app.routes_list())
    failed=add_busy()
    assert failed.status_code==503 and 'belum disimpan' in failed.text and 'private' not in failed.text
    assert len(app.routes_list())==count and probes==probe_models*3 and waits==[1,2]
    retry_headers={'Retry-After':'75'}
    probes.clear()
    waits.clear()
    assert '75 detik' in add_busy().text and probes==probe_models and not waits
app.db.deserialize(setup_snapshot)
del setup_snapshot
print('Gemini setup fallback, backoff, retry cap and manual selection OK')

# Simulate Helium timing out at distinct phases. No second prompt and no model change.
previous=app.routes_list(3)[0]['model']
phase='connect'
attempts=[]
class Stall(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b': keepalive\n\n'
        raise httpx.ReadTimeout('hidden private context')
async def helium_mock(self,request,**kw):
    if request.method=='GET':
        if phase=='catalog':
            raise httpx.ReadTimeout('hidden private context')
        return httpx.Response(200,json={'models':[dict(name='models/gemini-helium',supportedGenerationMethods=['generateContent'])]})
    assert request.url.path=='/v1beta/models/gemini-helium:streamGenerateContent'
    assert request.headers['x-goog-api-key']==a and 'authorization' not in request.headers
    assert request.url.query==b'alt=sse'
    attempts.append(phase)
    if phase=='connect':
        raise httpx.ConnectTimeout('hidden private context')
    if phase=='headers':
        raise httpx.ReadTimeout('hidden private context')
    if phase=='body':
        return httpx.Response(200,stream=Stall(),headers={'content-type':'text/event-stream'})
    if phase=='partial':
        return httpx.Response(200,json={'candidates':[{'content':{'parts':[{'text':'partial'}]}}]})
    if phase=='truncated':
        return httpx.Response(200,json={'candidates':[{'content':{'parts':[{'text':'O'}]},'finishReason':'MAX_TOKENS'}]})
    if phase=='limit':
        return httpx.Response(429,headers={'retry-after':'54'})
    return httpx.Response(200,json={'candidates':[{'content':{'parts':[{'text':'OK'}]},'finishReason':'STOP'}]})
with patch.object(httpx.AsyncClient,'send',helium_mock):
    def helium():
        return c.post('/admin/quick',json=dict(id=3,model='gemini-helium',chat_only=True,confirmed=True))
    for phase,reason in [('catalog','Katalog Gemini'),('connect','belum terbentuk'),('headers','header respons'),('body','aliran respons')]:
        res=helium()
        assert res.status_code==504 and reason in res.json()['detail'] and 'hidden' not in res.text, res.text
        assert app.routes_list(3)[0]['model']==previous
    phase='partial'
    assert helium().status_code==502
    phase='truncated'
    assert helium().status_code==422
    assert app.routes_list(3)[0]['model']==previous
    phase='success'
    assert helium().json()['protocol']=='Gemini native'
    assert app.routes_list(3)[0]['model']=='gemini-helium'
    phase='limit'
    assert helium().status_code==429
    assert app.project_wait('Gemini','111111111111')>0
    assert attempts==['connect','headers','body','partial','truncated','success','limit']
print('Helium native and timeout phases OK')

# Quick import must never try an ambiguous key against multiple services.
account='a'*32
cases={
    'AI Horde':'0000000000',
    'BazaarLink':'sk-bl-local-test',
    'Cloudflare AI':'cfut_local-test',
    'CoArena':'COARENA_API_KEY=local-test-coarena',
    'Kado':'kado_live_local-test',
    'Kilo':'kilo_pat_local-test',
    'TokenRouter':'TOKENROUTER_API_KEY=local-test-router',
}
assert app.detect('sk-or-v1-mock')=='OpenRouter' and app.detect('AIza-mock')=='Gemini'
assert app.detect(account+':demo')=='Cloudflare AI'
assert app.detect('kilo_bot_sample')=='Kilo' and app.detect('kado_eu_example')=='Kado'
assert app.pk.classify('AI Horde','opaque-example')==('AI Horde','opaque-example')
assert not app.pk.eligible('Kilo',{'pricing':{'prompt':'-1','completion':'0'}})
assert not app.pk.eligible('TokenRouter',{})
async def upstream(self,request,**kw):
    assert request.url.host==httpx.URL(app.hosts[provider]).host
    assert request.headers['Authorization']=='Bearer '+raw.split('=')[-1]
    if provider=='AI Horde':
        assert 'Supergate' in request.headers['Client-Agent']
    if provider=='Cloudflare AI':
        if request.url.path.endswith('/accounts'):
            return httpx.Response(200,json={'result':[{'id':account}]})
        assert '/accounts/'+account+'/ai/' in request.url.path
        if request.method=='GET':
            assert request.url.path.endswith('/ai/models/search')
            return httpx.Response(200,json={'result':[dict(name=model_id,task={'name':'Text Generation'})]})
        assert request.url.path.endswith('/ai/v1/chat/completions')
    if request.method=='GET':
        assert request.url.path.endswith('/models')
        return httpx.Response(200,json={'data':[dict(id='expensive-free',pricing=dict(prompt='1',completion='0')),
                                                dict(id=model_id,pricing=dict(prompt='0',completion='0'))]})
    assert request.url.path.endswith('/chat/completions')
    assert app.json.loads(request.content)['model']==model_id
    return httpx.Response(200,json={'choices':[{'message':{'content':'OK'}}]})
with patch.object(httpx.AsyncClient,'send',upstream):
    for wrong in ['opaque-test-key','COARENA_API_KEY=sk-bl-local-test']:
        assert c.post('/admin/quick',json=dict(secret=wrong,confirmed=True)).status_code==400
    for provider,raw in cases.items():
        model_id='test-'+provider.replace(' ','-')
        result=c.post('/admin/quick',json=dict(secret=raw,confirmed=True))
        assert result.is_success and result.json()['provider']==provider,result.text
        assert result.json()['model']==model_id and not result.json()['coding']
        assert ask(model_id).is_success
        c.headers.pop('Authorization',None)
        assert raw.split('=')[-1] not in c.get('/admin').text
print('Quick import and routing for seven new providers OK')

# CoArena's public model list does not prove that chat is authorized.
coa_key='coa_local-demo-key'
assert app.pk.classify(None,'Authorization: Bearer '+coa_key)==('CoArena',coa_key)
assert app.pk.classify(None,'"'+coa_key+'"')==('CoArena',coa_key)
async def coarena_denial(self,request,**kw):
    assert request.headers['authorization']=='Bearer '+coa_key
    assert request.url.host=='coarena.ai'
    if request.method=='GET':
        return httpx.Response(200,json={'data':[dict(id='example',pricing=dict(prompt='0',completion='0'))]})
    assert request.url.path=='/api/v1/chat/completions'
    return httpx.Response(status,json={'error':{'code':code,'message':coa_key}})
with patch.object(httpx.AsyncClient,'send',coarena_denial):
    before=len(app.routes_list())
    for status,code,expected in [(401,'invalid_api_key','tidak valid'),(403,'insufficient_scope','inference:write'),
                                 (403,'model_api_terms_required','syarat Model API'),(403,coa_key,'Akses ditolak'),
                                 (200,'api_key_revoked','dicabut')]:
        result=c.post('/admin/quick',json=dict(secret='Bearer '+coa_key,project='1',confirmed=True))
        assert result.status_code==403 and expected in result.text and coa_key not in result.text,result.text
        assert len(app.routes_list())==before
print('CoArena error classification, token normalization and redaction OK')

app.sessions.clear()
assert c.get('/admin').status_code==401
for i in range(10):
    assert c.post('/admin/login',json={**creds,'password':'bad'}).status_code==401
assert c.post('/admin/login',json=creds).status_code==429
print('Login, logout, session and throttling OK')
