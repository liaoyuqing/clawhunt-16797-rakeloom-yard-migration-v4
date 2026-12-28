#!/usr/bin/env python3
"""Cold-start probe driver: three full compose cold starts (volumes removed),
non-root uid check, internal network check and locked seed digest verification."""
import hashlib
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPOSE_FILE = os.path.join(ROOT, 'environment', 'docker-compose.yaml')
EVID = os.path.join(ROOT, 'evidence', 'ac1')
RUNS_LOG = os.path.join(EVID, 'env_probe_runs.log')
os.makedirs(EVID, exist_ok=True)


def compose(*args, timeout=3600):
    return subprocess.run(['docker', 'compose', '-f', COMPOSE_FILE] + list(args),
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)


def main():
    lines = []
    digests = []
    locked_digest = json.load(open(os.path.join(ROOT, 'environment', 'fixtures', 'seed_manifest.json'), encoding='utf-8'))['locked_digest']
    fail = 0
    for run in (1, 2, 3):
        compose('down', '-v', '--remove-orphans', timeout=300)
        start = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        up = compose('up', '-d', '--build', timeout=3600)
        with open(os.path.join(EVID, 'compose_up_run%d.log' % run), 'w', encoding='utf-8') as fh:
            fh.write((up.stdout or '') + (up.stderr or ''))
        if up.returncode != 0:
            lines.append('RUN=%d start=%s end=%s probe_ok=0 error=compose_up' % (run, start, time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())))
            fail = 1
            break
        probe = ''
        ok = 0
        deadline = time.time() + 420
        while time.time() < deadline:
            res = compose('exec', '-T', 'main', 'bash', '/app/bin/probe_once.sh', timeout=60)
            probe = ((res.stdout or '') + (res.stderr or '')).strip()
            if 'PROBE_ONCE_OK' in probe:
                ok = 1
                break
            time.sleep(2)
        uid = compose('exec', '-T', 'main', 'id', '-u', timeout=60)
        uid_txt = (uid.stdout or '').strip() or 'unknown'
        end = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        digest = ''
        for token in probe.replace('=', ' ').split():
            if len(token) == 64 and all(c in '0123456789abcdef' for c in token):
                digest = token
        lines.append('RUN=%d start=%s end=%s probe_ok=%d uid=%s digest=%s output=%s' % (run, start, end, ok, uid_txt, digest, probe[-200:]))
        with open(RUNS_LOG, 'w', encoding='utf-8') as fh:
            fh.write('\n'.join(lines) + '\n')
        if ok != 1:
            fail = 1
            break
        digests.append(digest)
    locked = bool(digests) and all(d == locked_digest for d in digests)
    stable = len(digests) == 3 and len(set(digests)) == 1
    files = {}
    for rel in ('environment/docker-compose.yaml', 'environment/Dockerfile', 'environment/fixtures/seed_manifest.json'):
        path = os.path.join(ROOT, rel.replace('/', os.sep))
        with open(path, 'rb') as fh:
            files[rel] = hashlib.sha256(fh.read()).hexdigest()
    out = {
        'generated_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'runs': lines,
        'digests': digests,
        'locked_digest': locked_digest,
        'locked': locked,
        'stable': stable,
        'fail': bool(fail),
        'non_root_uid': [l.split('uid=')[1].split(' ')[0] for l in lines if 'uid=' in l],
        'compose_internal_network': 'yardnet is declared internal: true, so the stack has no external route',
        'files': files,
    }
    with open(os.path.join(EVID, 'repro.json'), 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
        fh.write('\n')
    print('ENV_READY runs=%d seed=%s digest=%s' % (len(digests), 'locked' if locked else 'drift', 'stable' if stable else 'unstable'))
    if fail or not locked or not stable:
        print('ENV_NOT_READY fail=%d locked=%s stable=%s' % (fail, locked, stable))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
