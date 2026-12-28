"""Native Gemini text adapter for simple, non-streaming Helium requests.

Read streaming output from Google to distinguish initial latency from a stalled
response. Keep requests with tools, multimodal inputs, or other OpenAI options
on the OpenAI-compatible endpoint so those options are never silently dropped.
"""
import json
import secrets
import time

import httpx


def supports_native(provider, model, body):
    if provider != 'Gemini' or model not in ('gemini-helium', 'gemini-4-helium'):
        return False
    if body.get('stream') or set(body) - {'model', 'messages', 'stream'}:
        return False
    messages = body.get('messages', [])
    return bool(messages) and all(
        isinstance(msg, dict) and set(msg) == {'role', 'content'}
        and msg['role'] in ('user', 'assistant') and isinstance(msg['content'], str)
        for msg in messages
    )


async def _native_events(response):
    if 'text/event-stream' not in response.headers.get('content-type', '').lower():
        raw = await response.aread()
        obj = json.loads(raw)
        for event in obj if isinstance(obj, list) else [obj]:
            yield event
        return
    lines = []
    async for line in response.aiter_lines():
        if line.startswith('data:'):
            lines.append(line[5:].lstrip())
        elif not line and lines:
            yield json.loads('\n'.join(lines))
            lines = []
    if lines:
        yield json.loads('\n'.join(lines))


async def native_text(http, base, key, model, messages, *, probe=False, progress=None):
    # Construct the URL only for the exact model IDs accepted by supports_native.
    config = {}
    if probe:
        config['maxOutputTokens'] = 1024
    if model == 'gemini-helium':
        config['thinkingConfig'] = {'thinkingLevel': 'MINIMAL'}
    contents = [
        {'role': 'user' if msg['role'] == 'user' else 'model', 'parts': [{'text': msg['content']}]}
        for msg in messages
    ]
    url = base.removesuffix('/openai') + '/models/' + model + ':streamGenerateContent'
    async with http.stream('POST', url, params={'alt': 'sse'},
                           headers={'x-goog-api-key': key, 'Accept': 'text/event-stream'},
                           json={'contents': contents, 'generationConfig': config}) as res:
        if progress is not None:
            progress['phase'] = 'Membaca jawaban Gemini native'
        if res.status_code != 200:
            await res.aread()
            return res
        text, usage, reason = [], {}, None
        try:
            async for event in _native_events(res):
                if 'error' in event:
                    code = event['error'].get('code')
                    status = code if isinstance(code, int) and 400 <= code < 600 else 502
                    return httpx.Response(status, json={'error': 'Gemini stream error'})
                if event.get('promptFeedback', {}).get('blockReason'):
                    return httpx.Response(422, json={'error': 'Prompt blocked'})
                usage = event.get('usageMetadata') or usage
                for candidate in event.get('candidates', []):
                    if candidate.get('index', 0) != 0:
                        continue
                    for part in candidate.get('content', {}).get('parts', []):
                        if not part.get('thought') and isinstance(part.get('text'), str):
                            text.append(part['text'])
                    reason = candidate.get('finishReason') or reason
                if reason == 'STOP' and probe and text:
                    break
            answer = ''.join(text)
            if reason not in ('STOP', 'MAX_TOKENS') or not answer.strip() or (probe and reason != 'STOP'):
                return httpx.Response(422 if reason else 502, json={'error': 'No complete text'})
            token_counts = {
                'prompt_tokens': int(usage.get('promptTokenCount', 0)),
                'completion_tokens': int(usage.get('candidatesTokenCount', 0)) + int(usage.get('thoughtsTokenCount', 0)),
                'total_tokens': int(usage.get('totalTokenCount', 0)),
            }
        except (ValueError, TypeError, AttributeError, OverflowError):
            return httpx.Response(502, json={'error': 'Invalid Gemini response'})
        completion = {
            'id': 'chatcmpl-' + secrets.token_hex(12), 'created': int(time.time()),
            'model': model, 'object': 'chat.completion', 'usage': token_counts,
            'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': answer},
                         'finish_reason': 'stop' if reason == 'STOP' else 'length'}],
        }
        headers = {k:v for k,v in res.headers.items() if k.startswith(('x-ratelimit-', 'ratelimit-'))}
        return httpx.Response(200, json=completion, headers=headers)
