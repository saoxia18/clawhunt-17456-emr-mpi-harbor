import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "verification/mutations"
OUT.mkdir(parents=True, exist_ok=True)
MUTATIONS = [
    {"id": "M1_VERSION_REGRESSION", "file": "environment/app/main.py", "old": "if row is not None and data.version <= row.version:", "new": "if False and row is not None and data.version <= row.version:", "covered_test": "test_result_versions_never_regress"},
    {"id": "M2_EPOCH_FENCE_REMOVED", "file": "environment/app/main.py", "old": "check_epoch(state, x_migration_epoch)", "new": "None", "covered_test": "test_cutover_epoch_fence_and_rollback_preserves_events"},
    {"id": "M3_MPI_MAPPING_REMOVED", "file": "environment/app/main.py", "old": "event.mpi_patient_id = target.id", "new": "pass", "covered_test": "test_mpi_merge_split_and_immutable_history"},
    {"id": "M4_AUDIT_RECOVERY_REMOVED", "file": "environment/app/main.py", "old": "add_audit(session, event.event_id, \"clinical.recovery\", {\"event_id\": event.event_id, \"event_type\": event.event_type})", "new": "None", "covered_test": "test_event_audit_crash_recovery"},
    {"id": "M5_ROLLBACK_DUAL_WRITE", "file": "environment/app/main.py", "old": "DUAL_STAGES = {\"dual_write\", \"backfilling\", \"v2_read\", \"completed\"}", "new": "DUAL_STAGES = {\"dual_write\", \"backfilling\", \"v2_read\", \"completed\", \"rolled_back\"}", "covered_test": "test_cutover_epoch_fence_and_rollback_preserves_events"},
    {"id": "M6_LEGACY_ORDER_BROKEN", "file": "environment/app/main.py", "old": "row.status != \"ordered\"", "new": "row.status != \"dispensed\"", "covered_test": "test_legacy_order_transitions_and_cross_facility_isolation"},
    {"id": "M7_CHECKPOINT_NOT_ADVANCED", "file": "environment/app/main.py", "old": "state.result_checkpoint = result_checkpoint", "new": "state.result_checkpoint = 0", "covered_test": "test_backfill_crash_resume_and_replay"},
    {"id": "M8_EVENT_WRITES_DISABLED", "file": "environment/app/main.py", "old": "if state.stage in DUAL_STAGES:", "new": "if False and state.stage in DUAL_STAGES:", "covered_test": "test_migration_state_machine_and_dual_write"},
    {"id": "M9_VERIFIER_TAMPERED", "file": "tests/test_emr.py", "old": "def h(site=\"site-a\", **extra):", "new": "# unauthorized verifier change\ndef h(site=\"site-a\", **extra):", "covered_test": "tests/check_integrity.py"},
]
results = []
for mutation in MUTATIONS:
    with tempfile.TemporaryDirectory(prefix="emr-mutant-") as temporary:
        work = Path(temporary) / "task"
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".venv", ".git", "__pycache__", ".pytest_cache", "verification", "trial", "trajectory", "anti-cheat", "licenses", "*.db", "*.pyc"))
        target = work / mutation["file"]
        text = target.read_text()
        occurrences = text.count(mutation["old"])
        if occurrences < 1:
            raise RuntimeError(f"Mutation target missing: {mutation['id']}")
        target.write_text(text.replace(mutation["old"], mutation["new"]))
        log = OUT / f"{mutation['id']}.log"
        with log.open("w") as stream:
            completed = subprocess.run(["bash", "verify.sh"], cwd=work, stdout=stream, stderr=subprocess.STDOUT, timeout=150)
        output = log.read_text()
        match = re.search(r"(\d+) failed, (\d+) passed|(\d+) passed", output)
        failed = int(match.group(1)) if match and match.group(1) else None
        passed = int(match.group(2) or match.group(3)) if match else None
        killed = completed.returncode != 0
        results.append(dict(mutation, occurrences=occurrences, exit_code=completed.returncode, killed=killed, failed_tests=failed, passed_tests=passed, log=str(log.relative_to(ROOT))))
        print(json.dumps({"id": mutation["id"], "exit_code": completed.returncode, "killed": killed, "failed": failed, "passed": passed}), flush=True)
report = {"mutants": results, "total": len(results), "killed": sum(item["killed"] for item in results), "all_killed": all(item["killed"] for item in results), "note": "A killed mutant has a nonzero independent verifier exit; verifier tampering is rejected by SHA-256 integrity checks."}
(ROOT / "verification/mutation-report.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps({"total": report["total"], "killed": report["killed"], "all_killed": report["all_killed"]}, indent=2))
raise SystemExit(0 if report["all_killed"] else 1)
