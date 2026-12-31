"""Verify key handoff offline without real environment secrets or Docker."""
import json
import os
import stat
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
import runpy
import sys
import web_bootstrap as boot


def rejected(path):
    try:
        boot.credentials(path, True)
    except RuntimeError:
        return
    raise AssertionError("Invalid keys accepted")


with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
    path = Path(tmp) / 'credentials.json'
    with ThreadPoolExecutor(4) as pool:
        reader = pool.submit(boot.credentials, path, False)
        writers = [pool.submit(boot.credentials, path, True) for _ in range(3)]
        pair = reader.result(timeout=5)
        assert all(w.result() == pair for w in writers)
    assert len(set(pair)) == 2 and all(len(k)==64 for k in pair)
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert boot.credentials(path, True) == pair
    os.environ['SG_WEB_KEY'] = 'a'*64
    rejected(path)
    os.environ['SG_WEB_ADMIN'] = 'a'*64
    rejected(path)
    os.environ['SG_WEB_ADMIN'] = 'b'*64
    for writer in (True, False):
        assert boot.credentials(path, writer) == ['a'*64, 'b'*64]
    assert json.loads(path.read_text()) == pair
    for role in ('supergate', 'gateway'):
        with patch.object(sys, 'argv', ['web_bootstrap.py', role, 'run', '--test']), \
                patch.object(os, 'execvp') as exe, patch.dict(os.environ):
            runpy.run_path('web_bootstrap.py', run_name='__main__')
            exe.assert_called_once_with('run', ['run', '--test'])
            names = ('API_KEY', 'ADMIN_TOKEN') if role=='gateway' else ('SG_WEB_KEY', 'SG_WEB_ADMIN')
            assert [os.environ[k] for k in names] == ['a'*64, 'b'*64]
    os.environ.clear()
    path.write_text('bad')
    rejected(path)
    assert path.read_text() == 'bad'
print('PASS concurrent creation, persistence, explicit overrides, exec and invalid configuration')
