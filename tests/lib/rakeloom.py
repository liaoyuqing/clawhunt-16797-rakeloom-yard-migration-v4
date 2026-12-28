import glob
import hashlib
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid

ARRIVALD = os.environ.get("RAKELOOM_ARRIVALD_URL", "http://main:8081")
YARDD = os.environ.get("RAKELOOM_YARDD_URL", "http://main:8082")
CUTOVERD = os.environ.get("RAKELOOM_CUTOVERD_URL", "http://main:8083")
LEGACY = os.environ.get("RAKELOOM_LEGACY_URL", "http://main:8080")

PG = {
    "host": os.environ.get("PGHOST", "postgres"),
    "port": os.environ.get("PGPORT", "5432"),
    "user": os.environ.get("PGUSER", "rakeloom"),
    "db": os.environ.get("PGDATABASE", "rakeloom"),
    "password": os.environ.get("PGPASSWORD", ""),
}
MYSQL = {
    "host": os.environ.get("MYSQL_HOST", "mysql"),
    "port": os.environ.get("MYSQL_PORT", "3306"),
    "user": os.environ.get("MYSQL_USER", "legacy_ro"),
    "db": os.environ.get("MYSQL_DATABASE", "legacy_yard"),
    "password": os.environ.get("MYSQL_PASSWORD", ""),
}
MYSQL_ROOT_PASSWORD = os.environ.get("RAKELOOM_TEST_MYSQL_ROOT", "")
APP_SRC = os.environ.get("RAKELOOM_SRC", "/app/rakeloom")
FIXTURES = os.environ.get("RAKELOOM_FIXTURES", "/app/fixtures")
BIN = os.environ.get("RAKELOOM_BIN", "/app/bin")


def key():
    return "k-" + uuid.uuid4().hex


def request(method, base, path, body=None, idem=None, extra_headers=None, timeout=20):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if idem:
        headers["Idempotency-Key"] = idem
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw}
        return exc.code, parsed


def post(base, path, body=None, idem=None, extra_headers=None, timeout=20):
    return request("POST", base, path, body if body is not None else {}, idem or key(), extra_headers, timeout)


def get(base, path, timeout=20):
    return request("GET", base, path, None, None, None, timeout)


def put(base, path, body=None, idem=None, timeout=20):
    return request("PUT", base, path, body if body is not None else {}, idem or key(), None, timeout)


def _run(cmd, env=None, stdin_text=None, timeout=60):
    return subprocess.run(cmd, capture_output=True, text=True, env=env, input=stdin_text, timeout=timeout)


def psql(sql, check=True):
    env = os.environ.copy()
    env["PGPASSWORD"] = PG["password"]
    proc = _run(
        [
            "psql", "-h", PG["host"], "-p", PG["port"], "-U", PG["user"], "-d", PG["db"],
            "-v", "ON_ERROR_STOP=1", "-tAc", sql,
        ],
        env=env,
    )
    if check and proc.returncode != 0:
        raise RuntimeError("psql failed: " + proc.stderr.strip())
    return proc.stdout.strip()


