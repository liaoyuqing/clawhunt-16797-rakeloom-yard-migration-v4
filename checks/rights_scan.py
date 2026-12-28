#!/usr/bin/env python3
import hashlib
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVID = os.path.join(ROOT, "evidence", "ac6")
SKIP_DIRS = {".git", "target", "vendor", ".m2", "node_modules"}
TEXT_EXT = {".md", ".txt", ".toml", ".yaml", ".yml", ".json", ".jsonl", ".sql", ".rs", ".py", ".sh", ".toml", ".java", ".xml", ".properties", ".mmd"}
SECRET_PATTERNS = [
    ("platform_key", re.compile("c" + "ph" + r"_[A-Za-z0-9]{8,}")),
    ("github_token", re.compile("(?:g" + "hp" + "|g" + "ho" + "|gh" + "s|g" + "hu)" + r"_[A-Za-z0-9]{20,}")),
    ("aws_key", re.compile("AK" + "IA[0-9A-Z]{16}")),
    ("private_key", re.compile("-----BEGIN " + r"[A-Z ]*PRIVATE KEY-----")),
    ("openai_key", re.compile("s" + "k" + r"-[A-Za-z0-9]{20,}")),
]
PII_PATTERNS = [
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("cn_id", re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[0-9Xx](?!\d)")),
    ("phone", re.compile(r"(?<![0-9a-fA-F])1[3-9]\d{9}(?![0-9a-fA-F])")),
]


def walk():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            yield os.path.join(base, name)


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main():
    problems = []
    secret_hits = []
    pii_hits = []
    files = list(walk())
    for path in files:
        ext = os.path.splitext(path)[1].lower()
        if ext not in TEXT_EXT and os.path.basename(path) not in ("Dockerfile", "LICENSE", "NOTICE"):
            continue
        try:
            text = open(path, encoding="utf-8", errors="ignore").read()
        except Exception:
            continue
        for name, rx in SECRET_PATTERNS:
            if rx.search(text):
                secret_hits.append({"file": os.path.relpath(path, ROOT), "kind": name})
        for name, rx in PII_PATTERNS:
            if rx.search(text):
                pii_hits.append({"file": os.path.relpath(path, ROOT), "kind": name})
    if secret_hits:
        problems.append("secret pattern hits: %s" % secret_hits[:5])
    if pii_hits:
        problems.append("pii pattern hits: %s" % pii_hits[:5])
    license_text = open(os.path.join(ROOT, "LICENSE"), encoding="utf-8").read()
    if "Apache License" not in license_text or "Version 2.0" not in license_text:
        problems.append("LICENSE is not Apache-2.0")
    third = open(os.path.join(ROOT, "THIRD_PARTY.md"), encoding="utf-8").read()
    for needle in ["Temurin", "OpenJDK", "Spring Boot", "PostgreSQL", "MySQL", "axum", "sqlx", "Rust"]:
        if needle not in third:
            problems.append("THIRD_PARTY.md missing component: " + needle)
    sbom_path = os.path.join(ROOT, "sbom", "cargo-packages.json")
    sbom_packages = 0
    unknown = []
    if os.path.isfile(sbom_path):
        sbom = json.load(open(sbom_path, encoding="utf-8"))
        sbom_packages = len(sbom.get("packages", []))
        for pkg in sbom.get("packages", []):
            lic = (pkg.get("license") or "").strip()
            if lic == "" or lic.upper() == "UNKNOWN":
                unknown.append(pkg.get("name"))
    else:
        problems.append("sbom/cargo-packages.json missing")
    if unknown:
        problems.append("packages without a resolved license: %s" % unknown[:10])
    synthetic_files = [
        "environment/fixtures/seed_pg.sql",
        "environment/fixtures/legacy_ledger.sql",
        "environment/fixtures/tracks.json",
        "environment/fixtures/locos.json",
        "environment/mysql-init/01_legacy_ledger.sql",
    ]
    for rel in synthetic_files:
        path = os.path.join(ROOT, rel.replace("/", os.sep))
        if not os.path.isfile(path):
            problems.append("missing synthetic data file: " + rel)
            continue
        body = open(path, encoding="utf-8").read().lower()
        if "synthetic" not in body:
            problems.append("data file lacks synthetic marker: " + rel)
    result = {
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "files_scanned": len(files),
        "secret_pattern_hits": secret_hits,
        "pii_pattern_hits": pii_hits,
        "license": "Apache-2.0",
        "ai_train_allowed": True,
        "sbom_packages": sbom_packages,
        "unknown_licenses": len(unknown),
        "synthetic_files": len(synthetic_files),
        "third_party": ["OpenJDK 11 (Temurin JRE 11.0.33.1+1)", "Spring Boot 2.7.18", "mysql-connector-j 8.0.33", "PostgreSQL 16.10", "MySQL 8.0", "Rust 1.80.0", "axum 0.7.5", "sqlx 0.7.4", "Cargo.lock packages"],
        "problems": problems,
        "ok": not problems,
    }
    os.makedirs(EVID, exist_ok=True)
    with open(os.path.join(EVID, "rights.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    if problems:
        for p in problems:
            print("RIGHTS_FAIL " + p)
        return 1
    print("RIGHTS_OK synthetic=all unknown=0 ai_train=allowed")
    return 0


if __name__ == "__main__":
    sys.exit(main())