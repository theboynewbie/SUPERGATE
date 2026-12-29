"""Provider request quotas. Never persist API keys, account responses or credit balances."""
import re
import time
import math
import json
import asyncio
import httpx


def number(v):
    return type(v) is int and 0 <= v <= 10**12


def openrouter(response):
    try:
        info=response.json()['data']['free_model_daily_requests']
        limit,used=info['limit'],info['used']
        if number(limit) and number(used) and limit:
            return limit,max(0,limit-used),86400-int(time.time())%86400
    except (TypeError,KeyError,ValueError,AttributeError):
        pass


def groq(headers):
    try:
        limit=int(headers['x-ratelimit-limit-requests'])
        left=int(headers['x-ratelimit-remaining-requests'])
        if not number(limit) or not 0<=left<=limit or not limit:
            return
        raw=headers.get('x-ratelimit-reset-requests','')[:64]
        matches=re.findall(r'(\d+(?:\.\d+)?)(ms|s|m|h|d)',raw)
        seconds=0
        if ''.join(n+u for n,u in matches)==raw:
            seconds=math.ceil(sum(float(n)*{'ms':.001,'s':1,'m':60,'h':3600,'d':86400}[u]
                                  for n,u in matches))
        return limit,left,min(seconds or 60,86400)
    except (KeyError,ValueError,TypeError,OverflowError):
        pass


async def retry_hint(provider,response):
    """Use Google RetryInfo when an HTTP Retry-After header is absent."""
    header=response.headers.get('retry-after')
    if header or provider!='Gemini' or response.status_code!=429:
        return header
    try:
        body=bytearray()
        async with asyncio.timeout(1):
            async for chunk in response.aiter_bytes():
                if len(body)+len(chunk)>65536:
                    return None
                body.extend(chunk)
        details=json.loads(body)['error']['details']
        for item in details:
            if item.get('@type')=='type.googleapis.com/google.rpc.RetryInfo':
                match=re.fullmatch(r'(\d{1,8}(?:\.\d{1,9})?)s',str(item.get('retryDelay')))
                if match:
                    return str(max(1,math.ceil(float(match[1]))))
    except (TimeoutError,httpx.HTTPError,ValueError,TypeError,AttributeError,KeyError,RecursionError):
        pass
    return None


