import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "verification/reproduce"
OUT.mkdir(parents=True, exist_ok=True)
results = []
for number in range(1, 4):
    started = time.time()
    with tempfile.TemporaryDirectory(prefix=f"emr-reproduce-{number}-") as temporary:
        work = Path(temporary) / "task"
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".venv", ".git", "__pycache__", ".pytest_cache", "verification", "trial", "trajectory", "anti-cheat", "licenses", "*.db", "*.pyc"))
        initial_venv_absent = not (work / ".venv").exists()
        solve = subprocess.run(["bash", "solution/solve.sh"], cwd=work, text=True, capture_output=True)
        log = OUT / f"run-{number}.log"
        log.write_text("$ bash solution/solve.sh\n" + solve.stdout + solve.stderr + f"\nSOLVE_EXIT={solve.returncode}\n")
        if solve.returncode:
            verify_code = None
        else:
            with log.open("a") as stream:
                completed = subprocess.run(["bash", "verify.sh"], cwd=work, stdout=stream, stderr=subprocess.STDOUT, timeout=150)
                verify_code = completed.returncode
            with log.open("a") as stream:
                stream.write(f"\nVERIFY_EXIT={verify_code}\n")
        results.append({"run": number, "solve_exit_code": solve.returncode, "verify_exit_code": verify_code, "initial_venv_absent": initial_venv_absent, "duration_seconds": round(time.time() - started, 3), "log": str(log.relative_to(ROOT))})
report = {"runs": results, "all_passed": all(row["solve_exit_code"] == 0 and row["verify_exit_code"] == 0 for row in results)}
(OUT / "report.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
raise SystemExit(0 if report["all_passed"] else 1)
