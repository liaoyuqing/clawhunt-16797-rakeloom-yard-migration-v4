#!/usr/bin/env python3
import argparse
import concurrent.futures
import json
import os
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "lib"))
import rakeloom as R
from rakeloom import (ARRIVALD, YARDD, CUTOVERD, LEGACY, err_code, get, post, put, psql)


def expect_status(c, resp, status, what, code=None):
    st, body = resp
    if st != status or (code is not None and err_code(body) != code):
        c.append("%s: expected HTTP %s%s, got HTTP %s %s" % (
            what, status, (" code=" + code) if code else "", st,
            json.dumps(body, ensure_ascii=False)[:260]))
        return False
    return True


def check(c, cond, msg):
    if not cond:
        c.append(msg)
    return cond


def group1(c):
    """Arrival order and same-second hump exclusion."""
    R.reset_all()
    for i in range(1, 4):
        expect_status(c, R.create_arrival("GA%d" % i, i, 1), 201, "create arrival GA%d" % i)
    expect_status(c, R.create_arrival("GA4", 0, 1), 201, "create arrival GA4 with the earliest arrive_seq")
    expect_status(c, R.create_arrival("GA5", 5, 1), 201, "create arrival GA5")
    st, p1 = R.create_plan("GA1", "H1", "2026-12-28T02:00:10Z")
    expect_status(c, (st, p1), 201, "plan GA1 v1")
    expect_status(c, R.issue_plan(p1["plan_id"]), 200, "issue GA1 v1")
    st, p2_same = R.create_plan("GA2", "H1", "2026-12-28T02:00:10.900Z")
    expect_status(c, (st, p2_same), 409, "same-second hump slot must be rejected", "hump_slot_conflict")
    st, p2 = R.create_plan("GA2", "H1", "2026-12-28T02:00:11Z")
    expect_status(c, (st, p2), 201, "plan GA2 v1")
    expect_status(c, R.issue_plan(p2["plan_id"]), 200, "issue GA2 v1")
    st, p3 = R.create_plan("GA3", "H1", "2026-12-28T02:00:12Z")
    expect_status(c, (st, p3), 201, "plan GA3 v1")
    expect_status(c, R.issue_plan(p3["plan_id"]), 200, "issue GA3 v1")
    check(c, R.psql("SELECT COUNT(*) FROM hump_runs WHERE hump_id='H1'") == "3", "hump_runs for H1 should be 3 after the rejected same-second plan")
    st, p4 = R.create_plan("GA4", "H1", "2026-12-28T02:00:20Z")
    expect_status(c, (st, p4), 201, "plan GA4 v1 draft")
    expect_status(c, R.issue_plan(p4["plan_id"]), 409, "earliest arrival issued with a slot later than already-issued later arrivals", "arrival_order_violation")
    st, p5a = R.create_plan("GA5", "H1", "2026-12-28T02:00:09Z")
    expect_status(c, (st, p5a), 201, "plan GA5 v1 draft")
    expect_status(c, R.issue_plan(p5a["plan_id"]), 409, "later arrival issued with a slot earlier than an earlier issued arrival", "arrival_order_violation")
    st, p5b = R.create_plan("GA5", "H1", "2026-12-28T02:00:15Z")
    expect_status(c, (st, p5b), 201, "plan GA5 v2 draft later than its own v1")
    expect_status(c, R.issue_plan(p5b["plan_id"]), 200, "issue GA5 v2")
    st, arr4 = get(ARRIVALD, "/arrivals/GA4")
    check(c, st == 200 and len(arr4.get("plans", [])) == 1 and arr4["plans"][0].get("status") == "draft", "GA4 must keep exactly one draft plan")
    st, arr5 = get(ARRIVALD, "/arrivals/GA5")
    check(c, st == 200 and len(arr5.get("plans", [])) == 2 and arr5["plans"][1].get("status") == "issued", "GA5 should have a draft and an issued version")
    check(c, R.psql("SELECT COUNT(*) FROM hump_runs WHERE hump_id='H1'") == "6", "hump_runs for H1 should be 6 after five plans")


