#!/usr/bin/env python3
import hashlib
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BREAKDOWN = os.path.join(ROOT, "plan", "breakdown.md")
DEPS = os.path.join(ROOT, "plan", "deps.mmd")
CHECKPOINTS = os.path.join(ROOT, "plan", "checkpoints.jsonl")
EVID = os.path.join(ROOT, "evidence", "ac4")


def sha_file(path):
    """Hash a file the same way the checkpoint generator does.

    Text artefacts are normalised from CRLF to LF before hashing so that a Windows
    working tree and a fresh LF clone produce the same digest. A file counts as text
    when its first 8 KiB contain no NUL byte.
    """
    with open(path, "rb") as fh:
        raw = fh.read()
    if b"\x00" not in raw[:8192]:
        raw = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(raw).hexdigest()


def parse_nodes():
    text = open(BREAKDOWN, encoding="utf-8").read()
    return sorted(set(re.findall(r"^## (M\d+[A-Z]?)", text, flags=re.M))), text


def parse_edges():
    edges = []
    for line in open(DEPS, encoding="utf-8"):
        m = re.search(r"(M\d+[A-Z]?)(?:\[[^\]]*\])?\s*-->\s*(M\d+[A-Z]?)", line)
        if m:
            edges.append((m.group(1), m.group(2)))
    return edges


def find_cycle(nodes, edges):
    graph = {n: [] for n in nodes}
    for a, b in edges:
        graph.setdefault(a, []).append(b)
        graph.setdefault(b, [])
    color = {n: 0 for n in graph}
    stack = []

    def dfs(n):
        color[n] = 1
        for m in graph.get(n, []):
            if color.get(m, 0) == 1:
                return stack + [n, m]
            if color.get(m, 0) == 0:
                stack.append(n)
                hit = dfs(m)
                if hit:
                    return hit
                stack.pop()
        color[n] = 2
        return None

    for n in graph:
        if color[n] == 0:
            hit = dfs(n)
            if hit:
                return hit
    return None


def artifact_digest(rel_paths):
    lines = []
    for rel in sorted(rel_paths):
        full = os.path.join(ROOT, rel.replace("/", os.sep))
        if not os.path.isfile(full):
            return None, "missing artifact: " + rel
        lines.append(rel + ":" + sha_file(full))
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest(), None


def main():
    problems = []
    nodes, text = parse_nodes()
    if len(nodes) != 9:
        problems.append("breakdown nodes != 9: %s" % nodes)
    edges = parse_edges()
    cycle = find_cycle(nodes, edges)
    if cycle:
        problems.append("dependency cycle: %s" % cycle)
    for a, b in edges:
        if a not in nodes or b not in nodes:
            problems.append("edge references unknown node: %s -> %s" % (a, b))
    checkpoints = []
    with open(CHECKPOINTS, encoding="utf-8") as fh:
        for i, line in enumerate(fh, 1):
            if line.strip():
                try:
                    checkpoints.append(json.loads(line))
                except Exception as exc:
                    problems.append("checkpoint line %d not json: %s" % (i, exc))
    required = ["node", "title", "sha256", "utc_start", "utc_end", "wait_ms", "tokens_in", "tokens_out", "exit_code", "artifacts"]
    seen = []
    for cp in checkpoints:
        node = cp.get("node")
        seen.append(node)
        for key in required:
            if key not in cp:
                problems.append("checkpoint %s missing field %s" % (node, key))
        if cp.get("tokens_in") is None or cp.get("tokens_out") is None:
            if not cp.get("token_note"):
                problems.append("checkpoint %s has null tokens without token_note" % node)
        digest, err = artifact_digest(cp.get("artifacts") or [])
        if err:
            problems.append("checkpoint %s: %s" % (node, err))
        elif digest != cp.get("sha256"):
            problems.append("checkpoint %s sha256 mismatch: recorded %s current %s" % (node, cp.get("sha256"), digest))
        if cp.get("exit_code") != 0:
            problems.append("checkpoint %s exit_code != 0" % node)
    if sorted(seen) != sorted(nodes):
        problems.append("checkpoint nodes %s != breakdown nodes %s" % (sorted(seen), nodes))
    ok = not problems
    result = {
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "nodes": nodes,
        "edges": edges,
        "cycles": 0 if not cycle else 1,
        "checkpoints": len(checkpoints),
        "checkpoints_ok": len(checkpoints) - len([p for p in problems if "checkpoint" in p]),
        "problems": problems,
        "ok": ok,
    }
    os.makedirs(EVID, exist_ok=True)
    with open(os.path.join(EVID, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    if not ok:
        for p in problems:
            print("PLAN_FAIL " + p)
        return 1
    print("PLAN_OK nodes=9 checkpoints=9/9 cycles=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())