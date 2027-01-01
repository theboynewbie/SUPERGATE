import os, sqlite3, secrets, hashlib, base64, time, json
from pathlib import Path
from contextlib import nullcontext
import provider_keys as pk
import adaption
import quota
import gemini_web as web
import gemini_monitor
from gemini_text import supports_native, native_text
import httpx
from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.responses import FileResponse, StreamingResponse, Response
from cryptography.fernet import Fernet

username = os.environ.get('ADMIN_USERNAME','muis24').strip()
admin = os.environ.pop('ADMIN_PASSWORD','') or os.environ.get('ADMIN_TOKEN','')
master = os.environ['MASTER_KEY']
if not username or len(admin)<12 or len(master)<32 or admin == master:
    raise RuntimeError('Isi username, password minimal 12 karakter dan MASTER_KEY terpisah minimal 32 karakter')
vault = Fernet(base64.urlsafe_b64encode(hashlib.sha256(master.encode()).digest()))
db = sqlite3.connect(os.getenv('DB','data.db'), isolation_level=None,check_same_thread=False)
db.row_factory = sqlite3.Row
sql = db.execute
sql("""
CREATE TABLE IF NOT EXISTS routes(
 id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT, model TEXT, secret BLOB, active INTEGER DEFAULT 1)
""")
sql("""CREATE TABLE IF NOT EXISTS clients(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, digest TEXT UNIQUE, quota INTEGER,
 day TEXT, used INTEGER DEFAULT 0, active INTEGER DEFAULT 1)""")
sql("""CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP, name TEXT,
 provider TEXT, status INTEGER, ms INTEGER, tokens INTEGER)""")
hosts = dict(OpenAI='https://api.openai.com/v1', Groq='https://api.groq.com/openai/v1',
             OpenRouter='https://openrouter.ai/api/v1', Gemini='https://generativelanguage.googleapis.com/v1beta/openai',
             DeepSeek='https://api.deepseek.com/v1')
hosts.update(pk.EXTRA)
hosts[web.NAME]=web.ORIGIN+'/v1'

def connection(provider,key):
    if provider==web.NAME:
        web.require_web()
        key=web.API_KEY
    return pk.connection(provider,hosts[provider],key)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

def rows(query):
    return list(map(dict,sql(query)))

from email.utils import parsedate_to_datetime
sql("""CREATE TABLE IF NOT EXISTS budgets(
 provider TEXT PRIMARY KEY, rpd INTEGER DEFAULT 0, rpm INTEGER DEFAULT 0,
 day TEXT, used INTEGER DEFAULT 0, until_ts INTEGER DEFAULT 0)""")
sql("""CREATE TABLE IF NOT EXISTS members(
 route INTEGER PRIMARY KEY, tier TEXT, coding INTEGER)""")
sql("CREATE TABLE IF NOT EXISTS traffic(id INTEGER PRIMARY KEY AUTOINCREMENT,provider TEXT, ts INTEGER, tokens INTEGER DEFAULT 0)")
sql("CREATE INDEX IF NOT EXISTS traffic_time ON traffic(ts)")
sql("CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY, strategy TEXT, paid INTEGER)")
sql("INSERT OR IGNORE INTO policy VALUES(1,'smart',0)")
for provider in hosts:
    sql('INSERT OR IGNORE INTO budgets(provider) VALUES(?)',(provider,))

sql("CREATE TABLE IF NOT EXISTS turns(model TEXT PRIMARY KEY,provider TEXT)")

sql("CREATE TABLE IF NOT EXISTS safety(id INTEGER PRIMARY KEY, free_only INTEGER)")
sql("INSERT OR IGNORE INTO safety VALUES(1,1)")
sql("""CREATE TABLE IF NOT EXISTS checks(
 route INTEGER,source TEXT,status INTEGER,stamp TEXT,limits TEXT,PRIMARY KEY(route,source))""")

quotas=quota.Quotas(sql)

def observe(route,source,status,headers=None):
    fields=('limit-requests','remaining-requests','reset-requests',
            'limit-tokens','remaining-tokens','reset-tokens','limit','remaining','reset')
    limits={}
    if headers:
        for field in fields:
            val=headers.get('x-ratelimit-'+field) or headers.get('ratelimit-'+field)
            if val:
                limits[field]=val[:50]
        if headers.get('retry-after'):
            limits['retry-after']=headers['retry-after'][:50]
    sql('INSERT OR REPLACE INTO checks VALUES(?,?,?,CURRENT_TIMESTAMP,?)',
        (route,source,status,json.dumps(limits)))

async def discover(body, client=None):
    rid=body.get('id')
    if isinstance(rid,int):
        row=sql('SELECT * FROM routes WHERE id=?',(rid,)).fetchone()
        if not row:
            raise HTTPException(404,'Rute tidak ada')
        p,k=row['provider'],vault.decrypt(row['secret']).decode()
    else:
        rid=None
        p,k=str(body.get('provider','')),str(body.get('secret','')).strip()
        if p==web.NAME:
            k=web.REFERENCE
        if p not in hosts or not k or not k.isascii() or not k.isprintable():
            raise HTTPException(400,'Isi kunci provider')
    started=time.monotonic()
    try:
        async with (nullcontext(client) if client else httpx.AsyncClient(timeout=12,trust_env=False)) as http:
            p,k=pk.classify(p,k)
            if p==pk.CLOUD:
                k=await pk.with_account(http,hosts[p],k)
            base,headers=connection(p,k)
            if p=='OpenRouter':
                check=await http.get(hosts[p]+'/key',headers=headers,timeout=12)
                if check.status_code!=200:
                    if rid:
                        observe(rid,'Model',check.status_code,check.headers)
                    raise HTTPException(502,f'Pemeriksaan kunci ditolak (HTTP {check.status_code})')
            # Prefer Gemini's native catalog for supportedGenerationMethods and displayName.
            native=p=='Gemini' and hosts[p].endswith('/openai')
            url=hosts[p].removesuffix('/openai')+'/models' if native else hosts[p]+'/models'
            if p==adaption.NAME:
                url=base+'/stacks'
            params={'pageSize':1000} if native else {}
            if p==pk.CLOUD:
                url=base.removesuffix('/v1')+'/models/search'
                params={'per_page':100,'page':1}
            catalog={}
            seen=set()
            for _ in range(50):
                res=await http.get(url,params=params,timeout=12,headers={'x-goog-api-key':k} if native else headers)
                if native and not seen and res.status_code in (400,404,405):
                    native=False
                    url=hosts[p]+'/models'
                    params={}
                    continue
                if p=='CoArena' and res.status_code in (401,403):
                    pk.check_coarena(res)
                if res.status_code!=200:
                    if rid:
                        observe(rid,'Model',res.status_code,res.headers)
                    raise HTTPException(502,f'Daftar model ditolak (HTTP {res.status_code})')
                obj=res.json()
                for item in obj.get('data',obj.get('models',obj.get('result',[]))):
                    value=item.get('name') if p==pk.CLOUD else item.get('id') or item.get('name')
                    if p==adaption.NAME:
                        value=adaption.item_id(item)
                        if not adaption.valid(value):
                            continue
                    if not isinstance(value,str) or not value:
                        continue
                    name=value.removeprefix('models/') if p=='Gemini' else value
                    methods=item.get('supportedGenerationMethods')
                    output=(item.get('architecture') or {}).get('output_modalities')
                    chat=None
                    if p==pk.CLOUD:
                        chat=(item.get('task') or {}).get('name')=='Text Generation'
                    elif methods is not None:
                        chat='generateContent' in methods
                    elif output is not None:
                        chat='text' in output
                    if item.get('active') is False or name in ('auto','coding','pool'):
                        chat=False
                    label=item.get('displayName') or item.get('name') or name
                    catalog[name]=dict(id=name,label=str(label).removeprefix('models/'),chat=chat,eligible=pk.eligible(p,item))
                if p==pk.CLOUD and params['page']<obj.get('result_info',{}).get('total_pages',1):
                    params['page']+=1
                    continue
                cursor=obj.get('nextPageToken') or obj.get('next_page_token')
                if p==adaption.NAME and obj.get('has_more') and obj.get('data'):
                    cursor=obj['data'][-1]['id']
                if not cursor:
                    break
                if cursor in seen:
                    raise ValueError
                seen.add(cursor)
                params['after' if p==adaption.NAME else 'pageToken' if 'nextPageToken' in obj else 'page_token']=cursor
            else:
                raise ValueError
        if not catalog:
            raise ValueError
    except httpx.TimeoutException as exc:
        if rid:
            observe(rid,'Model',504)
        stage='koneksi' if isinstance(exc,httpx.ConnectTimeout) else 'respons'
        raise HTTPException(504,f'Katalog {p} · {time.monotonic()-started:.1f} dtk. Batas waktu {stage} terlewati. Tes chat belum dimulai.')
    except (httpx.HTTPError,AttributeError,ValueError,TypeError):
        if rid:
            observe(rid,'Model',502)
        raise HTTPException(502,'Tidak dapat membaca daftar model. Periksa koneksi dan izin kunci.')
    if rid:
        observe(rid,'Model',200,res.headers)
    reading=quota.openrouter(check) if p=='OpenRouter' else None
    if reading and rid:
        current=routes_list(rid)
        if current:
            quotas.record(current[0],reading)
    return dict(models=sorted(catalog),catalog=list(catalog.values()),reading=reading)

