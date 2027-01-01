"""Exercise Adaption Responses through the actual gateway, without credentials."""
import os
from unittest.mock import patch
import json
import httpx
from fastapi.testclient import TestClient
os.environ.update(ADMIN_USERNAME='testadmin',ADMIN_PASSWORD='a'*16,MASTER_KEY='b'*40,DB=':memory:')
import app
import adaption

c=TestClient(app.app,base_url='https://testserver')
c.headers['X-Supergate-Portal']='1'
assert c.post('/admin/login',json={'username':'testadmin','password':'a'*16}).is_success
client=c.post('/admin/clients',json={'name':'test','quota':100}).json()['key']
keys=['pt_live_demo_one','pt_live_demo_two']
calls=[]
fault=None
stack='stack/deepseek-v4-1-flash-1017-1'

async def provider(self,request,**kwargs):
    assert request.url.host=='api.prod.adaptionlabs.ai'
    secret=request.headers['authorization'][7:]
    assert secret in keys
    if request.method=='GET':
        assert request.url.path=='/api/v1/stacks'
        return httpx.Response(200,json={'data':[{'model_id':stack,'name':'Test'}]})
    assert request.url.path=='/api/v1/responses'
    data=json.loads(request.content)
    calls.append((secret,data))
    assert data['model']==stack and data['store'] is False and 'messages' not in data
    if fault and secret==keys[0]:
        return httpx.Response(fault,json={'error':secret})
    if data['tools']:
        assert data['tools'][0]['name']=='ping'
        output=[dict(type='function_call',name='ping',call_id='call1',arguments='{}')]
    else:
        output=[dict(type='message',content=[dict(type='output_text',text='OK')])]
    return httpx.Response(200,json=dict(id='resp_1',status='completed',output=output,
                          usage={'input_tokens':6,'output_tokens':3}))

def ask(messages=None,model='pool',**kwargs):
    return c.post('/v1/chat/completions',headers={'Authorization':'Bearer '+client},
        json=dict(model=model,messages=messages or [dict(role='user',content='Hello')],**kwargs))

with patch.object(httpx.AsyncClient,'send',provider):
    for key in keys:
        r=c.post('/admin/quick',json={'secret':key,'confirmed':True,'stack':stack})
        assert r.is_success and r.json()['model']==stack,r.text
    assert keys[0] not in c.get('/admin').text
    assert c.post('/admin/quick',json={'id':1,'stack':'https://example.org','confirmed':True}).status_code==400
    calls.clear()
    reply=ask().json()
    assert reply['choices'][0]['message']['content']=='OK' and reply['usage']['total_tokens']==9
    assert calls[0][1]['input']=='Hello' and calls[0][1]['tools']==[]
    stream=ask(stream=True)
    assert '[DONE]' in stream.text and 'chat.completion.chunk' in stream.text
    assert [s for s,d in calls]==keys
    assert app.routes_list(2)[0]['total_tokens']==9
    assert c.post('/admin/quick',json={'id':1,'model':stack,'confirmed':True}).json()['coding']
    tool=ask(model='coding',tools=[{'type':'function','function':{'name':'ping','parameters':{}}}])
    message=tool.json()['choices'][0]['message']
    assert message['tool_calls'][0]['id']=='call1'
    assert ask([dict(role='system',content='test'),dict(role='user',content='ping'),message,
                dict(role='tool',tool_call_id='call1',content='pong')]).is_success
    assert calls[-1][1]['input'][-1]==dict(type='function_call_output',call_id='call1',output='pong')
    assert ask(tools=[dict(type='web_search')]).status_code==400
    app.sql("UPDATE policy SET strategy='priority'")
    calls.clear()
    fault=429
    assert ask(model=stack).is_success and [s for s,d in calls]==keys
    assert app.routes_list(1)[0]['quota_wait']>0
print('Adaption quick setup, catalog, responses, history, stream, tools, token counts and failover OK')
