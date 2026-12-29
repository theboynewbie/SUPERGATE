"""Read-only Gemini quota observations for the admin dashboard."""
import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import os
import re
import time
import httpx

SERVICE='generativelanguage.googleapis.com'
BASE='https://monitoring.googleapis.com/v3/projects/'
PREFIX='serviceruntime.googleapis.com/quota/'
CACHE={}
TASKS={}
LOCK=asyncio.Lock()
credentials=None


def projects():
    entries={}
    for entry in os.getenv('GEMINI_MONITORING_PROJECTS','').split(','):
        pair=entry.strip().split('=')
        if (len(pair)==2 and re.fullmatch('[1-9][0-9]{0,19}',pair[0])
                and re.fullmatch('[a-z][a-z0-9-]{4,28}[a-z0-9]',pair[1])):
            entries[pair[0]]=pair[1]
    return entries


def auth_headers():
    import google.auth
    from google.auth.transport.requests import Request
    global credentials
    if credentials is None:
        credentials,_=google.auth.default(scopes=['https://www.googleapis.com/auth/monitoring.read'])
    headers={}
    credentials.before_request(Request(),'GET',BASE,headers)
    return headers


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace('+00:00','Z')


async def read(client,project,kind,start,end):
    params={'filter':(f'metric.type = "{PREFIX}{kind}" AND resource.type = "consumer_quota" '
                      f'AND resource.labels.service = "{SERVICE}" AND resource.labels.project_id = "{project}"'),
            'interval.startTime':iso(start),'interval.endTime':iso(end),'pageSize':10000}
    series=[]
    for _ in range(10):
        response=await client.get(BASE+project+'/timeSeries',params=params)
        response.raise_for_status()
        page=response.json()
        if page.get('executionErrors') or page.get('unreachable'):
            raise ValueError('partial result')
        series.extend(page.get('timeSeries',[]))
        if not page.get('nextPageToken'):
            return series
        params['pageToken']=page['nextPageToken']
    raise ValueError('partial result')


def instant(value):
    return datetime.fromisoformat(value.replace('Z','+00:00'))


def observations(limits,usage,day,windowed):
    # Never attribute a project-wide series to a particular API key or model.
    caps={}
    counts={}
    for is_limit,series in ((True,limits),(False,usage)):
        for row in series:
            labels=row['metric']['labels']
            metric=labels.get('quota_metric','')
            name=labels.get('limit_name','')
            location=row['resource']['labels'].get('location','global')
            if not metric.startswith(SERVICE+'/') or 'request' not in metric.lower():
                continue
            if windowed or is_limit:
                if not re.search(r'per[ _-]?day|daily',name,re.I) and labels.get('window_size') not in ('86400','86400s','1d'):
                    continue
            key=(metric,location,name if windowed else '')
            for point in row.get('points',[]):
                stamp=instant(point['interval']['endTime'])
                value=int(point['value']['int64Value'])
                if value<0:
                    continue
                if is_limit:
                    k=(key,name)
                    if k not in caps or stamp>caps[k][0]:
                        caps[k]=(stamp,value)
                elif stamp>day:
                    if windowed:
                        # GAUGE values from multiple methods cannot be safely added.
                        series_key=tuple(sorted(labels.items()))
                        group=counts.setdefault(key,{})
                        if series_key not in group or stamp>group[series_key][0]:
                            group[series_key]=(stamp,value)
                    elif instant(point['interval']['startTime'])>=day:
                        previous=counts.get(key,(day,0))
                        counts[key]=(max(previous[0],stamp),previous[1]+value)
    result=[]
    matched=set()
    for (key,name),(when,cap) in caps.items():
        sample=counts.get(key)
        if windowed and sample:
            sample=next(iter(sample.values())) if len(sample)==1 else None
        # Legacy DELTA series lack a model dimension and cannot establish
        # remaining quota for a per-model limit.
        if not windowed and ('model' in name.lower() or sum(k==key for k,n in caps)>1):
            sample=None
        if sample:
            matched.add(key)
        result.append(dict(metric=key[0].split('/',1)[1],location=key[1],name=name,
                           limit=cap,used=sample[1] if sample else None,
                           stamp=int((sample[0] if sample else when).timestamp())))
    if not windowed:
        for key,(stamp,used) in counts.items():
            if key not in matched:
                result.append(dict(metric=key[0].split('/',1)[1],location=key[1],
                                   name='Pemakaian gabungan sejak 00.00 Pasifik',limit=None,
                                   used=used,stamp=int(stamp.timestamp())))
    return result


async def collect(client,project,now):
    day=now.astimezone(ZoneInfo('America/Los_Angeles')).replace(hour=0,minute=0,second=0,microsecond=0)
    for windowed in (True,False):
        prefix='ratev2/' if windowed else ''
        try:
            limits=await read(client,project,prefix+'limit',now-timedelta(hours=36),now)
            if windowed and not limits:
                continue
            usage=await read(client,project,'ratev2/net_usage' if windowed else 'rate/net_usage',
                             max(day,now-timedelta(minutes=15)) if windowed else day,now)
        except httpx.HTTPStatusError as exc:
            if windowed and exc.response.status_code in (400,404):
                continue
            raise
        result=observations(limits,usage,day,windowed)
        if result:
            return dict(state='ok',rows=result)
    return dict(state='empty')


async def refresh(project):
    try:
        async with LOCK:
            headers=await asyncio.to_thread(auth_headers)
        async with httpx.AsyncClient(headers=headers,timeout=10,trust_env=False) as client:
            result=await asyncio.wait_for(collect(client,project,datetime.now(timezone.utc)),35)
    except httpx.HTTPStatusError as exc:
        result=dict(state='denied' if exc.response.status_code in (401,403) else 'error')
    except Exception:
        # Authentication failures may contain credential details.
        result=dict(state='error')
    CACHE[project]=(time.monotonic(),result)
    TASKS.pop(project,None)


def dashboard(routes):
    config=projects()
    output={}
    for number in {r['project'] for r in routes if r['provider']=='Gemini' and r['active']}:
        project=config.get(number)
        if not project:
            continue
        stamp,result=CACHE.get(project,(0,None))
        if result is None or time.monotonic()-stamp>=300:
            if project not in TASKS:
                TASKS[project]=asyncio.create_task(refresh(project))
            result=dict(state='loading')
        output[number]=result
    return output