_syncing=set()
async def sync_router(r,key):
    try:
        async with httpx.AsyncClient(timeout=5,trust_env=False) as client:
            _,headers=pk.connection('OpenRouter',hosts['OpenRouter'],key)
            res=await client.get(hosts['OpenRouter']+'/key',headers=headers)
            current=routes_list(r['id'])
            if res.status_code==200 and current and quotas.bucket(current[0])==quotas.bucket(r):
                quotas.record(r,quota.openrouter(res))
    except httpx.HTTPError:
        pass
    finally:
        _syncing.discard(quotas.bucket(r))

def schedule_sync(r,key):
    bucket=quotas.bucket(r)
    if bucket in _syncing or not quota.free_model(r['model']) or r['mode']!='auto':
        return
    q=r.get('quota')
    if q and q['left']>1 and time.time()-q['stamp']<60:
        return
    _syncing.add(bucket)
    task=asyncio.create_task(sync_router(r,key))
    sync_tasks.add(task)
    task.add_done_callback(sync_tasks.discard)

sync_tasks=set()


# Serialize model tests so they respect local budgets.
import asyncio
from cryptography.fernet import InvalidToken
setup_lock = asyncio.Lock()
sql("""CREATE TABLE IF NOT EXISTS keyinfo(
 route INTEGER PRIMARY KEY, preferred INTEGER DEFAULT 0, calls INTEGER DEFAULT 0,
 successes INTEGER DEFAULT 0, total_tokens INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0)""")

# Google quotas are shared by keys within a project. Unknown projects stay conservative.
sql("CREATE TABLE IF NOT EXISTS gemini_routes(route INTEGER PRIMARY KEY, project TEXT NOT NULL)")
sql("CREATE TABLE IF NOT EXISTS gemini_wait(project TEXT PRIMARY KEY, until_ts INTEGER NOT NULL)")

def project_number(value):
    if not isinstance(value,str) or (value and not (
            value.isascii() and value.isdigit() and 1<=len(value)<=20 and not value.startswith('0'))):
        raise HTTPException(400,'Isi nomor proyek Google Cloud dengan angka atau kosongkan.')
    return value

def current_project(rid):
    row=sql('SELECT project FROM gemini_routes WHERE route=?',(rid,)).fetchone()
    return row[0] if row else ''

def project_wait(p,project):
    if p!='Gemini':
        return 0
    return sql("""SELECT max(0,coalesce(max(until_ts),0)-unixepoch()) FROM gemini_wait
                  WHERE project=? OR ?=''""",(project,project)).fetchone()[0]

def assign_project(rid,project):
    row=sql("SELECT secret FROM routes WHERE provider='Gemini' AND id=?",(rid,)).fetchone()
    if not row:
        raise HTTPException(404,'Rute Gemini tidak ditemukan')
    key=vault.decrypt(row[0])
    ids=[r['id'] for r in sql("SELECT id,secret FROM routes WHERE provider='Gemini'")
         if secrets.compare_digest(key,vault.decrypt(r['secret']))]
    if any(current_project(i)!=project and project_wait('Gemini',current_project(i)) for i in ids):
        raise HTTPException(409,'Tunggu jeda berakhir sebelum mengubah proyek.')
    for i in ids:
        sql('INSERT OR REPLACE INTO gemini_routes VALUES(?,?)',(i,project))

detect=pk.detect

sql("""CREATE TABLE IF NOT EXISTS gemini_daily(
    project TEXT PRIMARY KEY, day TEXT, used INTEGER NOT NULL)""")
sql("CREATE TABLE IF NOT EXISTS gemini_minute(attempt INTEGER PRIMARY KEY, project TEXT)")
sql("CREATE TABLE IF NOT EXISTS route_turn(route INTEGER PRIMARY KEY, attempt INTEGER, until_ts INTEGER DEFAULT 0)")

def use_attempt(p,project='',rid=None):
    sql("""UPDATE budgets SET used=CASE WHEN day=date('now') THEN used+1 ELSE 1 END,
           day=date('now') WHERE provider=?""",(p,))
    sql("DELETE FROM traffic WHERE ts<=unixepoch()-60")
    attempt=sql('INSERT INTO traffic(provider,ts) VALUES(?,unixepoch())',(p,)).lastrowid
    if rid is not None:
        sql('INSERT OR REPLACE INTO route_turn(route,attempt) VALUES(?,?)',(rid,attempt))
    if p=='Gemini':
        sql("DELETE FROM gemini_minute WHERE attempt NOT IN (SELECT id FROM traffic)")
        sql("INSERT INTO gemini_minute VALUES(?,?)",(attempt,project))
        sql("""INSERT INTO gemini_daily VALUES(?,date('now'),1)
               ON CONFLICT(project) DO UPDATE SET day=excluded.day,
               used=CASE WHEN day=excluded.day THEN used+1 ELSE 1 END""",(project,))
    return attempt

async def quick_setup(b,progress=None):
    if progress is None:
        progress={}
    progress['phase']='Memeriksa katalog provider'
    async with httpx.AsyncClient(timeout=httpx.Timeout(90,connect=10,write=15,pool=10),trust_env=False) as http:
        return await _quick_setup(b,http,progress)

