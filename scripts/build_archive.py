import gzip
import hashlib
import io
import json
import shutil
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build_work"
OUT.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(prefix="emr-archive-") as temporary:
    staging = Path(temporary) / "emr-mpi-harbor-17456"
    shutil.copytree(ROOT, staging, ignore=shutil.ignore_patterns(".venv", ".git", "__pycache__", ".pytest_cache", "build_work", "*.db", "*.sqlite", "*.pyc", ".DS_Store"))
    shutil.copy2(ROOT / "verification/initial-app/main.py", staging / "environment/app/main.py")
    shutil.copy2(ROOT / "verification/initial-app/database.py", staging / "environment/app/database.py")
    shutil.copy2(ROOT / "verification/initial-app/seed.py", staging / "environment/app/seed.py")
    for relative in ("scripts/upload_and_submit.py", "verification/archive-report.json", "verification/archive-verifier.log"):
        path = staging / relative
        if path.exists():
            path.unlink()
    for directory in staging.rglob(".venv"):
        shutil.rmtree(directory)
    names = sorted(str(path.relative_to(staging)) for path in staging.rglob("*") if path.is_file())
    manifest_rows = []
    for relative in names:
        data = (staging / relative).read_bytes()
        manifest_rows.append({"path": relative, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {"root": staging.name, "file_count": len(names), "files": manifest_rows, "initial_environment_restored": "@app.post(\"/api/migration/stage\")" not in (staging / "environment/app/main.py").read_text(), "reference_solution_present": (staging / "solution/reference/main.py").is_file(), "docker_execution_verified": False, "docker_note": "No local Docker CLI/Desktop was available on the authoring machine; see GitHub Actions for the cloud verification result."}
    manifest_bytes = json.dumps(manifest, indent=2) .encode()
    (OUT / "manifest.json").write_bytes(manifest_bytes)
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for relative in names:
            content = (staging / relative).read_bytes()
            info = tarfile.TarInfo(name=f"{staging.name}/{relative}")
            info.size = len(content)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o755 if relative.endswith((".sh", ".py")) else 0o644
            archive.addfile(info, io.BytesIO(content))
        info = tarfile.TarInfo(name=f"{staging.name}/delivery_manifest.json")
        info.size = len(manifest_bytes)
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mode = 0o644
        archive.addfile(info, io.BytesIO(manifest_bytes))
    compressed = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=compressed, mtime=0) as output:
        output.write(raw.getvalue())
    data = compressed.getvalue()
    name = "emr-mpi-harbor-17456.tar.gz"
    (OUT / name).write_bytes(data)
    result = {"archive_name": name, "archive_bytes": len(data), "archive_sha256": hashlib.sha256(data).hexdigest(), "file_count": len(names) + 1, "manifest": "build_work/manifest.json", "initial_environment_restored": manifest["initial_environment_restored"], "reference_solution_present": manifest["reference_solution_present"], "docker_execution_verified": False}
    (OUT / "archive_info.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