def group2(c):
    """Issued plan isolates late wagons; new version required."""
    R.reset_all()
    expect_status(c, R.create_arrival("GB1", 10, 2), 201, "create arrival GB1")
    st, p1 = R.create_plan("GB1", "H1", "2026-12-28T03:00:00Z")
    expect_status(c, (st, p1), 201, "plan GB1 v1")
    expect_status(c, R.issue_plan(p1["plan_id"]), 200, "issue GB1 v1")
    st, v1_before = get(ARRIVALD, "/plans/%s" % p1["plan_id"])
    check(c, st == 200 and len(v1_before.get("items", [])) == 2, "v1 should contain 2 items")
    for wid in ("GB1-W3", "GB1-W4"):
        expect_status(c, post(ARRIVALD, "/arrivals/GB1/wagons", R.wagon(wid, int(wid[-1]))), 201, "add late wagon %s" % wid)
    st, p2_early = R.create_plan("GB1", "H1", "2026-12-28T03:00:00Z")
    expect_status(c, (st, p2_early), 409, "new version at earlier/equal slot must fail", "plan_slot_not_after_previous")
    st, p2 = R.create_plan("GB1", "H1", "2026-12-28T03:00:02Z")
    expect_status(c, (st, p2), 201, "plan GB1 v2")
    check(c, p2.get("version") == 2 and len(p2.get("items", [])) == 4, "v2 must be version 2 with 4 items: %s" % json.dumps(p2)[:200])
    expect_status(c, R.issue_plan(p2["plan_id"]), 200, "issue GB1 v2")
    st, v1_after = get(ARRIVALD, "/plans/%s" % p1["plan_id"])
    check(c, st == 200 and len(v1_after.get("items", [])) == 2, "issued v1 must keep its 2 items after late wagons")
    check(c, v1_after.get("plan_hash") == v1_before.get("plan_hash"), "issued v1 plan_hash must not change")
    st, v2_after = get(ARRIVALD, "/plans/%s" % p2["plan_id"])
    check(c, st == 200 and len(v2_after.get("items", [])) == 4 and v2_after.get("status") == "issued", "v2 should be issued with 4 items")
    # a draft that misses a late wagon must not be issued
    expect_status(c, R.create_arrival("GB2", 11, 1), 201, "create arrival GB2")
    st, q1 = R.create_plan("GB2", "H1", "2026-12-28T03:00:10Z")
    expect_status(c, (st, q1), 201, "plan GB2 v1 draft")
    expect_status(c, post(ARRIVALD, "/arrivals/GB2/wagons", R.wagon("GB2-W2", 2)), 201, "add late wagon to GB2")
    expect_status(c, R.issue_plan(q1["plan_id"]), 409, "stale draft must not issue", "plan_stale")
    st, q2 = R.create_plan("GB2", "H1", "2026-12-28T03:00:12Z")
    expect_status(c, (st, q2), 201, "plan GB2 v2 draft")
    expect_status(c, R.issue_plan(q2["plan_id"]), 200, "issue GB2 v2")


def group3(c):
    """No-hump wagons are routed by push and cannot be forced onto the hump."""
    R.reset_all()
    wagons = [R.wagon("GC1-W1", 1), R.wagon("GC1-W2", 2, no_hump=True), R.wagon("GC1-W3", 3, no_hump=True), R.wagon("GC2-W1", 4)]
    st, body = post(ARRIVALD, "/arrivals", R.arrival_body("GC1", 20, wagons))
    expect_status(c, (st, body), 201, "create arrival GC1")
    st, p1 = R.create_plan("GC1", "H1", "2026-12-28T04:00:00Z")
    expect_status(c, (st, p1), 201, "plan GC1 v1")
    modes = {it["wagon_id"]: it["mode"] for it in p1.get("items", [])}
    check(c, modes.get("GC1-W1") == "hump" and modes.get("GC1-W2") == "push" and modes.get("GC1-W3") == "push" and modes.get("GC2-W1") == "hump",
          "plan modes wrong: %s" % json.dumps(modes))
    st, bad = R.create_plan("GC1", "H1", "2026-12-28T04:00:02Z", [{"wagon_id": "GC1-W2", "mode": "hump", "track_id": "T1"}])
    expect_status(c, (st, bad), 422, "forcing a no_hump wagon to hump must fail", "no_hump_push_required")
    st, p2 = R.create_plan("GC1", "H1", "2026-12-28T04:00:03Z", [{"wagon_id": "GC1-W2", "mode": "push", "track_id": "T2"}, {"wagon_id": "GC1-W1", "mode": "hump", "track_id": "T4"}])
    expect_status(c, (st, p2), 201, "plan GC1 v2 with assignments")
    check(c, p2.get("version") == 2, "failed forced-hump plan must not consume a version")
    items = {it["wagon_id"]: it for it in p2.get("items", [])}
    check(c, items.get("GC1-W2", {}).get("track_id") == "T2" and items.get("GC1-W1", {}).get("track_id") == "T4", "explicit tracks must be honoured")
    expect_status(c, post(ARRIVALD, "/arrivals/GC1/wagons", R.wagon("GC1-W5", 5, no_hump=True)), 201, "add no_hump wagon")
    st, p3 = R.create_plan("GC1", "H1", "2026-12-28T04:00:05Z")
    expect_status(c, (st, p3), 201, "plan GC1 v3")
    modes3 = {it["wagon_id"]: it["mode"] for it in p3.get("items", [])}
    check(c, modes3.get("GC1-W5") == "push", "late no_hump wagon must be push, got %s" % modes3.get("GC1-W5"))


