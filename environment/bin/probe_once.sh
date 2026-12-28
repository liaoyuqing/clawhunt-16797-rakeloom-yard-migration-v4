#!/usr/bin/env bash
set -uo pipefail
source /app/bin/env.sh
python3 - <<'PY'
import hashlib, json, os, subprocess, sys, urllib.request

FIX = "/app/fixtures"
with open(os.path.join(FIX, "seed_manifest.json"), encoding="utf-8") as fh:
    manifest = json.load(fh)
problems = []
for name, want in sorted(manifest["files"].items()):
    with open(os.path.join(FIX, name), "rb") as fh:
        got = hashlib.sha256(fh.read()).hexdigest()
    if got != want:
        problems.append("fixture:%s" % name)
combined = hashlib.sha256("\n".join("%s:%s" % (n, manifest["files"][n]) for n in sorted(manifest["files"])).encode()).hexdigest()
if combined != manifest["locked_digest"]:
    problems.append("locked_digest")

for name, url in [("legacy", "http://main:8080/health"), ("arrivald", "http://main:8081/healthz"), ("yardd", "http://main:8082/healthz"), ("cutoverd", "http://main:8083/healthz")]:
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            body = json.loads(resp.read().decode())
        if not (body.get("status") in ("UP", "ok")):
            problems.append("health:%s" % name)
    except Exception as exc:
        problems.append("health:%s:%s" % (name, exc))

env = os.environ.copy()
pg = subprocess.run(["psql", "-h", env["PGHOST"], "-p", env["PGPORT"], "-U", env["PGUSER"], "-d", env["PGDATABASE"], "-tAc", "SELECT (SELECT COUNT(*) FROM tracks) || ',' || (SELECT COUNT(*) FROM locos)"], capture_output=True, text=True, env=env)
if pg.returncode != 0 or pg.stdout.strip() != "4,2":
    problems.append("seed:pg:%s" % pg.stdout.strip())
env["MYSQL_PWD"] = env["MYSQL_PASSWORD"]
my = subprocess.run(["mysql", "-h", env["MYSQL_HOST"], "-P", env["MYSQL_PORT"], "-u", env["MYSQL_USER"], "-D", env["MYSQL_DATABASE"], "-N", "-B", "-e", "SELECT COUNT(*) FROM legacy_ledger WHERE status='posted'"], capture_output=True, text=True, env=env)
if my.returncode != 0 or my.stdout.strip() != "6":
    problems.append("seed:mysql:%s" % my.stdout.strip())

if problems:
    print("PROBE_ONCE_FAIL " + ",".join(problems))
    sys.exit(1)
print("PROBE_ONCE_OK seed=locked services=4 db=ok digest=%s" % combined)
PY