async def _quick_setup(b,http,progress):
    selected=b.get('model')
    new_web=b.get('provider')==web.NAME and b.get('id') is None
    if new_web:
        web.require_web()
        if not selected:
            raise HTTPException(400,'Pilih model Gemini Web.')
    tier=b.get('tier','free')
    if selected is not None and (not isinstance(selected,str) or not 0<len(selected)<=150 or (not new_web and type(b.get('id'))!=int)):
        raise HTTPException(400,'Pilih model untuk kunci tersimpan.')
    if tier not in ('free','paid') or b.get('confirmed') is not True:
        raise HTTPException(400,'Konfirmasi tarif sebelum tes.')
    if tier=='paid' and (selected is None or policy()['free_only']):
        raise HTTPException(403,'Mode gratis aktif atau model berbayar belum dipilih.')
    rid=b.get('id')
    if rid is not None:
        if type(rid)!=int:
            raise HTTPException(400)
        old=sql('SELECT * FROM routes WHERE id=?',(rid,)).fetchone()
        if not old:
            raise HTTPException(404,'Rute tidak ada')
        p,k=old['provider'],vault.decrypt(old['secret']).decode()
    elif new_web:
        p,k=web.NAME,web.REFERENCE
    else:
        k=str(b.get('secret','')).strip()
        p,k=pk.classify(b.get('provider'),k)
        if p==pk.CLOUD:
            k=await pk.with_account(http,hosts[p],k)
    if p not in hosts or (selected is None and p not in pk.QUICK) or not k.isascii() or not k.isprintable() or len(k)<(10 if p=='AI Horde' else 12) or ' ' in k:
        raise HTTPException(400,'Key tidak dikenali. Pilih provider atau gunakan pengaturan manual.')
    if p==adaption.NAME and selected is None and b.get('stack_paid') is True:
        if policy()['free_only']:
            raise HTTPException(403,'Mode gratis aktif. Tes stack berbayar dibatalkan.')
        tier='paid'
    if detect(k) and detect(k)!=p:
        raise HTTPException(400,'Awalan key tidak sesuai dengan provider.')
    project=project_number(b.get('project',current_project(rid))) if p=='Gemini' else ''
    if p==web.NAME:
        web.require_web()
        if not selected:
            raise HTTPException(400,'Gunakan Pilih model di menu Gemini Web.')
        if sql('SELECT 1 FROM routes WHERE provider=? AND model=? AND id!=?',(p,selected,rid or 0)).fetchone():
            raise HTTPException(409,'Model ini sudah ada. Atur rute yang tersimpan.')
    elif rid is None:
        for row in sql('SELECT id,secret FROM routes WHERE provider=?',(p,)):
            if secrets.compare_digest(vault.decrypt(row['secret']),k.encode()):
                raise HTTPException(409,f"Sudah ada sebagai #{row['id']}. Gunakan Atur otomatis pada key itu.")
    if not available(route_budget(budgets()[p],project)) or project_wait(p,project):
        raise HTTPException(429,'Provider sedang dijeda atau batas lokal tercapai.')
    if p==adaption.NAME and selected is None:
        stack=b.get('stack') or (old['model'] if rid else adaption.DEFAULT)
        if not adaption.valid(stack):
            raise HTTPException(400,'Isi ID stack Adaption dengan format stack/nama-stack.')
        result=dict(reading=None)
        options=[stack]
    else:
        result=await discover(dict(provider=p,secret=k),client=http)
    if selected is not None:
        item=next((x for x in result['catalog'] if x['id']==selected),None)
        if not item or item['chat'] is False:
            raise HTTPException(422,'Model tidak ada dalam katalog saat ini atau tidak mendukung chat.')
        if tier=='free' and not item['eligible']:
            raise HTTPException(422,'Katalog tidak mengonfirmasi tarif nol untuk model ini.')
        if p=='OpenRouter' and tier=='free' and not selected.endswith(':free') and selected!='openrouter/free':
            raise HTTPException(422,'Gunakan varian gratis OpenRouter atau pilih tarif berbayar.')
        options=[selected]
    elif p!=adaption.NAME:
        # Provider order, prioritizing declared generation capability over unknowns.
        options=[]
        for item in sorted(result['catalog'],key=lambda x:x['chat'] is not True):
            name=item['id']
            if not item['eligible'] or item['chat'] is False or not name or len(name)>150:
                continue
            if p=='OpenRouter' and not (name.endswith(':free') or name=='openrouter/free'):
                continue
            if any(word in name.lower() for word in ('embedding','-tts','image','audio','whisper','video','-live','moderation','transcrib','rerank','guard')):
                continue
            options.append(name)
    if not options:
        raise HTTPException(422,'Tidak ada model chat yang cocok dalam katalog. Periksa paket dan model secara manual.')
    tool={'type':'function','function':{'name':'ping','description':'Test connectivity',
          'parameters':{'type':'object','properties':{}}}}
    chat_only=p in pk.EXTRA if selected is None else b.get('chat_only') is True
    base,headers=connection(p,k)
    pending=deque(options[:3])
    router_reading=result['reading']
    unavailable=None
    for index in range(3):
        if not pending:
            break
        m=pending.popleft()
        if not available(route_budget(budgets()[p],project)) or project_wait(p,project):
            raise HTTPException(429,'Batas lokal tercapai.')
        if tier=='paid' and policy()['free_only']:
            raise HTTPException(403,'Mode gratis aktif.')
        existing=routes_list(rid) if rid else []
        if existing and existing[0]['model']==m and existing[0]['quota_wait']:
            raise HTTPException(429,'Kuota rute belum tersedia. Periksa Kuota pool.')
        probe_route=dict(id=rid,provider=p,model=m,project=project,
                         account=existing[0]['account'] if existing else '')
        if router_reading and quota.free_model(m):
            if not router_reading[1]:
                raise HTTPException(429,'Kuota harian model gratis OpenRouter habis.')
            quotas.record(probe_route,router_reading)
            router_reading=None
        deferred=rid is None and p not in ("Gemini","Groq","OpenRouter")
        if not deferred:
            quotas.attempt(probe_route)
        attempt=use_attempt(p,project)
        prompt='Reply OK.' if chat_only else 'Call the ping tool once. No text.'
        payload=dict(model=m,messages=[dict(role='user',content=prompt)],max_tokens=1024)
        if p=='Gemini' and m=='gemini-helium':
            payload['reasoning_effort']='minimal'
        if not chat_only:
            payload.update(tools=[tool],tool_choice='auto')
        native=chat_only and supports_native(p,m,{'messages':payload['messages']})
        protocol='Adaption Responses' if p==adaption.NAME else 'Gemini native' if native else p+' / chat completions'
        progress['phase']='Menunggu respons '+protocol
        started=time.monotonic()
        try:
            if p==adaption.NAME:
                res=await adaption.send(http,base,headers,m,payload)
            elif native:
                res=await native_text(http,hosts[p],k,m,payload['messages'],probe=True,progress=progress)
            else:
                async with http.stream('POST',base+'/chat/completions',headers=headers,json=payload) as res:
                    progress['phase']='Membaca jawaban '+protocol
                    await res.aread()
        except httpx.TimeoutException as exc:
            elapsed=time.monotonic()-started
            if isinstance(exc,httpx.ConnectTimeout):
                detail='Koneksi ke server provider belum terbentuk. Periksa DNS dan HTTPS keluar dari container.'
            elif isinstance(exc,httpx.WriteTimeout):
                detail='Pengiriman permintaan ke provider terhenti.'
            elif isinstance(exc,httpx.PoolTimeout):
                detail='Tidak mendapat koneksi dari pool HTTP.'
            elif progress['phase'].startswith('Membaca'):
                detail='Koneksi berhasil, tetapi aliran respons terhenti.'
            else:
                detail='Permintaan terkirim, tetapi header respons belum diterima.'
            if rid:
                observe(rid,'Tes',504)
            raise HTTPException(504,f'{protocol} · {m} · {elapsed:.1f} dtk. {detail} Model lama tidak diubah.')
        except httpx.HTTPError as exc:
            if rid:
                observe(rid,'Tes',502)
            raise HTTPException(502,f'Koneksi {protocol} bermasalah ({type(exc).__name__}).')
        if p=='Groq':
            quotas.record(probe_route,quota.groq(res.headers))
        if rid and res.status_code!=200:
            observe(rid,'Tes',res.status_code,res.headers)
        if p=='CoArena' and res.status_code in (200,401,403):
            pk.check_coarena(res)
        if p=='Gemini' and res.status_code==503:
            delay=max(2**index,retry_seconds(res.headers.get('retry-after'),0))
            state='Model lama tetap tersimpan.' if rid else 'Kunci belum disimpan.'
            unavailable=HTTPException(503,
                f'Gemini · {m} sementara tidak tersedia (HTTP 503). {state} '
                f'Coba lagi dalam {delay} detik atau pilih model lain.')
            # A manually selected model is a single, explicit test. Do not
            # hold the shared setup queue for long provider retry windows.
            if selected is not None or index==2 or delay>10:
                raise unavailable
            if not pending:
                pending.append(m)
            progress['phase']=f'Gemini HTTP 503 · menunggu {delay} dtk sebelum mencoba {pending[0]}'
            await asyncio.sleep(delay)
            continue
        if res.content.lstrip().startswith(b'<'):
            raise HTTPException(502,f'{p} mengembalikan HTML saat tes model (HTTP {res.status_code}). Periksa koneksi keluar server.')
        if res.status_code==429:
            cooldown(p,429,await quota.retry_hint(p,res),project,rid,probe_route)
            raise HTTPException(429,'Provider membatasi permintaan. Tunggu cooldown dan cek kuota proyek.')
        if res.status_code in (401,403):
            raise HTTPException(403,'Kunci ditolak atau tidak punya izin chat.')
        if p==adaption.NAME and res.status_code in (400,404,422):
            raise HTTPException(422,f'Adaption Labs menolak tes (HTTP {res.status_code}). Periksa ID stack dan organisasi pemilik key.')
        if res.status_code in (400,404,422):
            if selected is not None:
                raise HTTPException(422,f'Tes model ditolak (HTTP {res.status_code}). Rute lama tetap tersimpan.')
            continue
        if res.status_code!=200:
            raise HTTPException(502,f'Tes chat gagal (HTTP {res.status_code}).')
        sql('UPDATE traffic SET tokens=? WHERE rowid=?',(tokens(res.content),attempt))
        try:
            msg=res.json()['choices'][0]['message']
            coding=not chat_only and any(t.get('function',{}).get('name')=='ping' for t in msg.get('tool_calls') or [])
            if not coding and not msg.get('content'):
                if selected is not None:
                    if res.json()['choices'][0].get('finish_reason')=='length':
                        raise HTTPException(422,'Respons tes mencapai batas token sebelum jawaban selesai.')
                    raise HTTPException(422,'Provider tidak memberi jawaban teks atau panggilan tool pada tes ini.')
                continue
        except (ValueError,IndexError,TypeError,KeyError,AttributeError):
            continue
        sql('BEGIN IMMEDIATE')
        try:
            if rid is None:
                rid=sql('INSERT INTO routes(provider,model,secret) VALUES(?,?,?)',
                        (p,m,vault.encrypt(k.encode()))).lastrowid
            elif not sql('UPDATE routes SET model=?,active=1 WHERE id=?',(m,rid)).rowcount:
                raise HTTPException(409,'Rute sudah dihapus.')
            sql("INSERT OR REPLACE INTO members VALUES(?,?,?)",(rid,tier,coding))

            sql('INSERT OR IGNORE INTO keyinfo(route) VALUES(?)',(rid,))
            sql('UPDATE keyinfo SET blocked=0 WHERE route=?',(rid,))
            if p=='Gemini':
                assign_project(rid,project)
            if deferred:
                probe_route['id']=rid
                quotas.attempt(probe_route)
            quotas.success(probe_route)
            observe(rid,'Tes',200,res.headers)
            sql('COMMIT')
        except Exception:
            sql('ROLLBACK')
            raise
        return dict(id=rid,provider=p,model=m,coding=coding,protocol=protocol)
    if unavailable:
        raise unavailable
    raise HTTPException(422,'Tidak ada model yang lolos tes. Cek ID, izin chat dan dukungan tools.')


