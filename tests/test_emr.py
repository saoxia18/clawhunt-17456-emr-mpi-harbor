import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor


def h(site="site-a", **extra):
    return {"X-Facility-ID": site, **extra}


def result(event_id="EVT-RESULT-001", key="RES-TEST-001", encounter=1, version=1, status="final", value="5.6"):
    return {"event_id": event_id, "result_key": key, "encounter_id": encounter, "code": "A1C", "status": status, "version": version, "value_text": value}


def rows(db, sql):
    connection = sqlite3.connect(db)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def scalar(db, sql):
    return rows(db, sql)[0][0]


def stage(client, target):
    response = client.post("/api/migration/stage", json={"target_stage": target}, headers=h())
    assert response.status_code == 200, response.text
    return response.json()


def test_seed_restart_and_legacy_contract(client, restart, db):
    assert client.get("/api/seed/summary").json() == {"patients": 8, "encounters": 8, "results": 120, "medication_orders": 4}
    first = client.get("/api/encounters", headers=h()).json()["items"]
    assert len(first) == 4 and all(row["facility_id"] == "site-a" for row in first)
    assert client.get("/api/encounters", headers=h("unknown")).status_code == 404
    assert client.get("/api/patients/1", headers=h("site-b")).status_code == 404
    assert client.get("/api/results/RES-0000001", headers=h()).status_code == 200
    restart()
    assert scalar(db, "SELECT count(*) FROM results") == 120
    assert scalar(db, "SELECT count(*) FROM patients") == 8


def test_migration_state_machine_and_dual_write(client, db):
    assert client.post("/api/migration/stage", json={"target_stage": "v2_read"}, headers=h()).status_code == 409
    assert stage(client, "dual_write")["epoch"] == 2
    response = client.post("/api/results", json=result(), headers=h())
    assert response.status_code == 200, response.text
    assert scalar(db, "SELECT count(*) FROM clinical_events WHERE event_id='EVT-RESULT-001'") == 1
    assert scalar(db, "SELECT count(*) FROM audit_log WHERE event_id='EVT-RESULT-001'") == 1
    versions = client.get("/api/v2/results/RES-TEST-001", headers=h()).json()["items"]
    assert len(versions) == 1 and versions[0]["version"] == 1


def test_result_versions_never_regress(client):
    stage(client, "dual_write")
    assert client.post("/api/results", json=result("EVT-V1", "RES-VERSION", version=1), headers=h()).status_code == 200
    corrected = result("EVT-V2", "RES-VERSION", version=2, status="corrected", value="6.1")
    assert client.post("/api/results", json=corrected, headers=h()).status_code == 200
    replay = result("EVT-OLD", "RES-VERSION", version=1, value="0.0")
    assert client.post("/api/results", json=replay, headers=h()).json()["version"] == 2
    items = client.get("/api/v2/results/RES-VERSION", headers=h()).json()["items"]
    assert [item["version"] for item in items] == [1, 2]
    assert client.post("/api/results", json=result("EVT-BAD", "RES-BAD", version=1, status="corrected"), headers=h()).status_code == 422


def test_fifty_way_event_idempotency(client, db):
    stage(client, "dual_write")
    payload = result("EVT-CONCURRENT-001", "RES-CONCURRENT-001")
    def send(_):
        response = client.post("/api/results", json=payload, headers=h())
        return response.status_code
    with ThreadPoolExecutor(max_workers=50) as pool:
        statuses = list(pool.map(send, range(50)))
    assert statuses == [200] * 50
    assert scalar(db, "SELECT count(*) FROM clinical_events WHERE event_id='EVT-CONCURRENT-001'") == 1
    assert scalar(db, "SELECT count(*) FROM audit_log WHERE event_id='EVT-CONCURRENT-001'") == 1


def test_event_audit_crash_recovery(client, db):
    stage(client, "dual_write")
    response = client.post("/api/results", json=result("EVT-CRASH-001", "RES-CRASH-001"), headers=h(**{"X-Crash-Point": "after_event_before_audit"}))
    assert response.status_code == 503
    assert scalar(db, "SELECT count(*) FROM clinical_events WHERE event_id='EVT-CRASH-001'") == 1
    assert scalar(db, "SELECT count(*) FROM audit_log WHERE event_id='EVT-CRASH-001'") == 0
    recovered = client.post("/api/migration/recover", headers=h()).json()
    assert recovered["audits_recovered"] == 1
    assert client.post("/api/migration/recover", headers=h()).json()["audits_recovered"] == 0


def test_backfill_crash_resume_and_replay(client, db):
    stage(client, "dual_write")
    stage(client, "backfilling")
    response = client.post("/api/migration/backfill", json={"batch_size": 5}, headers=h(**{"X-Crash-Point": "after_batch_before_checkpoint"}))
    assert response.status_code == 503
    assert scalar(db, "SELECT count(*) FROM clinical_events") == 5
    assert scalar(db, "SELECT result_checkpoint FROM migration_state WHERE id=1") == 0
    response = client.post("/api/migration/backfill", json={"batch_size": 1000}, headers=h())
    assert response.status_code == 200, response.text
    assert scalar(db, "SELECT result_checkpoint FROM migration_state WHERE id=1") == 120
    assert scalar(db, "SELECT order_checkpoint FROM migration_state WHERE id=1") == 4
    assert scalar(db, "SELECT count(*) FROM clinical_events WHERE event_type='result'") == 120
    assert scalar(db, "SELECT count(*) FROM clinical_events WHERE event_type='medication_order'") == 4
    before = scalar(db, "SELECT count(*) FROM clinical_events")
    assert client.post("/api/migration/backfill", json={"batch_size": 1000}, headers=h()).json()["events_inserted"] == 0
    assert scalar(db, "SELECT count(*) FROM clinical_events") == before


