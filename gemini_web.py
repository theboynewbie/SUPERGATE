"""Private Gemini Web bridge. Only allow named operations and project safe fields."""
import asyncio
import json
import os
import httpx
from fastapi import Depends, HTTPException, Request, Response

NAME = 'Gemini Web'
ORIGIN = 'http://127.0.0.1:8083'
# The vault stores this reference, so key rotation never leaves stale route keys.
REFERENCE = 'internal:gemini-web'
API_KEY = os.environ.pop('SG_WEB_KEY', '')
ADMIN_KEY = os.environ.pop('SG_WEB_ADMIN', '')
ENABLED = bool(API_KEY and ADMIN_KEY)
if (API_KEY or ADMIN_KEY) and (not ENABLED or API_KEY == ADMIN_KEY or
        any(len(s)<32 or not s.isascii() or not s.isalnum() for s in (API_KEY,ADMIN_KEY))):
    raise RuntimeError('Gunakan dua kunci Gemini Web terpisah, masing-masing minimal 32 karakter alfanumerik.')

def require_web():
    if not ENABLED:
        raise HTTPException(503, 'Layanan Gemini Web belum dikonfigurasi.')

async def call(method, path, payload=None):
    require_web()
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
            res = await client.request(method, ORIGIN+'/admin/api/'+path,
                headers={'Authorization':'Bearer '+ADMIN_KEY}, json=payload)
            if res.status_code == 400:
                raise HTTPException(400,'Gateway menolak data. Periksa format dan indeks akun.')
            if not res.is_success:
                raise HTTPException(502,'Permintaan admin ditolak gateway.')
            obj = res.json()
            if isinstance(obj,dict):
                return obj
    except (httpx.HTTPError,ValueError):
        pass
    raise HTTPException(502,'Layanan Gemini Web tidak merespons dengan benar. Periksa container dan kunci internal.')

# Only return fixed messages. Upstream details may contain session data or URLs.
CHECK_ERRORS = (
    (('出口被上游限流', 'http 429', '/sorry/'), 'limited',
     'Google membatasi permintaan. Tunggu sebelum mencoba lagi.'),
    (('拿不到出口',), 'capacity',
     'Jalur keluar gateway sedang tidak tersedia. Tunggu hingga kapasitas tersedia.'),
    (('缺 osid',), 'incomplete',
     'Data sesi tidak lengkap. Periksa login akun yang dipilih di Gemini.'),
    (('cookie 已失效', 'cookie 无效', 'no snlm0e', 'http 401'), 'login',
     'Google tidak mengenali sesi. Periksa login dan indeks akun di Gemini.'),
    (('no such host', 'dns', 'temporary failure in name resolution', 'dial tcp: lookup'), 'dns',
     'Nama host tidak dapat ditemukan. Periksa DNS container gemini-web.'),
    (('x509:', 'certificate', 'tls:'), 'tls',
     'Koneksi TLS gagal. Periksa waktu server dan sertifikat di container gemini-web.'),
    (('timeout', 'timed out', 'deadline exceeded'), 'timeout',
     'Waktu tunggu habis. Periksa koneksi dari container gemini-web ke Google.'),
    (('http 403', 'http 451', 'access denied'), 'denied',
     'Akses ke Google ditolak. Periksa ketersediaan layanan untuk akun dan jaringan ini.'),
    (('network is unreachable', 'connection refused', 'connection reset', 'dial tcp', 'eof'), 'network',
     'Koneksi gateway ke Google gagal. Periksa jaringan keluar container gemini-web.'),
    (('http 500', 'http 502', 'http 503', 'http 504'), 'upstream',
     'Layanan tujuan sedang bermasalah. Coba lagi nanti.'),
)


def check_summary(result):
    if result.get('ok') is True:
        return dict(ok=True, code='valid', message='Sesi Google valid.')
    detail = str(result.get('detail') or '').lower()
    for markers, code, message in CHECK_ERRORS:
        if any(marker in detail for marker in markers):
            return dict(ok=False, code=code, message=message)
    return dict(ok=False, code='unknown',
                message='Penyebab belum dikenali. Periksa log lokal gemini-web pada waktu pengujian.')


def public_summary(accounts, requests, config):
    stats = {}
    history = requests.get('items') or []
    for r in history:
        usage = stats.setdefault(int(r.get('account_id') or 0),dict(calls=0,tokens=0))
        usage['calls'] += 1
        usage['tokens'] += sum(int(r.get(k) or 0) for k in ('prompt_tokens','output_tokens'))
    items = []
    for a in accounts['items']:
        aid = int(a['id'])
        health = a.get('health')
        items.append(dict(id=aid,label=str(a.get('label') or '')[:64],
            enabled=a.get('status')=='enabled',
            health=health if health in ('ok','dead','disabled') else 'unknown',
            failures=int(a.get('fail_count') or 0),last_ok=int(a.get('last_ok_at') or 0),
            last_used=int(a.get('last_used_at') or 0),
            **stats.get(aid,dict(calls=0,tokens=0))))
    return dict(accounts=items, sample=len(history),anonymous=stats.get(0,{}).get('calls',0),
                strict=config.get('strict_model'),multi_turn=config.get('multi_turn'))

def register(app, guard):
    lock = asyncio.Lock()

    @app.get('/admin/gemini-web/status')
    async def status(response:Response, auth=Depends(guard)):
        response.headers['Cache-Control']='no-store'
        accounts,requests,settings = await asyncio.gather(call('GET','cookies'),
            call('GET','requests?limit=500'),call('GET','config'))
        try:
            return public_summary(accounts,requests,settings['config'])
        except (ValueError,AttributeError,TypeError,KeyError):
            raise HTTPException(502,'Format data Gemini Web tidak dikenali.')

    @app.post('/admin/gemini-web/manage')
    async def manage(request:Request, auth=Depends(guard)):
        # Authenticate before decoding sensitive input. Never echo validation payloads.
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>131072:
                raise HTTPException(413,'Data akun terlalu besar.')
        try:
            b=json.loads(raw)
        except (ValueError,RecursionError):
            raise HTTPException(400,'Format tidak valid.')
        if not isinstance(b,dict):
            raise HTTPException(400)
        op=b.get('action')
        async with lock:
            if op=='strict':
                flag=b.get('enabled')
                config=(await call('GET','config')).get('config')
                if type(flag)!=bool or not isinstance(config,dict) or type(config.get('strict_model'))!=bool:
                    raise HTTPException(400,'Pengaturan tidak tersedia.')
                config['strict_model']=flag
                await call('PUT','config',config)
            elif op=='add':
                label,cookie,index=b.get('label'),b.get('session'),b.get('index',0)
                if not (isinstance(label,str) and 0<len(label.strip())<=64 and
                        isinstance(cookie,str) and cookie.strip() and type(index)==int and 0<=index<=9):
                    raise HTTPException(400,'Periksa label, sesi dan indeks akun.')
                await call('POST','cookies',dict(label=label.strip(),cookie=cookie.strip(),authuser=index))
            else:
                aid=b.get('id')
                if type(aid)!=int or not 0<aid<2**63:
                    raise HTTPException(400)
                path=f'cookies/{aid}'
                if op=='check':
                    result=await call('POST',path+'/check')
                    return check_summary(result)
                if op=='delete':
                    await call('DELETE',path)
                elif op=='enable' and type(b.get('enabled'))==bool:
                    await call('PATCH',path,{'status':'enabled' if b['enabled'] else 'disabled'})
                else:
                    raise HTTPException(400)
        return {'ok':True}