def policy():
    return dict(sql('SELECT policy.*,free_only FROM policy JOIN safety USING(id)').fetchone())

def budgets():
    result={x['provider']:x for x in rows("""SELECT b.provider,rpd,rpm,q.mode,q.legacy,
        CASE WHEN day=date('now') THEN used ELSE 0 END used,
        max(0,until_ts-unixepoch()) wait,
        count(t.ts) recent,coalesce(sum(t.tokens),0) tpm
        FROM budgets b JOIN quota_mode q ON q.provider=b.provider LEFT JOIN traffic t ON b.provider=t.provider AND t.ts>unixepoch()-60
        GROUP BY b.provider""")}

    # Older databases have only provider totals. Keep that usage as a shared
    # debit until reset, without assigning it to an arbitrary project.
    g=result['Gemini']
    g['projects']={r['project']:r for r in rows("""
        SELECT project,used FROM gemini_daily WHERE day=date('now') AND project!=''""")}
    for r in rows("""SELECT project,count(*) recent,sum(tokens) tpm FROM traffic
            JOIN gemini_minute ON attempt=id WHERE ts>unixepoch()-60 AND project!=''
            GROUP BY project"""):
        g['projects'].setdefault(r['project'],{'used':0}).update(r)
    return result

def route_budget(b,project):
    if b['provider']!='Gemini' or not project:
        return b
    usage=b['projects'].get(project,{})
    return dict(b,**{k:usage.get(k,0) for k in ('used','recent','tpm')})

def combined_budget(b,routes):
    if b['provider']!='Gemini':
        return b
    projects={x['project'] for x in routes if x['provider']=='Gemini' and x['project']}
    count=max(1,len(projects))
    # Unassigned attempts count once, even after project numbers are filled in.
    out=dict(b,rpd=b['rpd']*count,rpm=b['rpm']*count)
    for field in ('used','recent','tpm'):
        out[field]=max(0,b[field]-sum(u.get(field,0) for key,u in b['projects'].items()
                                      if key not in projects)) if projects else b[field]
    return out

def routes_list(rid=None):
    query="""SELECT id,provider,model,active,
            (SELECT mode FROM quota_mode WHERE provider=routes.provider) mode,
            coalesce((SELECT label FROM quota_account WHERE route=routes.id),'') account,
            coalesce(tier,'off') tier,coalesce(coding,0) coding,
            coalesce(preferred,0) preferred,coalesce(calls,0) calls,coalesce(successes,0) successes,
            coalesce(total_tokens,0) total_tokens,coalesce(blocked,0) blocked,
            coalesce(g.project,'') project,coalesce(rt.attempt,0) last_turn,
            CASE WHEN provider='Gemini' THEN max(0,coalesce(rt.until_ts,0)-unixepoch(),coalesce(w.until_ts,
            CASE WHEN g.project IS NULL OR g.project='' THEN (SELECT max(until_ts) FROM gemini_wait) END,0)-unixepoch())
            ELSE max(0,coalesce(rt.until_ts,0)-unixepoch()) END project_wait
            FROM routes LEFT JOIN members ON id=members.route LEFT JOIN keyinfo ON id=keyinfo.route
            LEFT JOIN route_turn rt ON rt.route=id LEFT JOIN gemini_routes g ON g.route=id LEFT JOIN gemini_wait w ON w.project=g.project"""
    result=rows(query+' ORDER BY preferred DESC,id') if rid is None else list(map(dict,sql(query+' WHERE id=?',(rid,))))
    quotas.decorate(result)
    return result