def group4(c):
    """Dual capacity with exact boundaries and release semantics."""
    R.reset_all()
    expect_status(c, R.place_wagon("T2", "G4-W1", 15000, 90000), 201, "exact length+weight boundary on T2")
    expect_status(c, R.place_wagon("T2", "G4-W2", 1, 1), 422, "T2 at capacity must reject", "capacity_exceeded")
    expect_status(c, R.release_wagon("T2", "G4-W1"), 200, "release G4-W1")
    expect_status(c, R.place_wagon("T2", "G4-W3", 15000, 90000), 201, "capacity is reusable after release")
    expect_status(c, R.place_wagon("T3", "G4-W4", 100000, 1000), 201, "exact length boundary on T3")
    expect_status(c, R.place_wagon("T3", "G4-W5", 1, 1000), 422, "length overflow on T3", "capacity_exceeded")
    expect_status(c, R.release_wagon("T3", "G4-W4"), 200, "release G4-W4")
    expect_status(c, R.place_wagon("T3", "G4-W6", 1000, 100000), 201, "exact weight boundary on T3")
    expect_status(c, R.place_wagon("T3", "G4-W7", 1000, 1), 422, "weight overflow on T3", "capacity_exceeded")
    expect_status(c, R.release_wagon("T3", "G4-W6"), 200, "release G4-W6")
    expect_status(c, R.place_wagon("T1", "G4-W8", 60000, 300001), 422, "weight overflow on T1", "capacity_exceeded")
    expect_status(c, R.place_wagon("T1", "G4-W9", 60000, 300000), 201, "exact boundary on T1")
    expect_status(c, R.place_wagon("T1", "G4-W10", 1, 1), 422, "T1 full", "capacity_exceeded")
    st, tr = get(YARDD, "/tracks/T1")
    check(c, st == 200 and tr.get("used_length_mm") == 60000 and tr.get("used_weight_kg") == 300000, "T1 usage mismatch: %s" % json.dumps(tr)[:200])


def group5(c):
    """Concurrent placements on one track never exceed capacity."""
    R.reset_all()
    n = 8
    barrier = threading.Barrier(n)
    results = []
    lock = threading.Lock()

    def worker(i):
        barrier.wait()
        resp = R.place_wagon("T3", "G5-W%02d" % i, 30000, 30000)
        with lock:
            results.append(resp)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ok = [r for r in results if r[0] == 201]
    rejected = [r for r in results if r[0] == 422 and err_code(r[1]) == "capacity_exceeded"]
    check(c, len(results) == n and len(ok) == 3 and len(rejected) == 5,
          "expected 3 accepted + 5 capacity rejections, got statuses %s" % [r[0] for r in results])
    st, tr = get(YARDD, "/tracks/T3")
    check(c, st == 200 and tr.get("used_length_mm") == 90000 and tr.get("used_weight_kg") == 90000 and len(tr.get("items", [])) == 3,
          "T3 usage after concurrency wrong: %s" % json.dumps(tr)[:240])


def group6(c):
    """Shifts and shunting tasks never overlap; half-open boundaries hold."""
    R.reset_all()
    expect_status(c, R.create_shift("S1", "L1", "2026-12-29T00:00:00Z", "2026-12-29T08:00:00Z"), 201, "shift S1")
    expect_status(c, R.create_shift("S2", "L1", "2026-12-29T07:00:00Z", "2026-12-29T09:00:00Z"), 409, "overlapping shift S2", "shift_overlap")
    expect_status(c, R.create_shift("S3", "L1", "2026-12-29T08:00:00Z", "2026-12-29T12:00:00Z"), 201, "adjacent shift S3 is allowed")
    expect_status(c, R.create_shift("S4", "L2", "2026-12-29T00:00:00Z", "2026-12-29T08:00:00Z"), 201, "shift S4 on L2")
    expect_status(c, R.create_task("T1", "L1", "S1", "hump", "T1", "2026-12-29T00:00:00Z", "2026-12-29T01:00:00Z"), 201, "task T1")
    expect_status(c, R.create_task("T2", "L1", "S1", "hump", "T1", "2026-12-29T00:30:00Z", "2026-12-29T01:30:00Z"), 409, "overlapping task T2", "task_overlap")
    expect_status(c, R.create_task("T3", "L1", "S3", "transfer", "T1", "2026-12-29T08:00:00Z", "2026-12-29T09:00:00Z"), 201, "task T3 adjacent in next shift")
    expect_status(c, R.create_task("T4", "L2", "S4", "push", "T4", "2026-12-28T23:30:00Z", "2026-12-29T00:30:00Z"), 422, "task starting before shift", "task_outside_shift")
    expect_status(c, R.create_task("T5", "L2", "S4", "push", "T4", "2026-12-29T07:30:00Z", "2026-12-29T08:30:00Z"), 422, "task ending after shift", "task_outside_shift")
    expect_status(c, R.create_task("T6", "L2", "S4", "push", "T4", "2026-12-29T00:00:00Z", "2026-12-29T01:00:00Z"), 201, "task T6")
    expect_status(c, post(YARDD, "/tasks/T6/cancel", {}), 200, "cancel T6")
    expect_status(c, R.create_task("T7", "L2", "S4", "push", "T4", "2026-12-29T00:00:00Z", "2026-12-29T01:00:00Z"), 201, "cancelled task must not block the slot")
    expect_status(c, R.create_task("T8", "L2", "S4", "push", "T4", "2026-12-29T01:00:00Z", "2026-12-29T02:00:00Z"), 201, "back-to-back task T8 is allowed")
    expect_status(c, R.create_task("T9", "L1", "S1", "hump", "T1", "2026-12-28T23:00:00Z", "2026-12-29T00:30:00Z"), 422, "early-start task on L1", "task_outside_shift")