def test_mpi_merge_split_and_immutable_history(client, db):
    stage(client, "dual_write")
    client.post("/api/results", json=result("EVT-PRE-MERGE", "RES-PRE-MERGE"), headers=h())
    payload = {"event_id": "EVT-MERGE-001", "source_patient_id": 1, "target_patient_id": 2}
    response = client.post("/api/mpi/merge", json=payload, headers=h())
    assert response.status_code == 200, response.text
    assert response.json()["mpi_patient_id"] == 2
    assert scalar(db, "SELECT mpi_patient_id FROM clinical_events WHERE event_id='EVT-PRE-MERGE'") == 2
    assert client.post("/api/mpi/merge", json=payload, headers=h()).json()["mpi_patient_id"] == 2
    assert scalar(db, "SELECT count(*) FROM mpi_links WHERE event_id='EVT-MERGE-001'") == 1
    assert client.get("/api/patients/1", headers=h()).json()["status"] == "merged"
    assert client.get("/api/patients/1", headers=h("site-b")).status_code == 404
    assert client.get("/api/mpi/patients/1", headers=h()).json()["mpi_patient_id"] == 2
    client.post("/api/results", json=result("EVT-MERGED-WRITE", "RES-MERGED-WRITE"), headers=h())
    assert scalar(db, "SELECT mpi_patient_id FROM clinical_events WHERE event_id='EVT-MERGED-WRITE'") == 2
    split = client.post("/api/mpi/patients/1/split", json={"event_id": "EVT-SPLIT-001"}, headers=h())
    assert split.status_code == 200, split.text
    assert split.json()["identity_version"] == 2
    links = client.get("/api/mpi/links", headers=h()).json()["items"]
    assert [item["link_type"] for item in links] == ["merge", "split"]
    assert client.post("/api/mpi/patients/3/split", json={"event_id": "EVT-SPLIT-BAD"}, headers=h()).status_code == 409


def test_mpi_merge_crash_recovers_event_mapping(client, db):
    stage(client, "dual_write")
    client.post("/api/results", json=result("EVT-BEFORE-MERGE", "RES-BEFORE-MERGE"), headers=h())
    response = client.post("/api/mpi/merge", json={"event_id": "EVT-MERGE-CRASH", "source_patient_id": 1, "target_patient_id": 2}, headers=h(**{"X-Crash-Point": "after_merge_before_event_map"}))
    assert response.status_code == 503
    assert scalar(db, "SELECT mpi_patient_id FROM clinical_events WHERE event_id='EVT-BEFORE-MERGE'") == 1
    assert client.post("/api/migration/recover", headers=h()).json()["mpi_mappings_recovered"] >= 1
    assert scalar(db, "SELECT mpi_patient_id FROM clinical_events WHERE event_id='EVT-BEFORE-MERGE'") == 2


def test_cutover_epoch_fence_and_rollback_preserves_events(client, db):
    stage(client, "dual_write")
    client.post("/api/results", json=result("EVT-RETAINED", "RES-RETAINED"), headers=h())
    stage(client, "backfilling")
    current = stage(client, "v2_read")
    assert current["epoch"] == 4
    stale = client.post("/api/results", json=result("EVT-STALE", "RES-STALE"), headers=h(**{"X-Migration-Epoch": "1"}))
    assert stale.status_code == 409
    assert scalar(db, "SELECT count(*) FROM clinical_events WHERE event_id='EVT-STALE'") == 0
    rolled = stage(client, "rolled_back")
    assert rolled["epoch"] == 5
    client.post("/api/results", json=result("EVT-ROLLBACK", "RES-ROLLBACK"), headers=h())
    assert scalar(db, "SELECT count(*) FROM clinical_events WHERE event_id='EVT-ROLLBACK'") == 0
    assert scalar(db, "SELECT count(*) FROM clinical_events WHERE event_id='EVT-RETAINED'") == 1
    assert client.post("/api/migration/stage", json={"target_stage": "completed"}, headers=h()).status_code == 409


def test_legacy_order_transitions_and_cross_facility_isolation(client):
    assert client.post("/api/orders/MED-0000001/status", json={"status": "dispensed"}, headers=h()).status_code == 200
    assert client.post("/api/orders/MED-0000001/status", json={"status": "cancelled"}, headers=h()).status_code == 409
    assert client.post("/api/orders/MED-0000002/status", json={"status": "dispensed"}, headers=h()).status_code == 404
    assert client.post("/api/orders/MED-0000002/status", json={"status": "dispensed"}, headers=h("site-b")).status_code == 200
    assert client.get("/api/results/RES-0000001", headers=h("site-b")).status_code == 404


def test_audit_and_error_paths_do_not_leak_identity(client):
    stage(client, "dual_write")
    client.post("/api/results", json=result("EVT-PRIVACY", "RES-PRIVACY"), headers=h(**{"Authorization": "Bearer not-a-real-secret"}))
    response = client.get("/api/migration/audit", headers=h())
    assert response.status_code == 200
    text = response.text
    assert "Synthetic Patient" not in text and "display_name" not in text and "Authorization" not in text and "not-a-real-secret" not in text
    assert client.post("/api/results", json=result("EVT-XSITE", "RES-XSITE", encounter=2), headers=h()).status_code == 404
    assert client.get("/api/v2/results/DOES-NOT-EXIST", headers=h()).status_code == 404
