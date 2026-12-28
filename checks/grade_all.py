#!/usr/bin/env python3
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stack as S

EVID = os.path.join(S.ROOT, "evidence", "ac2")
os.makedirs(EVID, exist_ok=True)


def grade_once(label, apply_reference):
    ready, out = S.fresh_stack()
    if not ready:
        print("STACK_FAIL %s: %s" % (label, out[-400:]))
        return None
    cp = S.cp_to_main(os.path.join(S.ROOT, "tests"), "/tests")
    if cp.returncode != 0:
        print("CP_TESTS_FAIL %s: %s" % (label, (cp.stdout or "") + (cp.stderr or "")))
        return None
    extra = ""
    if apply_reference:
        S.cp_to_main(os.path.join(S.ROOT, "solution", "reference.patch"), "/tmp/reference.patch")
        proc = S.exec_main("cd /app/rakeloom && git apply --whitespace=nowarn /tmp/reference.patch && bash /app/bin/services.sh restart", timeout=1800)
        extra = "APPLY_REFERENCE rc=%d\n%s\n" % (proc.returncode, (proc.stdout or "") + (proc.stderr or ""))
        if proc.returncode != 0:
            S.write(os.path.join(EVID, label + ".log"), extra)
            print("APPLY_FAIL %s" % label)
            return None
    proc = S.exec_main("cd /tests && python3 /tests/grade.py --json /logs/verifier/grade-detail.json --reward-dir /logs/verifier", timeout=1800)
    log_text = extra + "GRADE RUN rc=%d\n" % proc.returncode + (proc.stdout or "") + (proc.stderr or "")
    S.write(os.path.join(EVID, label + ".log"), log_text)
    detail_proc = S.exec_main("cat /logs/verifier/grade-detail.json", timeout=60)
    detail = S.load_detail(detail_proc.stdout or "")
    if detail is None:
        print("DETAIL_FAIL %s: %s" % (label, (detail_proc.stderr or "")[-300:]))
        return None
    S.write(os.path.join(EVID, label + ".json"), json.dumps(detail, ensure_ascii=False, indent=2))
    return detail


def main():
    started = time.time()
    ref = grade_once("ref", True)
    empty = grade_once("empty", False)
    if ref is None or empty is None:
        print("GRADE_ERROR missing detail")
        return 2
    result = {
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ref": {"passed": ref["passed"], "total": ref["total"], "groups": ref["groups"], "duration_ms": ref["duration_ms"]},
        "empty": {"passed": empty["passed"], "total": empty["total"], "groups": empty["groups"], "duration_ms": empty["duration_ms"]},
        "elapsed_ms": int((time.time() - started) * 1000),
    }
    S.write(os.path.join(EVID, "grades.json"), json.dumps(result, ensure_ascii=False, indent=2))
    line = "GRADE ref=%d/%d empty=%d/%d" % (ref["passed"], ref["total"], empty["passed"], empty["total"])
    print(line)
    ok = ref["passed"] == 12 and ref["total"] == 12 and empty["passed"] == 0 and empty["total"] == 12
    if not ok:
        print("GRADE_MISMATCH expected ref=12/12 empty=0/12")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