def group7(c):
    """Dependencies gate starts and cancellations run in reverse order."""
    R.reset_all()
    expect_status(c, R.create_shift("S1", "L1", "2026-12-29T00:00:00Z", "2026-12-29T08:00:00Z"), 201, "shift S1")
    expect_status(c, R.create_shift("S3", "L2", "2026-12-29T00:00:00Z", "2026-12-29T08:00:00Z"), 201, "shift S3")
    expect_status(c, R.create_task("PA", "L1", "S1", "hump", "T1", "2026-12-29T00:00:00Z", "2026-12-29T01:00:00Z"), 201, "task PA")
    expect_status(c, R.create_task("CH", "L1", "S1", "push", "T1", "2026-12-29T01:00:00Z", "2026-12-29T02:00:00Z", depends_on="PA"), 201, "task CH")
    expect_status(c, R.create_task("CH2", "L2", "S3", "transfer", "T4", "2026-12-29T00:30:00Z", "2026-12-29T01:30:00Z", depends_on="PA"), 422, "child starting before dependency ends", "dependency_time_violation")
    expect_status(c, R.create_task("X1", "L2", "S3", "transfer", "T4", "2026-12-29T02:00:00Z", "2026-12-29T03:00:00Z", depends_on="NOPE"), 422, "missing dependency", "dependency_missing")
    expect_status(c, post(YARDD, "/tasks/PA/start", {}), 200, "start PA")
    expect_status(c, post(YARDD, "/tasks/CH/start", {}), 409, "child cannot start before parent done", "dependency_not_done")
    expect_status(c, post(YARDD, "/tasks/PA/complete", {}), 200, "complete PA")
    expect_status(c, post(YARDD, "/tasks/CH/start", {}), 200, "start CH after PA done")
    expect_status(c, post(YARDD, "/tasks/CH/complete", {}), 200, "complete CH")
    expect_status(c, post(YARDD, "/tasks/CH/cancel", {}), 409, "done task cannot be cancelled", "invalid_state")
    expect_status(c, R.create_task("P2", "L2", "S3", "transfer", "T4", "2026-12-29T02:00:00Z", "2026-12-29T03:00:00Z"), 201, "task P2")
    expect_status(c, R.create_task("C2", "L2", "S3", "push", "T4", "2026-12-29T03:00:00Z", "2026-12-29T04:00:00Z", depends_on="P2"), 201, "task C2")
    expect_status(c, R.create_task("G2", "L2", "S3", "transfer", "T4", "2026-12-29T04:00:00Z", "2026-12-29T05:00:00Z", depends_on="C2"), 201, "task G2")
    expect_status(c, post(YARDD, "/tasks/P2/cancel", {}), 409, "cancel parent with pending dependent", "dependents_active")
    expect_status(c, post(YARDD, "/tasks/G2/cancel", {}), 200, "cancel leaf G2")
    expect_status(c, post(YARDD, "/tasks/C2/cancel", {}), 200, "cancel C2")
    expect_status(c, post(YARDD, "/tasks/P2/cancel", {}), 200, "cancel P2 after dependents")
    expect_status(c, post(YARDD, "/tasks/G2/start", {}), 409, "cancelled task cannot start", "invalid_state")


def group8(c):
    """Idempotency and duplicate handling on writes."""
    R.reset_all()
    body = R.arrival_body("GD1", 30, [R.wagon("GD1-W1", 1)])
    k1 = R.key()
    st1, b1 = post(ARRIVALD, "/arrivals", body, k1)
    expect_status(c, (st1, b1), 201, "first arrival GD1")
    st2, b2 = post(ARRIVALD, "/arrivals", body, k1)
    expect_status(c, (st2, b2), 201, "replay same key and body")
    check(c, b1 == b2, "replay must return the stored response")
    check(c, psql("SELECT COUNT(*) FROM arrivals WHERE id='GD1'") == "1", "arrival GD1 must exist once")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='arrival.registered' AND aggregate_id='GD1'") == "1", "arrival GD1 must emit one outbox event")
    changed = json.loads(json.dumps(body))
    changed["train_no"] = "KOTHER"
    st3, b3 = post(ARRIVALD, "/arrivals", changed, k1)
    expect_status(c, (st3, b3), 409, "same key with different body", "idempotency_key_conflict")
    st4, b4 = post(ARRIVALD, "/arrivals", body, R.key())
    expect_status(c, (st4, b4), 409, "new key with duplicate arrival", "duplicate_arrival")
    body2 = R.arrival_body("GD2", 31, [R.wagon("GD2-W1", 1)])
    k2 = R.key()
    results = []
    barrier = threading.Barrier(5)
    lock = threading.Lock()

    def worker():
        barrier.wait()
        resp = post(ARRIVALD, "/arrivals", body2, k2)
        with lock:
            results.append(resp)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(c, len(results) == 5 and all(r[0] == 201 for r in results), "concurrent same-key replay statuses: %s" % [r[0] for r in results])
    check(c, psql("SELECT COUNT(*) FROM arrivals WHERE id='GD2'") == "1", "arrival GD2 must exist once under concurrency")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='arrival.registered' AND aggregate_id='GD2'") == "1", "arrival GD2 outbox must be single")
    expect_status(c, R.request("POST", ARRIVALD, "/arrivals", body2), 400, "missing Idempotency-Key", "idempotency_key_required")
    sh = {"id": "GS1", "loco_id": "L1", "starts_at": "2026-12-29T00:00:00Z", "ends_at": "2026-12-29T08:00:00Z"}
    ks = R.key()
    st5, b5 = post(YARDD, "/shifts", sh, ks)
    expect_status(c, (st5, b5), 201, "create shift GS1")
    st6, b6 = post(YARDD, "/shifts", sh, ks)
    expect_status(c, (st6, b6), 201, "replay shift GS1")
    check(c, b5 == b6 and psql("SELECT COUNT(*) FROM shifts WHERE id='GS1'") == "1", "shift replay must not duplicate")
    sh2 = dict(sh)
    sh2["ends_at"] = "2026-12-29T09:00:00Z"
    expect_status(c, post(YARDD, "/shifts", sh2, ks), 409, "same shift key different body", "idempotency_key_conflict")
    # place replay
    kp = R.key()
    pb = {"wagon_id": "GD-WP", "length_mm": 1000, "weight_kg": 1000}
    st7, b7 = post(YARDD, "/tracks/T1/place", pb, kp)
    expect_status(c, (st7, b7), 201, "place GD-WP")
    st8, b8 = post(YARDD, "/tracks/T1/place", pb, kp)
    expect_status(c, (st8, b8), 201, "replay place GD-WP")
    check(c, b7 == b8, "place replay must return stored response")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='track.placed' AND aggregate_id='GD-WP'") == "1", "place replay must emit one outbox event")