def configure(b):
    if 'strategy' in b:
        if b['strategy'] not in ('smart','priority','round'):
            raise HTTPException(400,'Strategi tidak dikenal')
        sql('UPDATE policy SET strategy=?,paid=?',(b['strategy'],b.get('paid') is True))
        return
    route=sql('SELECT provider FROM routes WHERE id=?',(b.get('id'),)).fetchone()
    mode=b.get('mode','manual')
    account=b.get('account','')
    if mode not in ('auto','adaptive','manual') or not isinstance(account,str) or len(account)>48 or pk.detect(account) or any(
            not (ch.isalnum() or ch in '-_.') for ch in account):
        raise HTTPException(400,'Periksa mode kuota dan label akun (huruf, angka, titik, - atau _).')
    try:
        daily,minute=(int(b['rpd']),int(b['rpm'])) if mode=='manual' else (0,0)
    except (ValueError,TypeError,KeyError):
        raise HTTPException(400,'Batas harus berupa angka')
    if not route or b.get('tier') not in ('off','free','paid') or not 0<=daily<=100000000 or not 0<=minute<=1000000 or (mode=='manual' and not daily and b['tier']!='off'):
        raise HTTPException(400,'Isi batas harian positif untuk anggota pool')
    p=route[0]
    if mode=='manual' and not daily and sql("""SELECT 1 FROM members JOIN routes ON route=id
          WHERE provider=? AND id!=? AND tier!='off'""",(p,b['id'])).fetchone():
        raise HTTPException(400,'Provider masih memiliki anggota pool')
    sql("INSERT OR REPLACE INTO members VALUES(?,?,?)",(b['id'],b['tier'],b.get('coding') is True))
    sql("UPDATE budgets SET rpd=?,rpm=? WHERE provider=?",(daily,minute,p))
    sql("UPDATE quota_mode SET mode=?,legacy=0 WHERE provider=?",(mode,p))
    if p!='Gemini' and 'account' in b:
        sql('INSERT OR REPLACE INTO quota_account VALUES(?,?)',(b['id'],account.lower()))

def available(b):
    return not b['wait'] and (not b['rpd'] or b['used']<b['rpd']) and (not b['rpm'] or b['recent']<b['rpm'])

def allowed(x,m,cfg):
    if x['provider']==web.NAME and not web.ENABLED:
        return False
    if not x['active'] or x.get('blocked') or (cfg['free_only'] and x['tier']!='free'):
        return False
    if m in ('pool','coding'):
        return (x['tier']=='free' or (x['tier']=='paid' and cfg['paid'])) and (m!='coding' or x['coding'])
    return m in ('auto',x['model'])

def candidates(model,session):
    cfg=policy()
    budget=budgets()
    choices=[x for x in routes_list() if allowed(x,model,cfg)]
    if not choices:
        raise HTTPException(404,'Tidak ada rute yang diizinkan. Cek mode gratis dan keanggotaan pool.')
    combined=combined_budget(budget['Gemini'],choices)
    choices=[x for x in choices if not x['project_wait'] and not x['quota_wait']
             and available(route_budget(budget[x['provider']],x['project']))
             and (x['provider']!='Gemini' or available(combined))]
    budget['Gemini']=combined
    if not choices:
        raise HTTPException(429,'Semua rute sedang jeda atau mencapai batas lokal')
    # Preserve provider order and price tiers, rotating only compatible routes.
    if cfg['strategy']!='priority':
        groups={}
        for i,x in enumerate(choices):
            groups.setdefault((x['provider'],x['tier']),[]).append(i)
        def key_order(x):
            if session and cfg['strategy']=='smart':
                return digest(session+':'+x['provider']+':'+str(x['id']))
            return x['last_turn']
        for slots in groups.values():
            rotated=sorted((choices[i] for i in slots),key=key_order)
            for i,x in zip(slots,rotated):
                choices[i]=x
    if model in ('pool','coding'):
        last=sql('SELECT provider FROM turns WHERE model=?',(model,)).fetchone()
        order=list(dict.fromkeys(x['provider'] for x in choices))
        order_base=order.copy()
        if last and last[0] in order:
            i=order.index(last[0])+1
            order=order[i:]+order[:i]
        def score(x):
            p=x['provider']
            b=budget[p]
            if cfg['strategy']=='priority':
                rank=order_base.index(p)
            elif cfg['strategy']=='round':
                rank=order.index(p)
            elif session:
                rank=digest(session+':'+p)
            else:
                q=x.get('quota')
                if q:
                    rank=1-q['left']/q['limit']
                elif b['rpd']:
                    rank=b['used']/b['rpd']
                else:
                    # Unknown capacity is not zero or infinite. Prefer less-used
                    # adaptive routes without inventing a daily request limit.
                    rank=0.5
            tie=0
            if cfg['strategy']=='smart' and not session and x['source']=='adaptive':
                tie=b['used']
            return x['tier']=='paid',rank,tie
        choices.sort(key=score)
    return choices

def reserve(x,model):
    cfg=policy()
    current=next(iter(routes_list(x['id'])),None)
    p=x['provider']
    if not current or current["quota_wait"] or current["project_wait"] or current["project"]!=x["project"] or current["account"]!=x["account"] or current["model"]!=x["model"] or not allowed(current,model,cfg):
        return None
    b=budgets()[p]
    if not available(route_budget(b,current['project'])):
        return None
    if p=='Gemini' and not available(combined_budget(b,[r for r in routes_list() if allowed(r,model,cfg)])):
        return None
    if model in ('pool','coding'):
        sql('INSERT OR REPLACE INTO turns VALUES(?,?)',(model,p))
    quotas.attempt(current)
    return use_attempt(p,current["project"],current["id"])

def retry_seconds(retry,delay):
    if retry:
        try:
            delay=int(retry) if retry.isdecimal() else int(parsedate_to_datetime(retry).timestamp()-time.time())+1
        except (ValueError,TypeError,OverflowError):
            pass
    return delay

def cooldown(p,status,retry,project="",rid=None,probe=None):
    delay=retry_seconds(retry,{402:3600,429:60}.get(status,15))
    if status==429 or (status==402 and p!="Gemini"):
        current=probe or (next(iter(routes_list(rid)),None) if rid is not None else None)
        if current:
            if p!='Gemini' and rid is None and p not in ('Groq','OpenRouter'):
                return
            delay=quotas.limited(current,delay if status==402 else retry_seconds(retry,None))
            if p!='Gemini':
                return
    if rid is not None and (status>=500 or status==408):
        sql('UPDATE route_turn SET until_ts=max(until_ts,unixepoch()+?) WHERE route=?',
            (max(1,min(31536000,delay)),rid))
        return
    if p=='Gemini' and project:
        sql('''INSERT INTO gemini_wait VALUES(?,unixepoch()+?)
               ON CONFLICT(project) DO UPDATE SET until_ts=max(until_ts,excluded.until_ts)''',
            (project,max(1,min(31536000,delay))))
        return
    sql('UPDATE budgets SET until_ts=max(until_ts,unixepoch()+?) WHERE provider=?',(max(1,min(31536000,delay)),p))


def bearer(r):
    value = r.headers.get('authorization','')
    return value[7:] if value.startswith('Bearer ') else ''

from collections import deque
sessions = {}
failures = deque()
SESSION_TTL = 8 * 3600
COOKIE = 'sg_session'

def portal_request(r):
    if r.headers.get('x-supergate-portal') != '1':
        raise HTTPException(403,'Permintaan portal tidak valid')

def guard(r:Request):
    portal_request(r)
    sid = r.cookies.get(COOKIE,'')
    if sessions.get(sid,0) <= time.monotonic():
        sessions.pop(sid,None)
        raise HTTPException(401,'Silakan masuk kembali.')

web.register(app,guard)

@app.post('/admin/login')
async def login(r:Request, response:Response):
    portal_request(r)
    raw=bytearray()
    async for chunk in r.stream():
        raw.extend(chunk)
        if len(raw)>8192:
            raise HTTPException(413)
    try:
        body=json.loads(raw)
        user,pwd=body['username'],body['password']
        if not isinstance(user,str) or not isinstance(pwd,str):
            raise ValueError
        valid=secrets.compare_digest(user.encode(),username.encode()) & secrets.compare_digest(pwd.encode(),admin.encode())
    except (ValueError,TypeError,KeyError,RecursionError):
        raise HTTPException(400,'Format login tidak valid')
    now=time.monotonic()
    while failures and failures[0]<=now-60:
        failures.popleft()
    if len(failures)>=10:
        raise HTTPException(429,'Terlalu banyak percobaan. Tunggu satu menit.',headers={'Retry-After':'60'})
    if not valid:
        failures.append(now)
        raise HTTPException(401,'Username atau password salah.')
    failures.clear()
    sessions.pop(r.cookies.get(COOKIE,''),None)
    for sid in list(sessions):
        if sessions[sid]<=now:
            sessions.pop(sid)
    if len(sessions)>=32:
        sessions.pop(next(iter(sessions)))
    sid=secrets.token_urlsafe(32)
    sessions[sid]=now+SESSION_TTL
    secure=r.url.scheme=='https' or r.url.hostname not in ('localhost','127.0.0.1','::1')
    response.set_cookie(COOKIE,sid,path='/admin',max_age=SESSION_TTL,secure=secure,httponly=True,samesite='strict')
    response.headers['Cache-Control']='no-store'
    return {'ok':True}

