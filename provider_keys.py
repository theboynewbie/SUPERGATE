"""Fixed upstream origins and local-only API key classification."""
import re
import httpx
from fastapi import HTTPException

CLOUD = 'Cloudflare AI'
EXTRA = {
    'Adaption Labs': 'https://api.prod.adaptionlabs.ai/api/v1',
    'AI Horde': 'https://oai.aihorde.net/v1',
    'BazaarLink': 'https://api.bazaarlink.ai/v1',
    CLOUD: 'https://api.cloudflare.com/client/v4/accounts',
    'CoArena': 'https://coarena.ai/api/v1',
    'Kado': 'https://api.kado.so/v1',
    'Kilo': 'https://ai-gateway.kilo.ai/api/v1',
    'TokenRouter': 'https://api.tokenrouter.com/v1',
}
QUICK = ['Gemini', 'Groq', 'OpenRouter', *EXTRA]
PREFIX = {
    'pt_live_':'Adaption Labs',
    'AIza':'Gemini', 'AQ.':'Gemini', 'gsk_':'Groq', 'sk-or-':'OpenRouter',
    'coa_':'CoArena', 'sk-bl-':'BazaarLink', 'kado_live_':'Kado', 'kado_eu_':'Kado',
    'kilo_pat_':'Kilo', 'kilo_bot_':'Kilo', 'cfut_':CLOUD, 'cfat_':CLOUD,
}
LABEL = {name.upper().replace(' ', '_') + '_API_KEY': name for name in QUICK}
LABEL.update(ADAPTION_API_KEY='Adaption Labs',GOOGLE_API_KEY='Gemini', GOOGLE_AI_API_KEY='Gemini', AIHORDE_API_KEY='AI Horde',
             CLOUDFLARE_API_TOKEN=CLOUD, KILO_API_TOKEN='Kilo', KILOCODE_API_KEY='Kilo')
CF_ID = r'[a-fA-F0-9]{32}'

def detect(key):
    if key == '0000000000':
        return 'AI Horde'
    if re.fullmatch(CF_ID + r':[a-zA-Z0-9_-]+', key):
        return CLOUD
    return next((p for prefix,p in PREFIX.items() if key.startswith(prefix)), None)

def classify(provider, raw):
    key = raw.strip()
    label, sep, rest = key.partition('=')
    named = LABEL.get(label.strip().upper()) if sep else None
    if named:
        key = rest.strip()
        if len(key)>1 and key[0] in ("'", '"') and key[-1]==key[0]:
            key = key[1:-1]
    elif sep and re.fullmatch(r'[A-Z_]+_(KEY|TOKEN)',label.strip()):
        raise HTTPException(400,'Label kunci belum didukung.')
    if provider=='Adaption Labs' or named=='Adaption Labs':
        key=re.sub(r'(?i)^(?:authorization:\s*)?bearer\s+','',key)
    # Accept a copied header or quoted CoArena key without sending duplicate Bearer prefixes.
    match = re.fullmatch(r"""(?i)(?:(?:authorization:\s*)?bearer\s+)?(["']?)(coa_[^\s"']+)\1""",key)
    if match:
        key=match[2]
    matches = [p for p in (provider, named, detect(key)) if p]
    if not matches:
        raise HTTPException(400,'Format tidak unik. Pilih provider atau gunakan label API key.')
    if any(p!=matches[0] for p in matches):
        raise HTTPException(400,'Provider, label atau awalan kunci tidak cocok.')
    if not key or not key.isascii() or not key.isprintable() or ' ' in key:
        raise HTTPException(400,'Periksa format API key.')
    if matches[0]==CLOUD and ':' in key and detect(key)!=CLOUD:
        raise HTTPException(400,'Gunakan Account ID 32 digit heksadesimal diikuti titik dua dan token.')
    return matches[0],key

async def with_account(http, base, key):
    if ':' in key:
        return key
    hint = 'Pilih Cloudflare AI dan masukkan AccountID:token dari akun yang sesuai.'
    try:
        r = await http.get(base,headers={'Authorization':'Bearer '+key},timeout=12,params={'per_page':2})
        if r.status_code==200:
            obj = r.json()
            accounts = obj['result']
            if len(accounts)==1 and obj.get('result_info',{}).get('total_count',1)==1:
                account = accounts[0]['id']
                if re.fullmatch(CF_ID,account):
                    return account+':'+key
    except (httpx.HTTPError,KeyError,ValueError,IndexError,TypeError,AttributeError):
        pass
    raise HTTPException(400, hint)

def connection(p,base,key):
    headers = {}
    if p==CLOUD:
        account,key = key.split(':',1)
        base += '/'+account+'/ai/v1'
    if p=='AI Horde':
        headers['Client-Agent']='Supergate:3.4.1:https://github.com/theboynewbie/SUPERGATE'
    if p=='Kado':
        headers['x-kado-web-search']='off'
    headers['Authorization']='Bearer '+key
    return base,headers

def eligible(p,item):
    if p not in EXTRA:
        return True
    price=item.get('pricing')
    if not price:
        return p not in ('BazaarLink','Kilo','TokenRouter')
    if not isinstance(price,dict):
        return False
    try:
        return all(float(price.get(k,0 if k=='request' else None))==0 for k in ('prompt','completion','request'))
    except (TypeError,ValueError,OverflowError):
        return False

# Only expose known codes, never upstream messages which can contain credentials.
COARENA_ERRORS = {
    'invalid_api_key': 'Kunci tidak valid. Salin ulang kunci pribadi CoArena lengkap (coa_…).',
    'api_key_expired': 'Kunci kedaluwarsa. Buat kunci baru dengan izin inference:write.',
    'api_key_revoked': 'Kunci sudah dicabut. Buat kunci baru dengan izin inference:write.',
    'api_keys_disabled': 'Akses API key sedang dinonaktifkan oleh CoArena.',
    'conflicting_credentials': 'Gunakan satu kunci CoArena per baris.',
    'insufficient_scope': 'Kunci memerlukan izin inference:write untuk chat. Periksa izin atau buat kunci baru.',
    'model_api_terms_required': 'Baca syarat Model API di halaman API CoArena. Lanjutkan hanya jika kamu menyetujuinya.',
    'account_blocked': 'Akun diblokir. Hubungi dukungan CoArena.',
    'account_withdrawn': 'Akun tidak aktif. Periksa status akun CoArena.',
    'billing_suspended': 'Akses ditangguhkan. Periksa status penagihan CoArena.',
    'region_not_supported': 'Wilayah server tidak didukung oleh CoArena.',
}

def check_coarena(response):
    status=response.status_code
    try:
        error=response.json().get('error')
        code=error.get('code') if isinstance(error,dict) else None
    except (ValueError,AttributeError):
        error=code=None
    if isinstance(code,str) and code in COARENA_ERRORS:
        detail=f'{code} · {COARENA_ERRORS[code]}'
    elif status==401:
        detail='Periksa apakah kunci pribadi CoArena lengkap, aktif dan belum kedaluwarsa.'
    elif status==403:
        detail='Akses ditolak. Periksa izin inference:write dan persetujuan syarat Model API di akun CoArena.'
    elif status==200 and error:
        raise HTTPException(502,'CoArena mengirim error saat menyelesaikan respons. Periksa riwayat permintaan di CoArena.')
    else:
        return
    raise HTTPException(403,f'CoArena · HTTP {status} · {detail}')
