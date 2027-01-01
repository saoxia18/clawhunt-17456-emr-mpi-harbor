#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"
bash solution/solve.sh
bash verify.sh
.venv/bin/python scripts/verify_empty.py
.venv/bin/python scripts/run_mutations.py
.venv/bin/python scripts/full_scale_smoke.py
.venv/bin/python scripts/clean_reproduce.py
.venv/bin/python scripts/license_scan.py
.venv/bin/python scripts/audit_package.py
.venv/bin/python scripts/record_trajectory.py