@app.post('/admin/logout')
async def logout(r:Request,response:Response):
    portal_request(r)
    sessions.pop(r.cookies.get(COOKIE,''),None)
    response.delete_cookie(COOKIE,path='/admin',httponly=True,samesite='strict')
    return {'ok':True}

def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()

def client(r):
    c = sql('SELECT * FROM clients WHERE active=1 AND digest=?',(digest(bearer(r)),)).fetchone()
    if not c:
        raise HTTPException(401,'API key tidak aktif')
    return c

@app.get('/')
async def home():
    return FileResponse('index.html',headers={'Content-Security-Policy':"default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"})

@app.get('/health')
async def health():
    return {'ok':True}

@app.get('/admin')
async def dashboard(auth=Depends(guard)):
    routes=routes_list()
    cfg=policy()
    limits=budgets()
    for r in routes:
        if r['provider']=='Gemini':
            z=route_budget(limits['Gemini'],r['project'])
            r['usage']={k:z[k] for k in ('used','recent','tpm')}
    g=limits['Gemini']
    for name,mode in [('combined','auto'),('pool','pool')]:
        eligible=[r for r in routes if r['provider']=='Gemini' and allowed(r,mode,cfg)]
        total=combined_budget(g,eligible)
        g[name]={k:total[k] for k in ('rpd','rpm','used','recent','tpm','wait','provider')}
        ready={r['project'] for r in eligible if not r['project_wait']
               and available(route_budget(g,r['project']))}
        if any(r['project'] for r in eligible):
            ready.discard('')
        g[name]['ready']=min(max(0,total['rpd']-total['used']),
            sum(max(0,g['rpd']-route_budget(g,k)['used']) for k in ready)) if available(total) else 0
    del g['projects']
    for p,b in limits.items():
        if b['mode']=='manual':
            continue
        for name,mode in [('combined','auto'),('pool','pool')]:
            eligible=[r for r in routes if r['provider']==p and allowed(r,mode,cfg)]
            summary=quota.summary(eligible)
            b[name]=dict(summary,provider=p,wait=b['wait'],rpm=0,recent=b['recent'],
                         local=b['used'],mode=b['mode'])
            if b['wait']:
                b[name]['ready']=0
    return dict(monitoring=gemini_monitor.dashboard(routes),checks=rows('SELECT * FROM checks JOIN (SELECT id FROM routes) ON route=id ORDER BY stamp DESC'),providers=[p for p in hosts if p!=web.NAME],gemini_web=web.ENABLED,quick=pk.QUICK,prefixes=pk.PREFIX,labels=pk.LABEL,routes=routes,budgets=limits,policy=cfg,
        clients=rows("""SELECT id,name,active,quota,CASE WHEN day=date('now') THEN used ELSE 0 END used
                        FROM clients ORDER BY id DESC"""),
        events=rows('SELECT * FROM events ORDER BY id DESC LIMIT 25'),
        daily=rows("""SELECT substr(ts,1,10) day,count(*) total,sum(status=200) success,sum(tokens) tokens
                      FROM events WHERE ts>=date('now','-6 days') GROUP BY day"""))

# The portal polls a short same-origin request instead of holding a proxy connection
# open through catalog discovery and multiple upstream inference attempts.
model_jobs={}

async def run_model_test(body,progress):
    try:
        async with setup_lock:
            return {'result':await asyncio.wait_for(quick_setup(body,progress),timeout=240)}
    except HTTPException as exc:
        return {'error':exc.detail,'status':exc.status_code}
    except InvalidToken:
        return {'error':'Periksa MASTER_KEY untuk membuka kunci tersimpan.','status':409}
    except asyncio.TimeoutError:
        return {'error':f"{progress['phase']} · Tes model melewati 240 detik. Model lama tidak diubah.",'status':504}
    except Exception:
        return {'error':'Kesalahan internal saat menguji model. Periksa log container.','status':500}

@app.post('/admin/model-tests',status_code=202)
async def start_model_test(r:Request,body:dict,auth=Depends(guard)):
    owner=r.cookies[COOKIE]
    if any(user==owner and not task.done() for user,task,_ in model_jobs.values()):
        raise HTTPException(409,'Tes sebelumnya masih berjalan. Tunggu hingga selesai lalu perbarui dashboard.')
    if len(model_jobs)>=64:
        raise HTTPException(429,'Antrean tes penuh. Tunggu beberapa menit.')
    jid=secrets.token_hex(16)
    progress={'phase':'Menunggu giliran tes','start':time.monotonic()}
    task=asyncio.create_task(run_model_test(body,progress))
    model_jobs[jid]=(owner,task,progress)
    task.add_done_callback(lambda _:asyncio.get_running_loop().call_later(300,model_jobs.pop,jid,None))
    return {'job':jid}

@app.get('/admin/model-tests/{jid}')
async def model_test_status(jid:str,r:Request,response:Response,auth=Depends(guard)):
    entry=model_jobs.get(jid)
    if not entry or entry[0]!=r.cookies[COOKIE]:
        raise HTTPException(404,'Hasil tes tidak tersedia. Perbarui dashboard untuk memeriksa model aktif.')
    response.headers['Cache-Control']='no-store'
    task=entry[1]
    if not task.done():
        return {'pending':True,'phase':entry[2]['phase'],'elapsed':int(time.monotonic()-entry[2]['start'])}
    return task.result()


