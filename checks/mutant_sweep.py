#!/usr/bin/env python3
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stack as S

EVID = os.path.join(S.ROOT, "evidence", "ac3")
MUT_DIR = os.path.join(S.ROOT, "mutants")
os.makedirs(os.path.join(EVID, "logs"), exist_ok=True)
PER_MUTANT_LIMIT_SEC = 420


def main():
    names = sorted(f[:-6] for f in os.listdir(MUT_DIR) if f.endswith(".patch"))
    matrix = {}
    matrix_path = os.path.join(MUT_DIR, "matrix.json")
    if os.path.exists(matrix_path):
        with open(matrix_path, encoding="utf-8") as fh:
            for item in json.load(fh):
                matrix[item["id"]] = item
    print("MUTANTS discovered=%d" % len(names))
    ready, out = S.fresh_stack()
    if not ready:
        print("STACK_FAIL: %s" % out[-400:])
        return 2
    S.cp_to_main(os.path.join(S.ROOT, "tests"), "/tests")
    S.cp_to_main(os.path.join(S.ROOT, "solution", "reference.patch"), "/tmp/reference.patch")
    S.cp_to_main(MUT_DIR, "/tmp/mutants")
    proc = S.exec_main("cd /app/rakeloom && git apply --whitespace=nowarn /tmp/reference.patch", timeout=300)
    if proc.returncode != 0:
        print("REFERENCE_APPLY_FAIL: %s" % ((proc.stdout or "") + (proc.stderr or ""))[-500:])
        return 2
    results_path = os.path.join(EVID, "mutant-matrix.jsonl")
    open(results_path, "w", encoding="utf-8").close()
    valid = killed = survived = timed_out = 0
    for name in names:
        meta = matrix.get(name, {})
        rec = {"id": name, "group": meta.get("group", "?"), "description": meta.get("description", ""), "file": meta.get("file", "")}
        t0 = time.time()
        apply_proc = S.exec_main("cd /app/rakeloom && git apply --whitespace=nowarn /tmp/mutants/%s.patch" % name, timeout=120)
        if apply_proc.returncode != 0:
            rec.update({"valid": False, "build": "patch_apply_failed", "killed": False, "survived": False, "timeout": False})
            print("MUTANT %s INVALID patch_apply_failed" % name)
            with open(results_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            continue
        build_proc = S.exec_main("bash /app/bin/services.sh build", timeout=900)
        build_out = (build_proc.stdout or "") + (build_proc.stderr or "")
        build_ok = build_proc.returncode == 0 and "BUILD_FAILED" not in build_out
        start_out = ""
        started = False
        if build_ok:
            start_proc = S.exec_main("bash /app/bin/services.sh start", timeout=900)
            start_out = (start_proc.stdout or "") + (start_proc.stderr or "")
            started = "all healthy" in start_out
        log_path = os.path.join(EVID, "logs", name + ".log")
        log_parts = ["MUTANT %s group=%s" % (name, rec["group"]), "BUILD rc=%d ok=%s" % (build_proc.returncode, build_ok), build_out[-3000:], "START ok=%s" % started, start_out[-2000:]]
        if not build_ok or not started:
            rec.update({"valid": False, "build": "FAILED" if not build_ok else "ok", "started": started, "killed": False, "survived": False, "timeout": False, "duration_ms": int((time.time() - t0) * 1000)})
            S.write(log_path, "\n".join(log_parts) + "\n")
            S.exec_main("cd /app/rakeloom && git apply -R --whitespace=nowarn /tmp/mutants/%s.patch" % name, timeout=120)
            print("MUTANT %s INVALID build_ok=%s started=%s" % (name, build_ok, started))
            with open(results_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            continue
        grade_text = ""
        detail = None
        timed = False
        try:
            grade_proc = S.exec_main("cd /tests && python3 /tests/grade.py --json /tmp/mut.json --reward-dir /tmp/mutreward --no-start --fail-fast", timeout=PER_MUTANT_LIMIT_SEC)
            grade_text = (grade_proc.stdout or "") + (grade_proc.stderr or "") + "\nGRADE_RC=%d" % grade_proc.returncode
            detail_proc = S.exec_main("cat /tmp/mut.json", timeout=60)
            detail = S.load_detail(detail_proc.stdout or "")
        except Exception as exc:
            timed = True
            grade_text += "\nSWEEP_TIMEOUT %s" % exc
        failed_groups = []
        passed_groups = []
        stopped_early = False
        if detail:
            failed_groups = [g["id"] for g in detail.get("groups", []) if not g.get("passed") and not g.get("skipped")]
            passed_groups = [g["id"] for g in detail.get("groups", []) if g.get("passed")]
            stopped_early = bool(detail.get("stopped_early"))
        is_killed = (not timed) and len(failed_groups) > 0
        rec.update({"valid": True, "build": "ok", "started": True, "killed": is_killed, "survived": (not timed) and not is_killed, "timeout": timed,
                    "killed_by": failed_groups[:3], "passed_before_kill": passed_groups, "stopped_early": stopped_early,
                    "duration_ms": int((time.time() - t0) * 1000)})
        log_parts.append(grade_text[-4000:])
        S.write(log_path, "\n".join(log_parts) + "\n")
        revert = S.exec_main("cd /app/rakeloom && git apply -R --whitespace=nowarn /tmp/mutants/%s.patch" % name, timeout=120)
        rec["reverted"] = revert.returncode == 0
        if revert.returncode != 0:
            print("REVERT_FAIL %s: %s" % (name, ((revert.stdout or "") + (revert.stderr or ""))[-300:]))
        valid += 1
        if timed:
            timed_out += 1
        elif is_killed:
            killed += 1
        else:
            survived += 1
        print("MUTANT %s valid=1 killed=%s timeout=%s failed=%s duration_ms=%d" % (name, is_killed, timed, ",".join(failed_groups[:3]), rec["duration_ms"]))
        with open(results_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    line = "MUTANTS valid=%d killed=%d survived=%d timeout=%d" % (valid, killed, survived, timed_out)
    print(line)
    ok = valid == 32 and killed == 32 and survived == 0 and timed_out == 0 and len(names) == 32
    if not ok:
        print("MUTANTS_FAIL expected valid=32 killed=32 survived=0 timeout=0")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())