def group9(c):
    """Issued plans are immutable; corrections are compensating records."""
    R.reset_all()
    expect_status(c, R.create_arrival("GE1", 40, 2), 201, "create arrival GE1")
    st, p1 = R.create_plan("GE1", "H1", "2026-12-28T05:00:00Z")
    expect_status(c, (st, p1), 201, "plan GE1 v1")
    pid = p1["plan_id"]
    st, m1 = put(ARRIVALD, "/plans/%s/items/GE1-W1" % pid, {"track_id": "T2"})
    expect_status(c, (st, m1), 200, "draft item edit allowed")
    check(c, m1.get("plan_hash") != p1.get("plan_hash"), "draft edit must change plan_hash")
    expect_status(c, put(ARRIVALD, "/plans/%s/items/GE1-W1" % pid, {"track_id": "T1"}), 200, "draft item edit back")
    expect_status(c, R.issue_plan(pid), 200, "issue GE1 v1")
    st, v1_before = get(ARRIVALD, "/plans/%s" % pid)
    check(c, st == 200 and v1_before.get("status") == "issued", "v1 should be issued")
    expect_status(c, put(ARRIVALD, "/plans/%s/items/GE1-W1" % pid, {"track_id": "T3"}), 409, "issued item edit must fail", "plan_immutable")
    expect_status(c, R.issue_plan(pid), 409, "re-issue must fail", "plan_immutable")
    st, comp = post(ARRIVALD, "/plans/%s/compensate" % pid, {"wagon_id": "GE1-W1", "action": "reassign", "to_track_id": "T3", "reason": "late cut"})
    expect_status(c, (st, comp), 201, "compensation on issued plan")
    st, v1_after = get(ARRIVALD, "/plans/%s" % pid)
    check(c, st == 200 and v1_after.get("plan_hash") == v1_before.get("plan_hash") and v1_after.get("issued_at") == v1_before.get("issued_at"), "issued plan header must be immutable")
    items_before = {it["wagon_id"]: (it["mode"], it["track_id"]) for it in v1_before.get("items", [])}
    items_after = {it["wagon_id"]: (it["mode"], it["track_id"]) for it in v1_after.get("items", [])}
    check(c, items_before == items_after, "issued items must stay unchanged after compensation: %s vs %s" % (items_before, items_after))
    check(c, len(v1_after.get("compensations", [])) == 1 and v1_after["compensations"][0]["to_track_id"] == "T3", "compensation must be recorded")
    expect_status(c, R.create_arrival("GE2", 41, 1), 201, "create arrival GE2")
    st, q1 = R.create_plan("GE2", "H1", "2026-12-28T05:00:10Z")
    expect_status(c, (st, q1), 201, "draft plan GE2")
    expect_status(c, post(ARRIVALD, "/plans/%s/compensate" % q1["plan_id"], {"wagon_id": "GE2-W1", "action": "reassign", "to_track_id": "T3", "reason": "x"}), 409, "compensation needs an issued plan", "plan_not_issued")
    st, p2 = R.create_plan("GE1", "H1", "2026-12-28T05:00:05Z")
    expect_status(c, (st, p2), 201, "plan GE1 v2 draft")
    expect_status(c, R.issue_plan(p2["plan_id"]), 200, "issue GE1 v2")
    st, v1_final = get(ARRIVALD, "/plans/%s" % pid)
    check(c, st == 200 and v1_final.get("plan_hash") == v1_before.get("plan_hash") and len(v1_final.get("items", [])) == 2, "v1 must remain intact after v2 issue")


