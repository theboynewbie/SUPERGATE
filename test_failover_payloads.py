"""Regression tests for failover before the client receives any answer.
Run with Python 3.12: python test_failover_payloads.py. No provider network or real keys.
"""
import os
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient

os.environ.update(ADMIN_USERNAME='auditadmin', ADMIN_PASSWORD='x'*16,
                  MASTER_KEY='y'*40, DB=':memory:')
import app

c=TestClient(app.app,base_url='https://testserver')
c.headers['X-Supergate-Portal']='1'
assert c.post('/admin/login',json={'username':'auditadmin','password':'x'*16}).is_success
A,B,C,D,E='AIza-audit-first','AIza-audit-second','AIza-audit-third','coa_audit_backup','sk-audit-paid'
for p,m,k,project,tier in [
    ('Gemini','gemini-test-flash',A,'111111111111','free'),
    ('Gemini','gemini-test-flash',B,'111111111111','free'),
    ('Gemini','gemini-test-flash',C,'222222222222','free'),
    ('CoArena','coarena-test',D,'','free'),
    ('OpenAI','paid-model',E,'','paid')]:
    assert c.post('/admin/routes',json=dict(provider=p,model=m,secret=k)).is_success
    rid=len(app.routes_list())
    if project:
        assert c.post('/admin/project',json=dict(id=rid,project=project)).is_success
    assert c.post('/admin/pool',json=dict(id=rid,tier=tier,coding=True,mode='manual',rpd=100,rpm=0)).is_success
assert c.post('/admin/pool',json=dict(strategy='priority',paid=False)).is_success
assert c.post('/admin/safety',json=dict(free_only=True)).is_success
key=c.post('/admin/clients',json=dict(name='audit',quota=500)).json()['key']
snapshot=app.db.serialize()
calls=[];faults={};closed=[]
ROLE=b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
ANSWER=b'data: {"choices":[{"delta":{"content":"PRIMARY_OK"}}]}\n\n'
TOOL=b'data: {"choices":[{"delta":{"tool_calls":[{"id":"call_1","function":{"name":"read","arguments":"{}"}}]}}]}\n\n'
FINISH=b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n'
DONE=b'data: [DONE]\n\n'

class ScriptedStream(httpx.AsyncByteStream):
    def __init__(self,parts):self.parts=parts
    async def __aiter__(self):
        for part in self.parts:
            if isinstance(part,Exception):raise part
            yield part
    async def aclose(self):closed.append(A)

async def send(self,request,**kw):
    auth=request.headers['authorization'][7:];calls.append(auth)
    f=faults.get(auth,200)
    if f=='timeout':raise httpx.ReadTimeout('offline simulated timeout')
    if f=='badjson':return httpx.Response(200,text='<html>proxy error</html>')
    if f=='nonstream':return httpx.Response(200,json={'choices':[{'message':{'content':'PRIMARY_OK'}}]})
    if f=='wrongshape':return httpx.Response(200,json={'status':'error'})
    if f=='jsonerror':return httpx.Response(200,json={'error':{'message':'private provider text'}})
    if f=='json429':return httpx.Response(200,headers={'Retry-After':'60'},json={'error':{'code':429,'message':'quota exhausted'}})
    if f=='json400':return httpx.Response(200,json={'error':{'code':400,'message':'invalid request'}})
    if isinstance(f,list):return httpx.Response(200,headers={'Content-Type':'text/event-stream'},stream=ScriptedStream(f))
    if f!=200:return httpx.Response(f,headers={'Retry-After':'60'},json={'error':{'message':'mock'}})
    if b'"stream":true' in request.content:
        return httpx.Response(200,headers={'content-type':'text/event-stream'},content=ROLE+ANSWER.replace(b'PRIMARY_OK',b'BACKUP_OK')+DONE)
    return httpx.Response(200,json={'choices':[{'message':{'content':'BACKUP_OK'}}]})

def ask(model='pool',stream=False):
    return c.post('/v1/chat/completions',headers={'Authorization':'Bearer '+key},
                  json={'model':model,'messages':[{'role':'user','content':'dummy'}],'stream':stream})

def reset(f):
    app.db.deserialize(snapshot);calls.clear();faults.clear();faults.update(f);closed.clear()

