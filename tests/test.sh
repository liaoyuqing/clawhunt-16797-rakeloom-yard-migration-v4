#!/usr/bin/env bash
set -uo pipefail
mkdir -p /logs/verifier
cd /tests
python3 /tests/grade.py --json /logs/verifier/grade-detail.json --reward-dir /logs/verifier
code=$?
echo "GRADE_EXIT=$code"
echo "reward=$(cat /logs/verifier/reward.txt 2>/dev/null)"
exit 0