def group10(c):
    """Business rows, outbox and idempotency are all-or-nothing."""
    R.reset_all()
    fp = {"X-Inject-Failure": "pre_outbox"}
    body = R.arrival_body("GF1", 50, [R.wagon("GF1-W1", 1)])
    k = R.key()
    expect_status(c, post(ARRIVALD, "/arrivals", body, k, fp), 500, "failpoint on arrival create", "injected_failure")
    check(c, psql("SELECT COUNT(*) FROM arrivals WHERE id='GF1'") == "0", "failed arrival create must roll back the row")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE aggregate_id='GF1'") == "0", "failed arrival create must not write outbox")
    check(c, psql("SELECT COUNT(*) FROM idempotency WHERE key = '%s'" % k) == "0", "failed arrival create must not cache idempotency")
    expect_status(c, post(ARRIVALD, "/arrivals", body, k), 201, "retry after failed create with same key")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='arrival.registered' AND aggregate_id='GF1'") == "1", "successful create emits one event")
    expect_status(c, R.create_arrival("GF2", 51, 1), 201, "create arrival GF2")
    st, pl = R.create_plan("GF2", "H1", "2026-12-28T06:00:00Z")
    expect_status(c, (st, pl), 201, "plan GF2")
    expect_status(c, R.issue_plan(pl["plan_id"], fp), 500, "failpoint on plan issue", "injected_failure")
    check(c, psql("SELECT status FROM hump_plans WHERE id='%s'" % pl["plan_id"]) == "draft", "failed issue must leave the plan draft")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='plan.issued' AND aggregate_id='%s'" % pl["plan_id"]) == "0", "failed issue must not write outbox")
    expect_status(c, R.issue_plan(pl["plan_id"]), 200, "retry plan issue after failpoint")
    pb = {"wagon_id": "GF-WP", "length_mm": 1000, "weight_kg": 1000}
    kp = R.key()
    expect_status(c, post(YARDD, "/tracks/T1/place", pb, kp, fp), 500, "failpoint on placement", "injected_failure")
    check(c, psql("SELECT COUNT(*) FROM track_occupancy WHERE wagon_id='GF-WP' AND released_at IS NULL") == "0", "failed placement must roll back occupancy")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='track.placed' AND aggregate_id='GF-WP'") == "0", "failed placement must not write outbox")
    expect_status(c, post(YARDD, "/tracks/T1/place", pb, kp), 201, "retry placement after failpoint")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='track.placed' AND aggregate_id='GF-WP'") == "1", "successful placement must emit exactly one event")
    expect_status(c, R.create_shift("GF-S1", "L1", "2026-12-29T00:00:00Z", "2026-12-29T08:00:00Z"), 201, "create shift GF-S1")
    tb = {"id": "GF-T1", "loco_id": "L1", "shift_id": "GF-S1", "kind": "hump", "track_id": "T1", "starts_at": "2026-12-29T00:00:00Z", "ends_at": "2026-12-29T01:00:00Z"}
    kt = R.key()
    expect_status(c, post(YARDD, "/tasks", tb, kt, fp), 500, "failpoint on task create", "injected_failure")
    check(c, psql("SELECT COUNT(*) FROM shunt_tasks WHERE id='GF-T1'") == "0", "failed task create must roll back")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='task.created' AND aggregate_id='GF-T1'") == "0", "failed task create must not write outbox")
    expect_status(c, post(YARDD, "/tasks", tb, kt), 201, "retry task create after failpoint")
    check(c, psql("SELECT COUNT(*) FROM outbox WHERE topic='task.created' AND aggregate_id='GF-T1'") == "1", "successful task create emits one event")