def check(name,f,status,expected_calls,model='pool',stream=False,backup=False):
    reset(f);r=ask(model,stream)
    assert r.status_code==status and calls==expected_calls,(name,r.status_code,calls,r.text)
    if backup:assert 'BACKUP_OK' in r.text and '[DONE]' in r.text
    assert app.sql('SELECT used FROM clients').fetchone()[0]==1
    print('PASS',name)
    return r

with patch.object(httpx.AsyncClient,'send',send):
    check('HTTP 429 skips same-project key', {A:429},200,[A,C])
    r=ask();assert r.is_success and calls==[A,C,C]
    check('HTTP 503 switches to same-project backup', {A:503},200,[A,B])
    check('timeout switches to backup', {A:'timeout'},200,[A,B])
    check('HTTP 401 blocks key and switches', {A:401},200,[A,B])
    check('both Gemini projects exhausted -> CoArena', {A:429,C:429},200,[A,C,D],model='coding')
    check('all free routes exhausted; never call paid', {A:429,C:429,D:429},429,[A,C,D])
    check('specific model cannot silently change model', {A:429,C:429},429,[A,C],model='gemini-test-flash')
    check('stream HTTP 429 fails over', {A:429},200,[A,C],stream=True,backup=True)
    for mode in ('badjson','wrongshape','jsonerror'):
        r=check('HTTP 200 '+mode+' fails over', {A:mode},200,[A,B])
        assert 'BACKUP_OK' in r.text and 'private provider text' not in r.text
        events=app.sql('SELECT status FROM events ORDER BY id').fetchall()
        assert [e[0] for e in events]==[502,200]
    check('non-SSE response to stream request switches', {A:'nonstream'},200,[A,B],stream=True,backup=True)
    check('embedded 429 respects project cooldown', {A:'json429'},200,[A,C])
    check('embedded 400 is not replayed', {A:'json400'},400,[A])
    check('all malformed responses exhaust free routes', {A:'badjson',B:'badjson',C:'jsonerror',D:'wrongshape'},503,[A,B,C,D])
    for name,parts in [
        ('before first SSE event',[httpx.ReadTimeout('early')]),
        ('heartbeat then timeout',[b': heartbeat\n\n',httpx.ReadTimeout('early')]),
        ('role-only then timeout',[ROLE,httpx.ReadTimeout('before answer')]),
        ('empty stream',[]),
        ('truncated first SSE event',[b'data: {"choices":[] }']),
        ('bad first SSE event',[b'data: not-json\n\n']),
        ('error first SSE event',[b'data: {"error":{"message":"private provider text"}}\n\n'])]:
        r=check(name+' switches safely', {A:parts},200,[A,B],stream=True,backup=True)
        assert 'PRIMARY_OK' not in r.text and 'private provider text' not in r.text and closed==[A]
    check('embedded SSE 429 skips shared project', {A:[b'data: {"error":{"code":429}}\n\n']},200,[A,C],stream=True,backup=True)
    r=check('valid role plus multiline response is preserved', {A:[ROLE,b'data: {"choices":[\ndata: {"delta":{"content":"PRIMARY_OK"}}]}\n\n',DONE]},200,[A],stream=True)
    assert 'PRIMARY_OK' in r.text and 'role' in r.text and '[DONE]' in r.text
    r=check('valid first tool call is delivered once', {A:[ROLE,TOOL,FINISH,DONE]},200,[A],model='coding',stream=True)
    assert r.text.count('call_1')==1 and '[DONE]' in r.text
    for name,first in [('text',ANSWER),('tool',TOOL)]:
        r=check('midstream '+name+' timeout never replays', {A:[ROLE,first,httpx.ReadTimeout('late')]},200,[A],stream=True)
        assert 'upstream_stream_error' in r.text and '[DONE]' not in r.text and 'BACKUP_OK' not in r.text
        assert ('PRIMARY_OK' if name=='text' else 'call_1') in r.text
        assert app.sql('SELECT status FROM events').fetchone()[0]==502
    r=check('midstream 429 is not replayed and pauses entire project', {A:[ANSWER,b'data: {"error":{"code":"429"}}\n\n']},200,[A],stream=True)
    assert 'upstream_stream_error' in r.text and app.project_wait('Gemini','111111111111')>0
    assert app.sql('SELECT status FROM events').fetchone()[0]==429
    r=check('abrupt clean EOF after content still reports failure', {A:[ANSWER]},200,[A],stream=True)
    assert 'PRIMARY_OK' in r.text and 'upstream_stream_error' in r.text
print('All failover payload and SSE regression tests passed.')