def psql_file(path):
    env = os.environ.copy()
    env["PGPASSWORD"] = PG["password"]
    proc = _run(
        ["psql", "-h", PG["host"], "-p", PG["port"], "-U", PG["user"], "-d", PG["db"], "-v", "ON_ERROR_STOP=1", "-q", "-f", path],
        env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError("psql file failed (%s): %s" % (path, proc.stderr.strip()))


def mysql_ro(sql):
    env = os.environ.copy()
    env["MYSQL_PWD"] = MYSQL["password"]
    return _run(
        ["mysql", "-h", MYSQL["host"], "-P", MYSQL["port"], "-u", MYSQL["user"], "-D", MYSQL["db"], "-N", "-B", "-e", sql],
        env=env,
    )


def mysql_root(sql, stdin_text=None):
    env = os.environ.copy()
    env["MYSQL_PWD"] = MYSQL_ROOT_PASSWORD
    return _run(
        ["mysql", "-h", MYSQL["host"], "-P", MYSQL["port"], "-u", "root", "-D", MYSQL["db"], "-N", "-B"],
        env=env,
        stdin_text=stdin_text if stdin_text is not None else sql,
    )


def reset_pg():
    psql("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;")
    for path in sorted(glob.glob(os.path.join(APP_SRC, "migrations", "*.sql"))):
        psql_file(path)
    psql_file(os.path.join(FIXTURES, "seed_pg.sql"))


def reset_legacy():
    with open(os.path.join(FIXTURES, "legacy_ledger.sql"), encoding="utf-8") as fh:
        sql = fh.read()
    proc = mysql_root(None, stdin_text=sql)
    if proc.returncode != 0:
        raise RuntimeError("legacy reset failed: " + proc.stderr.strip())


def reset_all():
    reset_pg()
    reset_legacy()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_legacy_posted():
    proc = mysql_root("SELECT entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg FROM legacy_ledger WHERE status = 'posted' ORDER BY entry_key")
    if proc.returncode != 0:
        raise RuntimeError("legacy read failed: " + proc.stderr.strip())
    rows = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        cols = line.split("\t")
        rows.append(cols[:6])
    return rows


def expected_legacy_hash():
    rows = read_legacy_posted()
    lines = ["|".join(r[:6]) for r in rows]
    return sha256_text("\n".join(lines)), len(rows)


def wait_healthy(url, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, body = get(url, "/healthz", timeout=2)
            if status == 200:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def restart_services(timeout=300):
    proc = _run(["bash", os.path.join(BIN, "services.sh"), "restart"], timeout=timeout)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def start_services(timeout=900):
    proc = _run(["bash", os.path.join(BIN, "services.sh"), "start"], timeout=timeout)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def wagon(wid, seq, no_hump=False, length_mm=10000, weight_kg=5000, dest="east"):
    return {"id": wid, "seq": seq, "no_hump": no_hump, "length_mm": length_mm, "weight_kg": weight_kg, "dest": dest}


def arrival_body(aid, seq, wagons, arrived_at="2026-12-28T01:00:00Z"):
    return {"id": aid, "train_no": "K" + aid, "arrive_seq": seq, "arrived_at": arrived_at, "wagons": wagons}


def create_arrival(aid, seq, n_wagons=1, no_hump_idx=(), **kw):
    wagons = [wagon("%s-W%d" % (aid, i + 1), i + 1, no_hump=(i in no_hump_idx), **kw) for i in range(n_wagons)]
    return post(ARRIVALD, "/arrivals", arrival_body(aid, seq, wagons))


def create_plan(aid, hump_id, plan_second, assignments=None):
    body = {"hump_id": hump_id, "plan_second": plan_second}
    if assignments is not None:
        body["assignments"] = assignments
    return post(ARRIVALD, "/arrivals/%s/plans" % aid, body)


def issue_plan(plan_id, extra_headers=None):
    return post(ARRIVALD, "/plans/%s/issue" % plan_id, {}, extra_headers=extra_headers)


def create_shift(sid, loco_id, start, end):
    return post(YARDD, "/shifts", {"id": sid, "loco_id": loco_id, "starts_at": start, "ends_at": end})


def create_task(tid, loco_id, shift_id, kind, track_id, start, end, depends_on=None):
    body = {"id": tid, "loco_id": loco_id, "shift_id": shift_id, "kind": kind, "track_id": track_id, "starts_at": start, "ends_at": end}
    if depends_on:
        body["depends_on"] = depends_on
    return post(YARDD, "/tasks", body)


def place_wagon(track_id, wid, length_mm, weight_kg, extra_headers=None):
    return post(YARDD, "/tracks/%s/place" % track_id, {"wagon_id": wid, "length_mm": length_mm, "weight_kg": weight_kg}, extra_headers=extra_headers)


def release_wagon(track_id, wid):
    return post(YARDD, "/tracks/%s/release" % track_id, {"wagon_id": wid})


def err_code(body):
    return body.get("error") if isinstance(body, dict) else None
