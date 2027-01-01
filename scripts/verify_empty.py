import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="emr-empty-") as temporary:
    work = Path(temporary) / "task"
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".venv", ".git", "__pycache__", ".pytest_cache", "verification", "trial", "trajectory", "anti-cheat", "licenses", "*.db", "*.pyc"))
    shutil.copytree(ROOT / "verification/initial-app", work / "environment/app", dirs_exist_ok=True)
    log = ROOT / "verification/empty-submission.log"
    with log.open("w") as stream:
        completed = subprocess.run(["bash", "verify.sh"], cwd=work, stdout=stream, stderr=subprocess.STDOUT, timeout=150)
text = log.read_text()
failed_match = re.search(r"(\d+) failed", text)
passed_match = re.search(r"(\d+) passed", text)
report = {"exit_code": completed.returncode, "rejected": completed.returncode != 0, "failed_tests": int(failed_match.group(1)) if failed_match else None, "passed_tests": int(passed_match.group(1)) if passed_match else 0 if failed_match else None, "log": "verification/empty-submission.log", "note": "The original v1 application is the empty submission; independent tests and verifier integrity are unchanged."}
(ROOT / "verification/empty-report.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
raise SystemExit(0 if report["rejected"] else 1)