def group11(c):
    """Legacy ledger replay, canonical hash and cutover refusal."""
    R.reset_all()
    expected, count = R.expected_legacy_hash()
    check(c, count == 6, "fixture should expose 6 posted legacy rows")
    st, r1 = post(CUTOVERD, "/cutover/replay", {})
    expect_status(c, (st, r1), 200, "first replay")
    check(c, r1.get("state") == "replayed" and r1.get("legacy_hash") == expected and r1.get("target_hash") == expected and r1.get("target_count") == 6 and r1.get("conflicts") == [],
          "replay result mismatch: %s" % json.dumps(r1)[:300])
    st, r2 = post(CUTOVERD, "/cutover/replay", {})
    expect_status(c, (st, r2), 200, "second replay")
    check(c, r2.get("target_count") == 6 and r2.get("legacy_hash") == expected, "replay must be idempotent")
    check(c, psql("SELECT COUNT(*) FROM ledger_entries") == "6" and psql("SELECT COUNT(*) FROM ledger_entries WHERE entry_key='LG-0007'") == "0", "void row must not be replayed")
    st, e1 = post(CUTOVERD, "/cutover/execute", {"expected_hash": "deadbeef"})
    expect_status(c, (st, e1), 409, "execute with wrong expected hash", "hash_mismatch")
    st, s1 = get(CUTOVERD, "/cutover/status")
    check(c, st == 200 and s1.get("state") == "refused", "status must be refused after hash mismatch: %s" % json.dumps(s1)[:200])
    st, e2 = post(CUTOVERD, "/cutover/execute", {"expected_hash": expected})
    expect_status(c, (st, e2), 200, "execute with the correct hash")
    check(c, e2.get("state") == "cutover" and e2.get("entry_count") == 6, "cutover result mismatch")
    st, s2 = get(CUTOVERD, "/cutover/status")
    check(c, st == 200 and s2.get("state") == "cutover" and s2.get("entry_count") == 6, "status must be cutover")
    proc = R.mysql_root("UPDATE legacy_ledger SET amount_mm = 14001 WHERE entry_key = 'LG-0002'")
    check(c, proc.returncode == 0, "failed to tamper legacy row for the refusal test : %s" % proc.stderr.strip())
    st, r3 = post(CUTOVERD, "/cutover/replay", {})
    expect_status(c, (st, r3), 200, "replay after legacy tamper")
    check(c, r3.get("state") == "refused" and "LG-0002" in r3.get("conflicts", []), "tampered key must be reported as conflict: %s" % json.dumps(r3)[:300])
    check(c, psql("SELECT amount_mm FROM ledger_entries WHERE entry_key='LG-0002'") == "14000", "target ledger must keep the original value on conflict")
    st, e3 = post(CUTOVERD, "/cutover/execute", {"expected_hash": expected})
    expect_status(c, (st, e3), 409, "execute must refuse when target and legacy disagree", "hash_mismatch")
    st, s3 = get(CUTOVERD, "/cutover/status")
    check(c, st == 200 and s3.get("state") == "refused", "status must be refused after target mismatch")
    proc = R.mysql_root("UPDATE legacy_ledger SET amount_mm = 14000 WHERE entry_key = 'LG-0002'")
    check(c, proc.returncode == 0, "failed to restore legacy row: %s" % proc.stderr.strip())
    st, r4 = post(CUTOVERD, "/cutover/replay", {})
    expect_status(c, (st, r4), 200, "replay after restore")
    check(c, r4.get("state") == "replayed" and r4.get("conflicts") == [], "restored legacy must replay cleanly")


def group12(c):
    """State survives a restart; the legacy database stays read-only."""
    R.reset_all()
    expect_status(c, R.create_arrival("GR1", 60, 1), 201, "create arrival GR1")
    st, pl = R.create_plan("GR1", "H1", "2026-12-28T07:00:00Z")
    expect_status(c, (st, pl), 201, "plan GR1")
    expect_status(c, R.issue_plan(pl["plan_id"]), 200, "issue GR1")
    expect_status(c, R.create_shift("GR-S1", "L1", "2026-12-29T00:00:00Z", "2026-12-29T08:00:00Z"), 201, "shift GR-S1")
    expect_status(c, R.create_task("GR-T1", "L1", "GR-S1", "hump", "T1", "2026-12-29T00:00:00Z", "2026-12-29T01:00:00Z"), 201, "task GR-T1")
    expect_status(c, post(YARDD, "/tasks/GR-T1/start", {}), 200, "start GR-T1")
    expect_status(c, R.place_wagon("T2", "GR-W1", 10000, 50000), 201, "place GR-W1 on T2")
    expect_status(c, R.place_wagon("T1", "GR-W2", 5000, 5000), 201, "place GR-W2 on T1")
    expect_status(c, R.release_wagon("T1", "GR-W2"), 200, "release GR-W2")
    st, t1_after_release = get(YARDD, "/tracks/T1")
    check(c, st == 200 and t1_after_release.get("used_length_mm") == 0 and t1_after_release.get("used_weight_kg") == 0 and t1_after_release.get("items") == [], "released occupancy must not count in track usage: %s" % json.dumps(t1_after_release)[:200])
    st, rep = post(CUTOVERD, "/cutover/replay", {})
    expect_status(c, (st, rep), 200, "replay before restart")
    legacy_before = R.read_legacy_posted()
    def snapshot():
        return {
            "arrival": get(ARRIVALD, "/arrivals/GR1")[1],
            "plan": get(ARRIVALD, "/plans/%s" % pl["plan_id"])[1],
            "task": get(YARDD, "/tasks/GR-T1")[1],
            "t2": get(YARDD, "/tracks/T2")[1],
            "t1": get(YARDD, "/tracks/T1")[1],
            "cutover": get(CUTOVERD, "/cutover/status")[1],
            "outbox": psql("SELECT COUNT(*) FROM outbox"),
        }
    before = snapshot()
    rc, out = R.restart_services()
    check(c, rc == 0 and "all healthy" in out, "services.sh restart failed: rc=%s out=%s" % (rc, out[-600:]))
    after = snapshot()
    for name in ("arrival", "plan", "task", "t2", "t1", "outbox"):
        check(c, before[name] == after[name], "state %s changed across restart: before=%s after=%s" % (name, json.dumps(before[name])[:160], json.dumps(after[name])[:160]))
    check(c, after["cutover"].get("state") == "replayed" and after["cutover"].get("legacy_hash") == rep.get("legacy_hash"), "cutover state must survive restart")
    expect_status(c, R.place_wagon("T2", "GR-W3", 6000, 10000), 422, "persisted occupancy must still cap T2 after restart", "capacity_exceeded")
    ins = R.mysql_ro("INSERT INTO legacy_ledger(entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg, status) VALUES ('RO-TEST', 1, 'W-RO', 'T1', 1, 1, 'posted')")
    check(c, ins.returncode != 0, "read-only legacy user must not be able to insert")
    upd = R.mysql_ro("UPDATE legacy_ledger SET amount_mm = 1 WHERE entry_key = 'LG-0001'")
    check(c, upd.returncode != 0, "read-only legacy user must not be able to update")
    legacy_after = R.read_legacy_posted()
    check(c, legacy_before == legacy_after, "legacy rows must be unchanged by new services")
    st, lh = get(LEGACY, "/health")
    check(c, st == 200 and lh.get("status") == "UP" and lh.get("legacy_rows") == 6, "legacy monolith must stay healthy: %s" % json.dumps(lh)[:160])
    st, ll = get(LEGACY, "/legacy/ledger")
    check(c, st == 200 and isinstance(ll, list) and len(ll) == 7, "legacy ledger endpoint must return 7 rows")


