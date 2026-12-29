import asyncio
import os
from datetime import datetime,timezone
from unittest.mock import patch
import httpx
import gemini_monitor as g

now=datetime(2026,1,4,14,0,tzinfo=timezone.utc)
def series(name,value,method=None):
    labels={'quota_metric':g.SERVICE+'/generate_content_free_tier_requests','limit_name':name}
    if method:
        labels['method']=method
    return dict(metric=dict(labels=labels),resource=dict(labels=dict(location='global')),
                points=[dict(interval=dict(startTime='2026-01-04T13:58:00Z',endTime='2026-01-04T13:59:00Z'),
                             value=dict(int64Value=str(value)))])

async def test():
    name='GenerateRequestsPerDayPerProjectPerModel-FreeTier'
    mode='ok'
    def mock(req):
        assert req.url.host=='monitoring.googleapis.com'
        assert 'demo-google' in req.url.params['filter']
        kind=req.url.params['filter']
        if mode=='empty' or (mode=='legacy' and 'ratev2' in kind):
            return httpx.Response(200,json={})
        if 'net_usage' in kind:
            if mode=='missing':
                return httpx.Response(200,json={})
            rows=[series(name,30,'generateContent')]
            if mode=='multi':
                rows.append(series(name,7,'streamGenerateContent'))
        elif 'pageToken' not in req.url.params:
            return httpx.Response(200,json={'timeSeries':[series('RequestsPerMinute',50)],'nextPageToken':'token'})
        else:
            rows=[series(name,100)]
        return httpx.Response(200,json={'timeSeries':rows})
    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
        for mode in ['ok','empty','missing','legacy','multi']:
            result=await g.collect(client,'demo-google',now)
            if mode=='empty':
                assert result=={'state':'empty'}
            else:
                assert len(result['rows'])==(2 if mode=='legacy' else 1)
                if mode=='legacy':
                    assert result['rows'][1]['limit'] is None and result['rows'][1]['used']==30
                assert result['rows'][0]['limit']==100
                assert result['rows'][0]['used']==(30 if mode=='ok' else None)
    with patch.dict(os.environ,{'GEMINI_MONITORING_PROJECTS':'123456789=demo-google'}),patch.object(g,'auth_headers',side_effect=RuntimeError('private')):
        routes=[dict(provider='Gemini',active=True,project='123456789')]*2
        assert g.dashboard(routes)['123456789']['state']=='loading'
        assert len(g.TASKS)==1
        await asyncio.gather(*g.TASKS.values())
        assert g.dashboard(routes)=={'123456789':{'state':'error'}}
        assert not g.TASKS
    print('Cloud Monitoring pagination, usage, missing data, shared projects and credential errors OK')

asyncio.run(test())
