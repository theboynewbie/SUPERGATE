"""Run from the source directory with OPENCODE_BIN set to a local CLI."""
import os, secrets, time, threading, tempfile, subprocess, json, sys
from pathlib import Path
import httpx, uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
os.environ.update(DB=':memory:',ADMIN_USERNAME="testadmin", ADMIN_PASSWORD=secrets.token_hex(32),MASTER_KEY=secrets.token_hex(32))
import app
mock=FastAPI()
app.hosts['Gemini']='http://127.0.0.1:14011'
seen=[]
@mock.get('/models')
async def models():
    return {'data':[{'id':'embedding'}, {'id':'models/test-new-chat'}, {'id':'models/gemini-helium','displayName':'Test Helium'}]}

@mock.post('/models/gemini-helium:streamGenerateContent')
async def native_reply(request:Request,body:dict):
    import asyncio
    assert request.query_params.get('alt')=='sse'
    assert request.headers['x-goog-api-key']=='AIza-local-test-222'
    assert 'authorization' not in request.headers
    assert body['generationConfig']['thinkingConfig']['thinkingLevel']=='MINIMAL'
    text=body['contents'][0]['parts'][0]['text']
    seen.append((['native'],False))
    async def events():
        if text=='Reply OK.':
            await asyncio.sleep(3.5)
        for part in [{'thought':True,'text':'internal'}, {'text':'O'}, {'text':'K'}]:
            yield 'data: '+json.dumps({'candidates':[{'content':{'parts':[part]}}]})+'\n\n'
        yield 'data: '+json.dumps({'candidates':[{'finishReason':'STOP'}],
                                    'usageMetadata':{'totalTokenCount':17}})+'\n\n'
    return StreamingResponse(events(),media_type='text/event-stream')

@mock.post('/chat/completions')
async def reply(body:dict):
    tools=[t['function']['name'] for t in body.get('tools',[])]
    result=any(m['role']=='tool' and 'SUPERGATE_SAMPLE' in str(m) for m in body['messages'])
    assert body['model'] in ('test-new-chat','gemini-helium')
    if tools==['ping']:
        return dict(choices=[dict(message=dict(tool_calls=[dict(function=dict(name='ping'))]))])
    if result:
        assert any(call.get('extra_content',{}).get('google',{}).get('thought_signature')=='sample-signature'
                   for msg in body['messages'] for call in msg.get('tool_calls',[]))
    seen.append((tools,result))
    base=dict(id='chatcmpl-check',model='sim-code',created=int(time.time()))
    if not body.get('stream'):
        return dict(**base,object='chat.completion',choices=[dict(index=0,message=dict(role='assistant',content='OK'),finish_reason='stop')])
    async def events():
        def chunk(delta,reason=None):
            return 'data: '+json.dumps(dict(**base,object='chat.completion.chunk',choices=[dict(index=0,delta=delta,finish_reason=reason)]))+'\n\n'
        yield chunk({'role':'assistant'})
        if 'read' in tools and not result and len(seen)<5:
            yield chunk(dict(tool_calls=[dict(index=0,id='call_1',extra_content={'google':{'thought_signature':'sample-signature'}},type='function',function=dict(name='read',arguments=json.dumps({'filePath':str(sample)})))]))
            yield chunk({},'tool_calls')
        else:
            yield chunk(dict(content='SUPERGATE_OK'))
            yield chunk({},'stop')
        yield 'data: [DONE]\n\n'
    return StreamingResponse(events(),media_type='text/event-stream',headers={'x-ratelimit-remaining-requests':'123'})

servers=[]
for a,port in [(app.app,4010),(mock,14011)]:
    server=uvicorn.Server(uvicorn.Config(a,host='127.0.0.1',port=port,log_level='error'))
    servers.append(server)
    threading.Thread(target=server.run,daemon=True).start()
    for i in range(100):
        if server.started: break
        time.sleep(.05)
    assert server.started
c=httpx.Client(base_url='http://127.0.0.1:4010',headers={'X-Supergate-Portal':'1'},trust_env=False)
assert c.post('/admin/login',json=dict(username=app.username,password=app.admin)).is_success
if '--ui' in sys.argv:
    exec(Path('browser_test.py').read_text())
    sys.exit()
assert c.post('/admin/quick',json=dict(secret='AIza-local-test-only',confirmed=True)).json()['coding']
key=c.post('/admin/clients',json=dict(name='demo',quota=100)).json()['key']
with tempfile.TemporaryDirectory() as home:
    sample=Path(home)/'sample.txt'
    sample.write_text('SUPERGATE_SAMPLE')
    cfg=json.load(open('opencode.json'))
    cfg.update(autoupdate=False)
    (Path(home)/'opencode.json').write_text(json.dumps(cfg))
    env=dict(HOME=home,PATH=os.environ['PATH'],SUPERGATE_API_KEY=key,OPENCODE_DISABLE_MODELS_FETCH='1',OPENCODE_DISABLE_AUTOUPDATE='1',OPENCODE_DISABLE_DEFAULT_PLUGINS='1',NO_PROXY='127.0.0.1,localhost',HTTPS_PROXY='http://127.0.0.1:1',HTTP_PROXY='http://127.0.0.1:1')
    proc=subprocess.run([os.environ['OPENCODE_BIN'],'run','-m','supergate/coding','Read sample.txt'],env=env,cwd=home,timeout=55,capture_output=True,text=True)
    print(proc.returncode,proc.stderr[-700:],proc.stdout[-500:],seen[:3])
    assert proc.returncode==0 and any(result for _,result in seen)
    assert any('123' in x['limits'] for x in c.get('/admin').json()['checks'])