@app.post('/admin/{kind}')
async def change(kind:str, body:dict, auth=Depends(guard)):
    if kind=='project':
        if type(body.get('id'))!=int:
            raise HTTPException(400)
        assign_project(body['id'],project_number(body.get('project')))
        return {'ok':True}
    if kind=='quick':
        async with setup_lock:
            try:
                return await quick_setup(body)
            except InvalidToken:
                raise HTTPException(409,'Periksa MASTER_KEY yang dipakai saat menyimpan kunci lama.')
    if kind=='primary':
        rid=body.get('id')
        row=sql('SELECT provider FROM routes WHERE id=?',(rid,)).fetchone()
        if not row:
            raise HTTPException(404)
        sql('UPDATE keyinfo SET preferred=0 WHERE route IN (SELECT id FROM routes WHERE provider=?)',(row[0],))
        sql('INSERT OR IGNORE INTO keyinfo(route) VALUES(?)',(rid,))
        sql('UPDATE keyinfo SET preferred=1 WHERE route=?',(rid,))
        return {'ok':True}
    if kind=='discover':
        try:
            return await discover(body)
        except InvalidToken:
            raise HTTPException(409,'Periksa MASTER_KEY untuk membuka kunci provider.')
    if kind=='safety':
        if not isinstance(body.get('free_only'),bool):
            raise HTTPException(400)
        sql('UPDATE safety SET free_only=?',(body['free_only'],))
        if body['free_only']:
            sql('UPDATE policy SET paid=0')
        return {'ok':True}
    if kind=='pool':
        if body.get('paid') and policy()['free_only']:
            raise HTTPException(400,'Mode gratis aktif')
        configure(body)
        return {'ok':True}
    if kind not in ('routes','clients'):
        raise HTTPException(404)
    if isinstance(body.get('id'),int):
        if body.get('delete') is True:
            if kind=='routes':
                sql('DELETE FROM quota_account WHERE route=?',(body['id'],))
                sql('DELETE FROM gemini_routes WHERE route=?',(body['id'],))
                sql('DELETE FROM route_turn WHERE route=?',(body['id'],))
                sql('DELETE FROM keyinfo WHERE route=?',(body['id'],))
                sql('DELETE FROM members WHERE route=?',(body['id'],))
                sql('DELETE FROM checks WHERE route=?',(body['id'],))
            sql(f'DELETE FROM {kind} WHERE id=?',(body['id'],))
        else:
            if kind=='routes':
                sql('UPDATE keyinfo SET blocked=0 WHERE route=?',(body['id'],))
            sql(f'UPDATE {kind} SET active=1-active WHERE id=?',(body['id'],))
    elif kind=='routes':
        p,m,k = [str(body.get(x,'')).strip() for x in ('provider','model','secret')]
        if p==web.NAME or p not in hosts or not 0<len(m)<=150 or m in ('auto','pool','coding') or not k.isascii() or not k.isprintable() or not k:
            raise HTTPException(400,'Periksa provider, model dan kunci')
        p,k=pk.classify(p,k)
        if p==adaption.NAME and not adaption.valid(m):
            raise HTTPException(400,'Gunakan ID stack Adaption dalam format stack/nama-stack.')
        if p==pk.CLOUD:
            async with httpx.AsyncClient(trust_env=False) as http:
                k=await pk.with_account(http,hosts[p],k)
        sql('INSERT INTO routes(provider,model,secret) VALUES(?,?,?)',(p,m,vault.encrypt(k.encode())))
    else:
        name,q = str(body.get('name','')).strip(),str(body.get('quota',''))
        if not 0<len(name)<=60 or not q.isdecimal() or len(q)>8 or int(q)<1:
            raise HTTPException(400,'Periksa nama dan kuota')
        key = 'sg_'+secrets.token_urlsafe(32)
        sql('INSERT INTO clients(name,digest,quota) VALUES(?,?,?)',(name,digest(key),int(q)))
        return {'key':key}
    return {'ok':True}

@app.get('/v1/models')
async def models(r:Request):
    client(r)
    cfg=policy()
    names=list(dict.fromkeys(['auto']+[x['model'] for x in routes_list() if allowed(x,'auto',cfg)]))
    names += [m for m in ('pool','coding') if any(allowed(x,m,policy()) for x in routes_list())]
    return dict(object='list',data=[dict(id=n,object='model',owned_by='supergate',created=0) for n in names])

# Some OpenAI clients discard Gemini tool metadata before the next request.
# Cache only the signature, scoped to the application and model, for one hour.
from collections import OrderedDict
import copy
signatures=OrderedDict()

def remember(scope,raw,indices):
    try:
        obj=json.loads(raw)
        for choice in obj.get('choices',[]):
            msg=choice.get('delta') or choice.get('message') or {}
            for i,call in enumerate(msg.get('tool_calls') or []):
                index=(choice.get('index',0),call.get('index',i))
                if call.get('id'):
                    indices[index]=call['id']
                cid=indices.get(index)
                sig=call.get('extra_content',{}).get('google',{}).get('thought_signature')
                if isinstance(cid,str) and isinstance(sig,str) and len(sig)<=65536:
                    signatures[scope,cid]=(time.monotonic(),sig)
                    if len(signatures)>512:
                        signatures.popitem(last=False)
    except (ValueError,TypeError,AttributeError):
        return

def gemini_body(scope,body):
    payload=copy.deepcopy(body)
    for msg in payload['messages']:
        if not isinstance(msg,dict) or msg.get('role')!='assistant' or not isinstance(msg.get('tool_calls'),list):
            continue
        for call in msg['tool_calls']:
            if not isinstance(call,dict) or not isinstance(call.get('id'),str) or 'extra_content' in call:
                continue
            saved=signatures.get((scope,call['id']))
            if saved and time.monotonic()-saved[0]<3600:
                call['extra_content']={'google':{'thought_signature':saved[1]}}
    return payload

def tokens(data):
    try:
        return max(0,min(int(json.loads(data)['usage']['total_tokens']),10**10))
    except (ValueError,TypeError,KeyError,OverflowError):
        return 0

class UpstreamPayloadError(Exception):
    """A rejected or broken upstream response, including an HTTP 200 error."""
    def __init__(self, status=502):
        self.status = status
        super().__init__('Invalid upstream response')


def completion_payload(raw):
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        raise UpstreamPayloadError() from None
    if not isinstance(obj, dict):
        raise UpstreamPayloadError()
    if obj.get('error'):
        error = obj['error']
        code = (error.get('code') or error.get('type') or error.get('status')) if isinstance(error, dict) else None
        if type(code) is int and 400 <= code <= 599:
            raise UpstreamPayloadError(code)
        if isinstance(code, str):
            if len(code)==3 and code.isascii() and code.isdecimal() and 400<=int(code)<=599:
                raise UpstreamPayloadError(int(code))
            status = {'invalid_api_key': 401, 'unauthorized': 401, 'api_key_revoked': 401,
                      'insufficient_scope': 403, 'model_api_terms_required': 403,
                      'rate_limit_exceeded': 429, 'rate_limit_error': 429, 'insufficient_quota': 429,
                      'resource_exhausted': 429, 'invalid_request_error': 400,
                      'content_policy_violation': 422}.get(code.lower(), 502)
            raise UpstreamPayloadError(status)
        raise UpstreamPayloadError()
    # Usage-only chunks are valid; malformed or unrelated JSON is not.
    if 'choices' in obj:
        if not isinstance(obj['choices'], list) or any(not isinstance(choice, dict) for choice in obj['choices']):
            raise UpstreamPayloadError()
    elif not isinstance(obj.get('usage'), dict):
        raise UpstreamPayloadError()
    return obj


async def sse_events(response):
    """Read complete SSE events without splitting multiline JSON data."""
    lines, size = [], 0
    async for line in response.aiter_lines():
        size += len(line) + 1
        if size > 1024 * 1024:
            raise UpstreamPayloadError()
        lines.append(line)
        if not line:
            yield lines
            lines, size = [], 0
    # SSE requires a blank line to finish dispatching an event. An unfinished
    # data event at EOF must not be reported as a successful completion.
    if any(line.startswith('data:') or line.startswith('event:') for line in lines):
        raise UpstreamPayloadError()


def inspect_sse(lines):
    data = '\n'.join(line[5:].removeprefix(' ') for line in lines if line.startswith('data:'))
    if not data:
        if any(line.startswith('event:') and line[6:].strip() == 'error' for line in lines):
            raise UpstreamPayloadError()
        return None, None, False
    if data.strip() == '[DONE]':
        return data, None, True
    obj = completion_payload(data)
    # Delay committing the client stream for role/usage-only metadata. A real
    # token, tool call, or finish reason is the safe boundary for failover.
    meaningful = False
    for choice in obj.get('choices', []):
        if not isinstance(choice, dict):
            raise UpstreamPayloadError()
        delta = choice.get('delta') or choice.get('message') or {}
        if not isinstance(delta, dict):
            raise UpstreamPayloadError()
        meaningful |= bool(choice.get('finish_reason') or choice.get('text') or
                           any(value for name, value in delta.items() if name != 'role'))
    return data, obj, meaningful


async def prepare_sse(response):
    events = sse_events(response)
    pending, size, ready = [], 0, False
    try:
        async with asyncio.timeout(90):
            async for lines in events:
                data, obj, meaningful = inspect_sse(lines)
                pending.append((lines, data, obj))
                size += sum(len(line) + 1 for line in lines)
                if size > 1024 * 1024:
                    raise UpstreamPayloadError()
                if meaningful:
                    ready = True
                    return events, pending
    except TimeoutError:
        raise UpstreamPayloadError() from None
    finally:
        if not ready:
            await events.aclose()
    raise UpstreamPayloadError()


