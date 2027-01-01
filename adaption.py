"""Translate Chat Completions to Adaption inference stack requests."""
import json
import re
import time
import httpx
from fastapi import HTTPException

NAME='Adaption Labs'
DEFAULT='stack/deepseek-v4-1-flash-1017-1'


def valid(model):
    return isinstance(model,str) and bool(re.fullmatch(r'stack/[a-zA-Z0-9][a-zA-Z0-9._-]{0,143}',model))


def item_id(item):
    return item.get('model_id') or ('stack/'+item['slug'] if isinstance(item.get('slug'),str) else '')


def payload(model,body):
    if not valid(model):
        raise ValueError
    items=[]
    for message in body['messages']:
        role=message['role']
        content=message.get('content')
        if isinstance(content,list):
            content=''.join(part['text'] for part in content if part['type']=='text') if all(
                part['type']=='text' for part in content) else None
            if content is None:
                raise ValueError
        if role=='tool':
            if not isinstance(content,str):
                raise ValueError
            items.append(dict(type='function_call_output',call_id=message['tool_call_id'],output=content))
            continue
        if role not in ('user','system','developer','assistant'):
            raise ValueError
        calls=message.get('tool_calls') or []
        if isinstance(content,str) and (content or not calls):
            items.append(dict(role=role,content=content))
        elif not calls or role!='assistant':
            raise ValueError
        for call in calls:
            fn=call['function']
            items.append(dict(type='function_call',call_id=call['id'],name=fn['name'],arguments=fn['arguments']))
    tools=[]
    for tool in body.get('tools') or []:
        if tool['type']!='function':
            raise ValueError
        fn=tool['function']
        tools.append(dict(type='function',name=fn['name'],**{k:fn[k] for k in
                         ('description','parameters','strict') if k in fn}))
    # Never inherit hosted connectors/tools implicitly from a configured stack.
    data=dict(model=model,input=items,tools=tools,store=False,stream=False)
    if len(items)==1 and items[0].get('role')=='user':
        data['input']=items[0]['content']
    if tools and 'tool_choice' in body:
        choice=body['tool_choice']
        if isinstance(choice,dict):
            choice=dict(type='function',name=choice['function']['name'])
        data['tool_choice']=choice
    for key in ('temperature','top_p','max_tokens','max_completion_tokens'):
        if body.get(key) is not None:
            data['max_output_tokens' if key.startswith('max_') else key]=body[key]
    if body.get('response_format'):
        fmt=dict(body['response_format'])
        if fmt['type']=='json_schema':
            fmt=dict(fmt['json_schema'],type='json_schema')
        data['text']={'format':fmt}
    if body.get('n',1)!=1 or body.get('stop'):
        raise ValueError
    return data


def translate(model,obj,stream):
    if obj.get('error') or obj.get('status','completed') not in ('completed','incomplete'):
        raise ValueError
    parts=[]
    calls=[]
    for item in obj.get('output',[]):
        if item['type']=='message':
            for part in item['content']:
                if part['type']=='output_text':
                    parts.append(part['text'])
                elif part['type']=='refusal':
                    parts.append(part['refusal'])
        elif item['type']=='function_call':
            calls.append(dict(type='function',id=item['call_id'],
                              function=dict(name=item['name'],arguments=item['arguments'])))
    if not parts and obj.get('output_text'):
        parts.append(obj['output_text'])
    if not parts and not calls:
        raise ValueError
    message=dict(role='assistant',content=''.join(parts) if parts else None)
    if calls:
        message['tool_calls']=calls
    usage=obj.get('usage') or {}
    i,o=int(usage.get('input_tokens',0)),int(usage.get('output_tokens',0))
    totals=dict(prompt_tokens=i,completion_tokens=o,total_tokens=int(usage.get('total_tokens',i+o)))
    finish='length' if obj.get('status')=='incomplete' else 'tool_calls' if calls else 'stop'
    base=dict(id=obj.get('id') or 'chatcmpl-adaption',model=model,created=int(time.time()))
    if not stream:
        return httpx.Response(200,json=dict(**base,object='chat.completion',usage=totals,
                               choices=[dict(index=0,message=message,finish_reason=finish)]))
    for index,call in enumerate(calls):
        call['index']=index
    def event(delta,reason=None):
        chunk=dict(**base,object='chat.completion.chunk',choices=[dict(index=0,delta=delta,finish_reason=reason)])
        if reason:
            chunk['usage']=totals
        return 'data: '+json.dumps(chunk)+'\n\n'
    return httpx.Response(200,headers={'content-type':'text/event-stream'},
                          content=event(message)+event({},finish)+'data: [DONE]\n\n')


def request_data(model,body):
    try:
        return payload(model,body)
    except (KeyError,ValueError,TypeError,AttributeError):
        raise HTTPException(400,'Adaption Labs mendukung stack teks dan function tools. Periksa format pesan dan parameter.')


async def send(client,base,headers,model,body):
    response=await client.post(base+'/responses',headers=headers,json=request_data(model,body))
    if response.status_code!=200:
        return response
    try:
        result=translate(model,response.json(),body.get('stream'))
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
        return httpx.Response(502)
    for name,value in response.headers.items():
        if name.startswith(('x-ratelimit-','ratelimit-')):
            result.headers[name]=value
    return result
