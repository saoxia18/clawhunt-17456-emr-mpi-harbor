import importlib.metadata
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
lock = (ROOT / "environment/requirements.lock").read_text()
packages = re.findall(r"^([A-Za-z0-9_.-]+)==", lock, re.MULTILINE)
rows = []
for package in packages:
    distribution = importlib.metadata.distribution(package)
    metadata = distribution.metadata
    rows.append({"name": distribution.name, "version": distribution.version, "license_expression": metadata.get("License-Expression"), "license_classifiers": [value for value in metadata.get_all("Classifier", []) if value.startswith("License ::")], "requires_python": metadata.get("Requires-Python")})
output = {"application_provenance": "Original task-specific EMR implementation; no copied hospital or production application source", "data_provenance": "Deterministic synthetic patients, encounters, results and medication orders; no real patient data", "runtime_external_services": [], "production_data": False, "personal_information": False, "valid_credentials": False, "locked_packages": rows}
(ROOT / "licenses/report.json").write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n")
print(json.dumps({"locked_package_count": len(rows), "report": "licenses/report.json"}, indent=2))