class Quotas:
    def __init__(self,sql):
        self.sql=sql
        sql("""CREATE TABLE IF NOT EXISTS quota_mode(provider TEXT PRIMARY KEY, mode TEXT, legacy INTEGER)""")
        # Migrate once. Custom caps and any provider with paid routes stay manual.
        sql("""INSERT OR IGNORE INTO quota_mode
            SELECT provider, CASE WHEN rpm=0 AND (rpd=0 OR (rpd=100 AND EXISTS(
                SELECT 1 FROM routes r JOIN members m ON r.id=m.route
                WHERE r.provider=b.provider AND m.tier='free') AND NOT EXISTS(
                SELECT 1 FROM routes r JOIN members m ON r.id=m.route
                WHERE r.provider=b.provider AND m.tier!='free')))
                THEN 'auto' ELSE 'manual' END, rpd=100 AND rpm=0 FROM budgets b""")
        sql("""UPDATE budgets SET rpd=0 WHERE rpd=100 AND provider IN
            (SELECT provider FROM quota_mode WHERE mode='auto' AND legacy=1)""")
        sql("""CREATE TABLE IF NOT EXISTS quota_account(route INTEGER PRIMARY KEY, label TEXT)""")
        sql("""CREATE TABLE IF NOT EXISTS quota_reading(
            bucket TEXT PRIMARY KEY, capacity INTEGER, remaining INTEGER, stamp INTEGER, expires INTEGER)""")
        sql("""CREATE TABLE IF NOT EXISTS quota_history(
            bucket TEXT PRIMARY KEY, day TEXT, attempts INTEGER, failures INTEGER DEFAULT 0,
            resume INTEGER DEFAULT 0, last_limit INTEGER DEFAULT 0)""")

    def bucket(self,r):
        p=r['provider']
        if p=='Gemini':
            return p+':'+r['project']
        if p=='Groq':
            return p+':'+r['account']+':'+r['model']
        if p=='OpenRouter':
            return p+':'+r['account']+(':free' if free_model(r['model']) else ':paid')
        return p+':'+('account:'+r['account'] if r['account'] else 'route:'+str(r['id']))

    def record(self,r,reading):
        if not reading or (r['provider']=='OpenRouter' and not free_model(r['model'])):
            return
        capacity,left,ttl=reading
        self.sql("""INSERT OR REPLACE INTO quota_reading VALUES(?,?,?,unixepoch(),unixepoch()+?)""",
                 (self.bucket(r),capacity,left,ttl))

    def attempt(self,r):
        key=self.bucket(r)
        self.sql("""INSERT INTO quota_history(bucket,day,attempts) VALUES(?,date('now'),1)
             ON CONFLICT(bucket) DO UPDATE SET day=excluded.day,
             attempts=CASE WHEN day=excluded.day THEN attempts+1 ELSE 1 END""",(key,))
        # A locally estimated zero must not disable a route for the rest of
        # the day if the subsequent provider refresh fails.
        self.sql("""UPDATE quota_reading SET remaining=max(0,remaining-1),
            expires=CASE WHEN remaining=1 THEN min(expires,unixepoch()+60) ELSE expires END
            WHERE bucket=?""",(key,))

    def success(self,r):
        self.sql("UPDATE quota_history SET failures=0 WHERE bucket=?",(self.bucket(r),))

    def limited(self,r,retry):
        key=self.bucket(r)
        self.sql("""INSERT INTO quota_history(bucket,day,attempts,failures,last_limit)
            VALUES(?,date('now'),0,1,unixepoch()) ON CONFLICT(bucket) DO UPDATE SET
            failures=CASE WHEN last_limit>unixepoch()-3600 THEN min(failures+1,5) ELSE 1 END,
            last_limit=unixepoch()""",(key,))
        count=self.sql('SELECT failures FROM quota_history WHERE bucket=?',(key,)).fetchone()[0]
        delay=max(1,min(31536000,retry if retry is not None else 60*2**(count-1)))
        self.sql('UPDATE quota_history SET resume=max(resume,unixepoch()+?) WHERE bucket=?',(delay,key))
        return delay

    def decorate(self,routes):
        readings={r['bucket']:r for r in self.sql("SELECT * FROM quota_reading WHERE expires>unixepoch()")}
        history={r['bucket']:r for r in self.sql("""SELECT bucket, max(0,resume-unixepoch()) wait,
            CASE WHEN day=date('now') THEN attempts ELSE 0 END attempts FROM quota_history""")}
        for r in routes:
            key=self.bucket(r)
            h=history.get(key)
            r['attempts']=h['attempts'] if h else 0
            q=readings.get(key) if r['mode']=='auto' else None
            r['source']='manual' if r['mode']=='manual' else 'auto' if q else 'adaptive'
            r['quota_wait']=h['wait'] if h and r['provider']!='Gemini' else 0
            if q:
                r['quota']={'limit':q['capacity'],'left':q['remaining'],'stamp':q['stamp']}
                if not q['remaining']:
                    r['quota_wait']=max(1,r['quota_wait'],q['expires']-int(time.time()))


def free_model(model):
    return model.endswith(':free') or model=='openrouter/free'


def summary(routes):
    # Separate accounts must be confirmed by the admin. Different Groq models
    # can share account limits, so count at most one reading per account.
    groups={}
    for r in routes:
        account=r['account']
        if not account and r['provider'] not in ('Gemini','Groq','OpenRouter'):
            account=r['id']
        key=(r['provider'],account,r['project'])
        groups.setdefault(key,[]).append(r)
    total=left=ready=unknown=0
    for group in groups.values():
        measured=[r for r in group if 'quota' in r]
        if len(measured)!=len(group):
            unknown+=1
        if measured:
            best=max(measured,key=lambda r:r['quota']['left'])
            total+=best['quota']['limit']
            left+=best['quota']['left']
            ready+=max((r['quota']['left'] for r in measured
                        if not r['quota_wait'] and not r['project_wait']),default=0)
    return dict(rpd=total,used=total-left,ready=ready,unknown=unknown)
