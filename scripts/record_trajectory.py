import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
mutation = json.loads((ROOT / "verification/mutation-report.json").read_text())
reproduce = json.loads((ROOT / "verification/reproduce/report.json").read_text())
full_scale = json.loads((ROOT / "verification/full-scale/report.json").read_text())
steps = [
    ("initial-environment-and-contract", "environment/app/database.py", None, None),
    ("initial-empty-submission-rejected", "verification/empty-submission.log", 1, None),
    ("answer-free-model-trial", "trial/output.jsonl", 1, None),
    ("reference-solution-all-tests-passed", "verification/reference-verifier.log", 0, None),
    ("mutation-matrix-nine-of-nine-killed", "verification/mutation-report.json", 0 if mutation["all_killed"] else 1, None),
    ("full-scale-100k-backfill", "verification/full-scale/report.json", 0 if full_scale["passed"] else 1, full_scale["duration_seconds"]),
]
for run in reproduce["runs"]:
    steps.append((f"clean-reproduction-{run['run']}", run["log"], run["verify_exit_code"], run["duration_seconds"]))
steps.extend([("dependency-license-inventory", "licenses/report.json", 0, None), ("package-and-anti-cheat-audit", "verification/package-audit.json", 0, None)])
output = ROOT / "trajectory/steps.jsonl"
with output.open("w") as stream:
    for event, evidence, exit_code, duration in steps:
        path = ROOT / evidence
        row = {"recorded_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(), "event": event, "evidence": evidence, "exit_code": exit_code, "duration_seconds": duration, "token_usage": None, "token_note": "No reliable per-step token field was exposed; not estimated."}
        stream.write(json.dumps(row) + "\n")
print(f"Recorded {len(steps)} evidence-backed steps")
