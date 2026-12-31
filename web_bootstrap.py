"""Internal credentials for the two containers, independent of MASTER_KEY."""
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time

KEYS = Path('/run/sg-web/credentials.json')


def validate(pair):
    if (not isinstance(pair, list) or len(pair) != 2 or pair[0] == pair[1] or
            not all(isinstance(k, str) and len(k) >= 32 and k.isascii() and k.isalnum()
                    for k in pair)):
        raise RuntimeError('Isi kedua kunci Gemini Web dengan nilai berbeda (minimal 32 karakter '
                           'alfanumerik), atau kosongkan keduanya untuk mode otomatis.')
    return pair


def credentials(path, writer):
    explicit = [os.getenv('SG_WEB_KEY', ''), os.getenv('SG_WEB_ADMIN', '')]
    if any(explicit):
        return validate(explicit)
    if writer and not path.exists():
        # Only Supergate can write here. Publish both keys together, once.
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as tmp:
            json.dump([secrets.token_hex(32), secrets.token_hex(32)], tmp)
            tmp.flush()
            os.fchmod(tmp.fileno(), 0o640)
            os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            pass
        finally:
            os.unlink(tmp.name)
    if not writer:
        for _ in range(60):
            if path.exists():
                break
            time.sleep(0.5)
    if not path.is_file():
        raise RuntimeError('Volume kunci Gemini Web belum siap.')
    try:
        return validate(json.loads(path.read_text()))
    except (ValueError, UnicodeError):
        raise RuntimeError('Berkas kunci internal tidak valid. Periksa volume sg_web_keys.') from None


if __name__ == '__main__':
    role, *command = sys.argv[1:]
    if role not in ('supergate', 'gateway') or not command:
        raise SystemExit('Peran atau perintah container tidak valid.')
    key, admin = credentials(KEYS, role == 'supergate')
    if role == 'gateway':
        os.environ.pop('SG_WEB_KEY', None)
        os.environ.pop('SG_WEB_ADMIN', None)
        os.environ.update(API_KEY=key, ADMIN_TOKEN=admin)
    else:
        os.environ.update(SG_WEB_KEY=key, SG_WEB_ADMIN=admin)
    os.execvp(command[0], command)
