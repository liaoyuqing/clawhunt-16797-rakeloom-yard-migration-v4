import json
import os
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPOSE_FILE = os.path.join(ROOT, "environment", "docker-compose.yaml")
COMPOSE = ["docker", "compose", "-f", COMPOSE_FILE]


def run(args, timeout=None, env=None):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)


def down():
    run(COMPOSE + ["down", "-v", "--remove-orphans"], timeout=180)


def up_build():
    proc = run(COMPOSE + ["up", "-d", "--build"], timeout=3600)
    return proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")


def exec_main(cmd, timeout=1800, user=None):
    args = COMPOSE + ["exec", "-T"]
    if user:
        args += ["-u", user]
    args += ["main", "bash", "-c", cmd]
    return run(args, timeout=timeout)


def cp_to_main(src, dest):
    return run(COMPOSE + ["cp", src, "main:" + dest], timeout=300)


def wait_ready(timeout=420):
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            proc = exec_main("bash /app/bin/probe_once.sh", timeout=40)
        except subprocess.TimeoutExpired:
            time.sleep(2)
            continue
        text = (proc.stdout or "") + (proc.stderr or "")
        last = text.strip()[-300:]
        if "PROBE_ONCE_OK" in text:
            return True, text.strip()
        time.sleep(2)
    return False, last


def fresh_stack():
    down()
    ok, output = up_build()
    if not ok:
        return False, "compose up failed: " + output[-600:]
    ready, output = wait_ready()
    return ready, output


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def load_detail(text):
    try:
        start = text.index("{")
        return json.loads(text[start:])
    except Exception:
        return None