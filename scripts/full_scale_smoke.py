import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "verification/full-scale"
OUT.mkdir(parents=True, exist_ok=True)
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
base = f"http://127.0.0.1:{port}"
started = time.time()
with tempfile.TemporaryDirectory(prefix="emr-full-scale-") as temporary:
    db = Path(temporary) / "emr.db"
    environment = os.environ.copy()
    environment.update(EMR_DB_URL=f"sqlite:///{db}", EMR_SEED_COUNT="100000", PYTHONUNBUFFERED="1")
    log_path = OUT / "server.log"
    process = None

    def start():
        global process
        log = open(log_path, "ab")
        process = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "uvicorn", "main:app", "--app-dir", str(ROOT / "environment/app"), "--host", "127.0.0.1", "--port", str(port)], cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Server exited {process.returncode}; see {log_path}")
            try:
                if httpx.get(base + "/health", timeout=0.5).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.1)
        raise RuntimeError("Full-scale server did not become healthy")

    try:
        start()
        headers = {"X-Facility-ID": "site-a"}
        with httpx.Client(base_url=base, timeout=120) as client:
            summary = client.get("/api/seed/summary").json()
            assert summary == {"patients": 100, "encounters": 1000, "results": 100000, "medication_orders": 100}, summary
            process.terminate()
            process.wait(timeout=20)
            start()
            assert client.get("/api/seed/summary").json() == summary
            for stage in ("dual_write", "backfilling"):
                response = client.post("/api/migration/stage", json={"target_stage": stage}, headers=headers)
                assert response.status_code == 200, response.text
            calls = 0
            while True:
                response = client.post("/api/migration/backfill", json={"batch_size": 1000}, headers=headers)
                assert response.status_code == 200, response.text
                calls += 1
                state = client.get("/api/migration/state", headers=headers).json()
                if state["result_checkpoint"] == 100000 and state["order_checkpoint"] == 100:
                    break
                assert calls <= 105, state
            assert state["clinical_events"] == 100100, state
            assert state["audit_records"] == 100100, state
            version = client.get("/api/v2/results/RES-0000001", headers=headers)
            assert version.status_code == 200, version.text
        report = {"passed": True, "seed": summary, "restart_seed_idempotent": True, "backfill_http_calls": calls, "final_state": state, "duration_seconds": round(time.time() - started, 3), "server_log": "verification/full-scale/server.log"}
    finally:
        if process and process.poll() is None:
            process.terminate()
            process.wait(timeout=20)
(OUT / "report.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