@app.post('/v1/chat/completions')
async def chat(r:Request):
    c=client(r)
    raw=bytearray()
    async for chunk in r.stream():
        raw.extend(chunk)
        if len(raw)>4194304:
            raise HTTPException(413)
    try:
        body=json.loads(raw)
    except (ValueError,RecursionError):
        raise HTTPException(400)
    if not isinstance(body,dict) or not isinstance(body.get('messages'),list) or not body['messages']:
        raise HTTPException(400,'messages wajib diisi')
    model=body.get('model','auto')
    if any(k in body for k in ('models','route','provider','transforms','plugins')):
        raise HTTPException(400,'Pemilihan rute dan plugin provider dikelola oleh Supergate')
    sid=r.headers.get('x-supergate-session')
    routes=candidates(model,str(c['id'])+':'+sid if sid else '')
    if any(r['provider']==adaption.NAME for r in routes):
        try:
            adaption.request_data(adaption.DEFAULT,body)
        except HTTPException:
            routes=[r for r in routes if r['provider']!=adaption.NAME]
            if not routes:
                raise
    if not sql("""UPDATE clients SET used=CASE WHEN day=date('now') THEN used+1 ELSE 1 END,
               day=date('now') WHERE id=? AND active=1 AND (day IS NOT date('now') OR used<quota)""",(c['id'],)).rowcount:
        raise HTTPException(429,'Kuota harian habis atau kunci dinonaktifkan')
    sql("DELETE FROM events WHERE ts < datetime('now','-30 days')")
    rate_limited=False
    for route in routes:
        p=route['provider']
        attempt=reserve(route,model)
        if attempt is None:
            continue
        secret=sql('SELECT secret FROM routes WHERE id=?',(route['id'],)).fetchone()[0]
        start=time.monotonic()
        def log(status,n=0):
            sql('INSERT OR IGNORE INTO keyinfo(route) SELECT id FROM routes WHERE id=?',(route['id'],))
            sql('UPDATE keyinfo SET calls=calls+1,successes=successes+?,total_tokens=total_tokens+? WHERE route=?',
                (status==200,n,route['id']))
            sql('UPDATE traffic SET tokens=? WHERE rowid=? AND provider=? AND ts>unixepoch()-60',(n,attempt,p))
            sql('INSERT INTO events(name,provider,status,ms,tokens) VALUES(?,?,?,?,?)',
                (c['name'],p,status,int((time.monotonic()-start)*1000),n))
        http=httpx.AsyncClient(timeout=90,trust_env=False)
        streaming=False
        res=None
        try:
            scope=(c['id'],route['model'])
            payload=gemini_body(scope,body) if p=='Gemini' else body
            key=vault.decrypt(secret).decode()
            if p==adaption.NAME:
                base,auth_headers=pk.connection(p,hosts[p],key)
                res=await adaption.send(http,base,auth_headers,route['model'],payload)
            elif supports_native(p,route['model'],payload):
                res=await native_text(http,hosts[p],key,route['model'],payload['messages'])
            else:
                base,auth_headers=connection(p,key)
                req=http.build_request('POST',base+'/chat/completions',
                    headers=auth_headers,
                    json={**payload,'model':route['model']})
                res=await http.send(req,stream=True)
            status=res.status_code
            observe(route['id'],'Chat',status,res.headers)
            if p=='Groq':
                quotas.record(route,quota.groq(res.headers))
            elif p=='OpenRouter' and status in (200,429):
                schedule_sync(route,key)
            if status!=200:
                log(status)
                if status in (401,403):
                    sql('UPDATE keyinfo SET blocked=1 WHERE route=?',(route['id'],))
                    continue
                if status==404 and model in ('auto','pool','coding'):
                    continue
                if status in (402,408,429) or status>=500:
                    rate_limited |= status==429
                    cooldown(p,status,await quota.retry_hint(p,res),route['project'],route['id'])
                    continue
                raise HTTPException(status if status>=400 else 502,'Permintaan ditolak oleh '+p)
            headers={'X-Supergate-Provider':p}
            if body.get('stream') and 'text/event-stream' in res.headers.get('content-type','').lower():
                events, pending = await prepare_sse(res)
                async def stream():
                    indices={}
                    n,code,finished=0,499,False
                    async def emit_events():
                        for event in pending:
                            yield event
                        async for lines in events:
                            data,obj,_ = inspect_sse(lines)
                            yield lines,data,obj
                    try:
                        async for lines,data,obj in emit_events():
                            if data is not None:
                                if obj is not None:
                                    if p=='Gemini' and 'tool_calls' in data:
                                        remember(scope,data,indices)
                                    n=tokens(data) or n
                                    if any(isinstance(choice,dict) and choice.get('finish_reason')
                                           for choice in obj.get('choices',[])):
                                        finished=True
                                elif data.strip()=='[DONE]':
                                    finished=True
                            yield '\n'.join(lines)+'\n'
                            if data is not None and data.strip()=='[DONE]':
                                break
                        if not finished:
                            raise UpstreamPayloadError()
                        code=200
                        quotas.success(route)
                    except (httpx.HTTPError, UpstreamPayloadError) as exc:
                        code=exc.status if isinstance(exc,UpstreamPayloadError) else 502
                        if code in (401,403):
                            sql('UPDATE keyinfo SET blocked=1 WHERE route=?',(route['id'],))
                        elif code in (402,408,429) or code>=500:
                            cooldown(p,code,res.headers.get('retry-after'),route['project'],route['id'])
                        # Once any answer is sent, never replay the request.
                        # Report failure without exposing provider error text.
                        yield 'data: '+json.dumps({'error':{'message':'Aliran respons provider terputus.',
                                      'type':'upstream_stream_error','code':code}})+'\n\n'
                    finally:
                        if code!=200:
                            observe(route['id'],'Chat',code,res.headers)
                        log(code,n)
                        await events.aclose()
                        await res.aclose()
                        await http.aclose()
                streaming=True
                return StreamingResponse(stream(),media_type='text/event-stream',headers=headers)
            data=await res.aread()
            if p=='CoArena':
                try:
                    pk.check_coarena(res)
                except HTTPException as exc:
                    raise UpstreamPayloadError(exc.status_code) from None
            completion_payload(data)
            if body.get('stream'):
                # The client asked for SSE; a plain JSON completion cannot be
                # passed off as a successful stream. Try a compatible route.
                raise UpstreamPayloadError()
            if p=='Gemini':
                remember(scope,data,{})
            quotas.success(route)
            log(200,tokens(data))
            return Response(data,media_type='application/json',headers=headers)
        except UpstreamPayloadError as exc:
            status=exc.status
            observe(route['id'],'Chat',status,res.headers)
            log(status)
            if status in (401,403):
                sql('UPDATE keyinfo SET blocked=1 WHERE route=?',(route['id'],))
            elif status in (402,408,429) or status>=500:
                rate_limited |= status==429
                cooldown(p,status,res.headers.get('retry-after'),route['project'],route['id'])
            elif status==404 and model in ('auto','pool','coding'):
                pass
            else:
                raise HTTPException(status,'Permintaan ditolak oleh '+p) from None

        except httpx.HTTPError:
            observe(route['id'],'Chat',502)
            cooldown(p,502,None,route['project'],route['id'])
            log(502)
        finally:
            if not streaming:
                if res is not None:
                    await res.aclose()
                await http.aclose()
    if rate_limited:
        raise HTTPException(429,'Kuota provider tercapai dan tidak ada cadangan siap.')
    raise HTTPException(503,'Semua rute sedang tidak tersedia')
