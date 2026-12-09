#!/usr/bin/env python3
import json
import sys
import urllib.request
import urllib.error

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8090").rstrip("/")

def get(path):
    with urllib.request.urlopen(BASE + path, timeout=3) as r:
        body = json.loads(r.read().decode())
        print(path, r.status, json.dumps(body)[:500])
        return body

get('/health')
get('/status')
get('/targets')
get('/audio/status')
get('/api/session/current')
get('/api/restrictions')
get('/api/privacy')
try:
    get('/api/reports?limit=1')
except urllib.error.HTTPError as exc:
    print('/api/reports', exc.code, 'expected when AI backend is not running')
print('API smoke test complete')
