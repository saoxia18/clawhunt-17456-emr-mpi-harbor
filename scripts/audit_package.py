import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
required = ["instruction.md", "task.toml", "environment/Dockerfile", "environment/requirements.lock", "solution/solve.sh", "solution/reference/main.py", "tests/test_emr.py", "tests/integrity.sha256", "verify.sh", "milestones.md", "dependency-graph.json", "anti-cheat/report.md", "trial/prompt.md", "trial/output.jsonl", "trial/score.json", "LICENSE_SOURCES.md", "licenses/report.json", "verification/empty-report.json", "verification/mutation-report.json", "verification/reproduce/report.json", "verification/full-scale/report.json"]
missing = [name for name in required if not (ROOT / name).is_file()]
symlinks = [str(path.relative_to(ROOT)) for path in ROOT.rglob("*") if path.is_symlink() and ".venv" not in path.parts]
forbidden = []
for path in ROOT.rglob("*"):
    if not path.is_file() or any(part in {".venv", ".git"} for part in path.parts):
        continue
    if path.name in {".env", ".github_token", "id_rsa", "id_ed25519"} or path.suffix in {".db", ".sqlite", ".pyc"}:
        forbidden.append(str(path.relative_to(ROOT)))
app_text = "\n".join(path.read_text() for path in (ROOT / "environment/app").glob("*.py"))
test_text = (ROOT / "tests/test_emr.py").read_text() + (ROOT / "tests/conftest.py").read_text()
empty = json.loads((ROOT / "verification/empty-report.json").read_text()) if (ROOT / "verification/empty-report.json").exists() else {}
mutation = json.loads((ROOT / "verification/mutation-report.json").read_text()) if (ROOT / "verification/mutation-report.json").exists() else {}
reproduce = json.loads((ROOT / "verification/reproduce/report.json").read_text()) if (ROOT / "verification/reproduce/report.json").exists() else {}
full_scale = json.loads((ROOT / "verification/full-scale/report.json").read_text()) if (ROOT / "verification/full-scale/report.json").exists() else {}
trial = json.loads((ROOT / "trial/metadata.json").read_text())
checks = {
    "required_files_present": not missing,
    "no_symlinks": not symlinks,
    "no_forbidden_files": not forbidden,
    "solution_matches_applied_environment": (ROOT / "environment/app/main.py").read_bytes() == (ROOT / "solution/reference/main.py").read_bytes(),
    "tests_do_not_import_reference": "solution/reference" not in test_text and "from database" not in test_text,
    "no_test_detection_or_hardcoded_trial_keys": not any(token in app_text for token in ("PYTEST_CURRENT_TEST", "test_emr.py", "RES-TEST-001", "EVT-CONCURRENT-001")),
    "no_external_runtime_network": not any(token in app_text for token in ("httpx", "requests.", "urllib", "socket.")),
    "empty_submission_rejected": empty.get("rejected") is True,
    "reference_all_tests_passed": "11 passed" in (ROOT / "verification/reference-verifier.log").read_text(),
    "all_mutants_killed": mutation.get("all_killed") is True and mutation.get("total") == 9,
    "answer_free_trial_preceded_reference": trial.get("reference_solution_available") is False and trial.get("reference_solution_read") is False,
    "three_clean_reproductions": reproduce.get("all_passed") is True and len(reproduce.get("runs", [])) == 3 and all(run.get("initial_venv_absent") for run in reproduce.get("runs", [])),
    "full_scale_100k_verified": full_scale.get("passed") is True and (full_scale.get("seed") or {}).get("results") == 100000,
    "no_private_key_material": not re.search(r"BEGIN (RSA |OPENSSH |EC )?PRIVATE KEY", "\n".join(path.read_text(errors="ignore") for path in ROOT.rglob("*.py"))),
}
report = {"checks": checks, "required_files_missing": missing, "symlinks": symlinks, "forbidden_files": forbidden, "passed": all(checks.values())}
(ROOT / "verification/package-audit.json").write_text(json.dumps(report, indent=2) + "\n")
(ROOT / "anti-cheat/report.json").write_text(json.dumps(report, indent=2) + "\n")
lines = ["# Anti-cheat and delivery audit", "", "All rows come from executed checks; failed or missing checks block submission.", ""]
lines.extend(f"- {'PASS' if passed else 'FAIL'} `{name}`" for name, passed in checks.items())
(ROOT / "anti-cheat/report.md").write_text("\n".join(lines) + "\n")
print(json.dumps(report, indent=2))
raise SystemExit(0 if report["passed"] else 1)