GROUPS = [
    ("G1", "arrival order and same-second hump exclusion", group1),
    ("G2", "issued plan vs late wagons and new versions", group2),
    ("G3", "no-hump wagons routed by push", group3),
    ("G4", "dual capacity with exact boundaries", group4),
    ("G5", "concurrent placements never exceed capacity", group5),
    ("G6", "shift and task overlap", group6),
    ("G7", "dependencies and reverse cancellation", group7),
    ("G8", "idempotency and duplicate writes", group8),
    ("G9", "immutability after issue and compensation", group9),
    ("G10", "all-or-nothing business rows and outbox", group10),
    ("G11", "legacy replay and hash-guarded cutover", group11),
    ("G12", "restart consistency and read-only legacy database", group12),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="/logs/verifier/grade-detail.json")
    parser.add_argument("--reward-dir", default="/logs/verifier")
    parser.add_argument("--no-start", action="store_true")
    parser.add_argument("--fail-fast", action="store_true")
    args = parser.parse_args()
    started = time.time()
    print("GRADE_START %s" % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    build_ok = True
    if args.no_start:
        ok = True
        for base in (ARRIVALD, YARDD, CUTOVERD, LEGACY):
            try:
                st, _ = get(base, "/healthz" if base != LEGACY else "/health", timeout=3)
                ok = ok and st == 200
            except Exception:
                ok = False
        build_ok = ok
        print("SERVICES_PRECONDITION ok=%s" % ok)
    else:
        rc, out = R.start_services()
        print("SERVICES_START rc=%s" % rc)
        if rc != 0 or "all healthy" not in out:
            build_ok = False
            print("SERVICES_START_OUTPUT: %s" % out[-1200:])
    results = []
    passed = 0
    stopped_early = False
    for gid, name, fn in GROUPS:
        if stopped_early:
            results.append({"id": gid, "name": name, "passed": False, "skipped": True, "failures": ["skipped after earlier failure"], "duration_ms": 0})
            continue
        t0 = time.time()
        failures = []
        if not build_ok:
            failures = ["services did not build or start; group not evaluated"]
        else:
            try:
                fn(failures)
            except Exception as exc:
                failures.append("exception: %s: %s" % (type(exc).__name__, exc))
                failures.append(traceback.format_exc()[-700:])
        ok = len(failures) == 0
        if ok:
            passed += 1
        results.append({"id": gid, "name": name, "passed": ok, "failures": failures, "duration_ms": int((time.time() - t0) * 1000)})
        print("GRADE_GROUP %s passed=%s failures=%d duration_ms=%d" % (gid, str(ok).lower(), len(failures), int((time.time() - t0) * 1000)))
        for f in failures[:4]:
            print("  FAIL %s: %s" % (gid, f.replace("\n", " ")[:400]))
        if not ok and args.fail_fast:
            stopped_early = True
    detail = {
        "score": passed,
        "total": len(GROUPS),
        "passed": passed,
        "services_started": build_ok,
        "stopped_early": stopped_early,
        "groups": results,
        "duration_ms": int((time.time() - started) * 1000),
        "finished_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    os.makedirs(args.reward_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as fh:
        json.dump(detail, fh, ensure_ascii=False, indent=2)
    reward = 1.0 if passed == len(GROUPS) else 0.0
    with open(os.path.join(args.reward_dir, "reward.txt"), "w", encoding="utf-8") as fh:
        fh.write("%.1f\n" % reward)
    with open(os.path.join(args.reward_dir, "reward.json"), "w", encoding="utf-8") as fh:
        json.dump({"reward": reward, "groups_passed": passed, "groups_total": len(GROUPS)}, fh)
    print("GRADE ref=%d/%d empty_or_candidate=%d/%d" % (passed, len(GROUPS), passed, len(GROUPS)))
    print("GRADE_END score=%d/%d duration_ms=%d" % (passed, len(GROUPS), detail["duration_ms"]))
    return 0 if passed == len(GROUPS) else 1


if __name__ == "__main__":
    sys.exit(main())