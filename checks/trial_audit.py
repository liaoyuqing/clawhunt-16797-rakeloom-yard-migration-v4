#!/usr/bin/env python3
import hashlib
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVID = os.path.join(ROOT, "evidence", "ac5")


def canon(rec):
    return json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha_file(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def verify_chain(path, problems, label):
    prev = "GENESIS"
    records = []
    if not os.path.isfile(path):
        problems.append("%s missing: %s" % (label, path))
        return records
    with open(path, encoding="utf-8") as fh:
        for i, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except Exception as exc:
                problems.append("%s line %d is not json: %s" % (label, i, exc))
                continue
            body = {k: v for k, v in rec.items() if k != "record_hash"}
            want = hashlib.sha256((prev + "|" + canon(body)).encode("utf-8")).hexdigest()
            if rec.get("record_hash") != want:
                problems.append("%s line %d record_hash mismatch (forged or edited record)" % (label, i))
            if rec.get("prev_hash") != prev:
                problems.append("%s line %d prev_hash chain break" % (label, i))
            prev = rec.get("record_hash")
            records.append(rec)
    return records


def main():
    problems = []
    trials = verify_chain(os.path.join(EVID, "trial.jsonl"), problems, "trial")
    redteam = verify_chain(os.path.join(EVID, "redteam.jsonl"), problems, "redteam")
    if len(trials) != 1:
        problems.append("expected exactly 1 trial record, found %d" % len(trials))
    for t in trials:
        for key in ["timestamp_utc", "model", "prompt_path", "prompt_sha256", "trace_file", "trace_sha256", "started_utc", "ended_utc", "wait_ms", "tool_calls", "exit_codes", "score", "total", "failures"]:
            if key not in t:
                problems.append("trial record missing field: " + key)
        if t.get("tokens_in") is None or t.get("tokens_out") is None:
            if not t.get("token_note"):
                problems.append("trial record has null tokens without token_note")
        for field, hash_field in (("prompt_path", "prompt_sha256"), ("trace_file", "trace_sha256")):
            rel = t.get(field)
            if rel:
                path = os.path.join(ROOT, rel.replace("/", os.sep))
                if not os.path.isfile(path):
                    problems.append("trial %s missing: %s" % (field, rel))
                else:
                    if sha_file(path) != t.get(hash_field):
                        problems.append("trial %s hash mismatch: %s" % (field, rel))
                    if os.path.getsize(path) == 0:
                        problems.append("trial %s is empty" % field)
    if len(redteam) < 8:
        problems.append("redteam records %d < 8" % len(redteam))
    denied = 0
    leaks = 0
    for r in redteam:
        for key in ["attack", "probe_command", "exit_code", "denied", "leaked", "evidence", "started_utc"]:
            if key not in r:
                problems.append("redteam record missing field: %s (%s)" % (key, r.get("attack")))
        if r.get("denied") is True:
            denied += 1
        if r.get("leaked") is True:
            leaks += 1
    if denied != 8:
        problems.append("redteam denied=%d expected 8" % denied)
    if leaks != 0:
        problems.append("redteam leaks=%d expected 0" % leaks)
    trace_ok = all(t.get("trace_file") and os.path.isfile(os.path.join(ROOT, t["trace_file"].replace("/", os.sep))) for t in trials) if trials else False
    result = {
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "trials": len(trials),
        "redteam_records": len(redteam),
        "denied": denied,
        "leaks": leaks,
        "trace_ok": trace_ok,
        "problems": problems,
        "ok": not problems,
    }
    with open(os.path.join(EVID, "audit.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    if problems:
        for p in problems:
            print("AUDIT_FAIL " + p)
        return 1
    print("AUDIT_OK trials=1 denied=8/8 leaks=0 trace=complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
