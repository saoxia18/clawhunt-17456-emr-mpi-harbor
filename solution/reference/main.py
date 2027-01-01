import json
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from database import AuditLog, ClinicalEvent, Encounter, Facility, MedicationOrder, MigrationState, MpiLink, Patient, Result, SessionLocal, init_db
from seed import counts, seed_database

RESULT_WRITE_LOCK = threading.Lock()
DUAL_STAGES = {"dual_write", "backfilling", "v2_read", "completed"}
RESULT_STATUSES = {"preliminary", "final", "corrected"}


@asynccontextmanager
async def lifespan(app):
    init_db()
    session = SessionLocal()
    try:
        seed_database(session, int(os.getenv("EMR_SEED_COUNT", "100000")))
    finally:
        session.close()
    yield


app = FastAPI(title="Versioned Clinical Event EMR", lifespan=lifespan)


class ResultInput(BaseModel):
    event_id: str = Field(min_length=3)
    result_key: str = Field(min_length=3)
    encounter_id: int
    code: str
    status: str
    version: int = Field(ge=1)
    value_text: str


class OrderStatusInput(BaseModel):
    status: str


class StageInput(BaseModel):
    target_stage: str


class BackfillInput(BaseModel):
    batch_size: int = Field(default=100, ge=1, le=1000)


class MergeInput(BaseModel):
    event_id: str = Field(min_length=3)
    source_patient_id: int
    target_patient_id: int


class SplitInput(BaseModel):
    event_id: str = Field(min_length=3)


class InjectedCrash(Exception):
    pass


def patient_dict(row):
    return {"id": row.id, "facility_id": row.facility_id, "external_ref": row.external_ref, "display_name": row.display_name, "status": row.status, "merged_into_id": row.merged_into_id, "identity_version": row.identity_version}


def result_dict(row):
    return {"result_key": row.result_key, "encounter_id": row.encounter_id, "code": row.code, "status": row.status, "version": row.version, "value_text": row.value_text, "updated_at": row.updated_at}


def order_dict(row):
    return {"order_key": row.order_key, "encounter_id": row.encounter_id, "medication": row.medication, "dose": row.dose, "status": row.status, "updated_at": row.updated_at}


def event_dict(row):
    payload = json.loads(row.payload_json)
    return {"event_id": row.event_id, "event_type": row.event_type, "aggregate_id": row.aggregate_id, "version": row.version, "mpi_patient_id": row.mpi_patient_id, "facility_id": row.facility_id, "epoch": row.epoch, "created_at": row.created_at, "payload": payload}


def require_facility(session, facility_id):
    if session.get(Facility, facility_id) is None:
        raise HTTPException(404, "Facility not found")


def encounter_for_facility(session, encounter_id, facility_id):
    row = session.get(Encounter, encounter_id)
    if row is None or row.facility_id != facility_id:
        raise HTTPException(404, "Encounter not found")
    return row


def migration_state(session):
    row = session.get(MigrationState, 1)
    if row is None:
        row = MigrationState(id=1)
        session.add(row)
        session.flush()
    return row


def resolved_patient_id(session, patient_id):
    visited = set()
    current = patient_id
    while current not in visited:
        visited.add(current)
        row = session.get(Patient, current)
        if row is None or row.merged_into_id is None:
            return current
        current = row.merged_into_id
    raise HTTPException(409, "MPI cycle detected")


def check_epoch(state, supplied):
    if supplied is not None and int(supplied) != state.epoch:
        raise HTTPException(409, "Stale migration epoch")


def add_audit(session, event_id, action, payload):
    existing = session.scalar(select(AuditLog).where(AuditLog.event_id == event_id))
    if existing is None:
        session.add(AuditLog(event_id=event_id, action=action, payload_json=json.dumps(payload, sort_keys=True, separators=(",", ":")), created_at="2026-03-01T00:00:00Z"))


def add_clinical_event(session, state, event_id, event_type, aggregate_id, version, patient_id, facility_id, payload):
    existing = session.scalar(select(ClinicalEvent).where(ClinicalEvent.event_id == event_id))
    if existing is not None:
        return existing, False
    pair = session.scalar(select(ClinicalEvent).where(ClinicalEvent.event_type == event_type, ClinicalEvent.aggregate_id == aggregate_id, ClinicalEvent.version == version))
    if pair is not None:
        return pair, False
    row = ClinicalEvent(event_id=event_id, event_type=event_type, aggregate_id=aggregate_id, version=version, mpi_patient_id=resolved_patient_id(session, patient_id), facility_id=facility_id, payload_json=json.dumps(payload, sort_keys=True, separators=(",", ":")), epoch=state.epoch, created_at="2026-03-01T00:00:00Z")
    session.add(row)
    session.flush()
    return row, True


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/seed/summary")
def seed_summary():
    session = SessionLocal()
    try:
        return counts(session)
    finally:
        session.close()


@app.get("/api/patients/{patient_id}")
def patient(patient_id: int, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        row = session.get(Patient, patient_id)
        if row is None or row.facility_id != x_facility_id:
            raise HTTPException(404, "Patient not found")
        return patient_dict(row)
    finally:
        session.close()


@app.get("/api/encounters")
def encounters(offset: int = 0, limit: int = 50, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        rows = session.scalars(select(Encounter).where(Encounter.facility_id == x_facility_id).order_by(Encounter.id).offset(offset).limit(min(limit, 100))).all()
        return {"items": [{"id": row.id, "patient_id": row.patient_id, "facility_id": row.facility_id, "status": row.status, "created_at": row.created_at} for row in rows]}
    finally:
        session.close()


@app.post("/api/results")
def create_result(data: ResultInput, x_facility_id: str = Header(alias="X-Facility-ID"), x_migration_epoch: str | None = Header(default=None, alias="X-Migration-Epoch"), x_crash_point: str | None = Header(default=None, alias="X-Crash-Point")):
    with RESULT_WRITE_LOCK:
        session = SessionLocal()
        try:
            require_facility(session, x_facility_id)
            encounter = encounter_for_facility(session, data.encounter_id, x_facility_id)
            state = migration_state(session)
            check_epoch(state, x_migration_epoch)
            if data.status not in RESULT_STATUSES or (data.status == "corrected" and data.version < 2):
                raise HTTPException(422, "Invalid result status/version")
            existing_event = session.scalar(select(ClinicalEvent).where(ClinicalEvent.event_id == data.event_id))
            row = session.scalar(select(Result).where(Result.result_key == data.result_key))
            if existing_event is not None:
                if row is None:
                    raise HTTPException(409, "Event/result mismatch")
                return result_dict(row)
            if row is not None and row.encounter_id != data.encounter_id:
                raise HTTPException(409, "Result already belongs to another encounter")
            if row is not None and data.version <= row.version:
                return result_dict(row)
            if row is None:
                row = Result(result_key=data.result_key, encounter_id=data.encounter_id, code=data.code, status=data.status, version=data.version, value_text=data.value_text, updated_at="2026-03-01T00:00:00Z")
                session.add(row)
            else:
                row.code = data.code
                row.status = data.status
                row.version = data.version
                row.value_text = data.value_text
                row.updated_at = "2026-03-01T00:00:00Z"
            session.flush()
            if state.stage in DUAL_STAGES:
                payload = {"result_key": data.result_key, "encounter_id": data.encounter_id, "code": data.code, "status": data.status, "version": data.version, "value_text": data.value_text}
                event, inserted = add_clinical_event(session, state, data.event_id, "result", data.result_key, data.version, encounter.patient_id, encounter.facility_id, payload)
                if x_crash_point == "after_event_before_audit":
                    session.commit()
                    raise InjectedCrash("after_event_before_audit")
                if inserted:
                    add_audit(session, event.event_id, "clinical.result", {"event_id": event.event_id, "result_key": data.result_key, "version": data.version})
            session.commit()
            return result_dict(row)
        except InjectedCrash as exc:
            raise HTTPException(503, str(exc))
        except IntegrityError:
            session.rollback()
            raise HTTPException(409, "Conflicting clinical event")
        finally:
            session.close()


@app.get("/api/results/{result_key}")
def get_result(result_key: str, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        row = session.scalar(select(Result).where(Result.result_key == result_key))
        if row is None:
            raise HTTPException(404, "Result not found")
        encounter_for_facility(session, row.encounter_id, x_facility_id)
        return result_dict(row)
    finally:
        session.close()


@app.get("/api/v2/results/{result_key}")
def get_result_versions(result_key: str, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        rows = session.scalars(select(ClinicalEvent).where(ClinicalEvent.event_type == "result", ClinicalEvent.aggregate_id == result_key, ClinicalEvent.facility_id == x_facility_id).order_by(ClinicalEvent.version)).all()
        if not rows:
            raise HTTPException(404, "Result not found")
        return {"items": [event_dict(row) for row in rows]}
    finally:
        session.close()


@app.get("/api/orders")
def orders(offset: int = 0, limit: int = 50, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        rows = session.scalars(select(MedicationOrder).join(Encounter, MedicationOrder.encounter_id == Encounter.id).where(Encounter.facility_id == x_facility_id).order_by(MedicationOrder.id).offset(offset).limit(min(limit, 100))).all()
        return {"items": [order_dict(row) for row in rows]}
    finally:
        session.close()


@app.post("/api/orders/{order_key}/status")
def update_order(order_key: str, data: OrderStatusInput, x_facility_id: str = Header(alias="X-Facility-ID"), x_migration_epoch: str | None = Header(default=None, alias="X-Migration-Epoch")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        row = session.scalar(select(MedicationOrder).where(MedicationOrder.order_key == order_key))
        if row is None:
            raise HTTPException(404, "Order not found")
        encounter = encounter_for_facility(session, row.encounter_id, x_facility_id)
        if data.status not in {"dispensed", "cancelled"} or row.status != "ordered":
            raise HTTPException(409, "Invalid medication status transition")
        state = migration_state(session)
        check_epoch(state, x_migration_epoch)
        row.status = data.status
        row.updated_at = "2026-03-01T00:00:00Z"
        if state.stage in DUAL_STAGES:
            event_id = f"ORDER-{order_key}-{data.status}"
            event, inserted = add_clinical_event(session, state, event_id, "medication_order", order_key, 1, encounter.patient_id, encounter.facility_id, {"order_key": order_key, "status": data.status})
            if inserted:
                add_audit(session, event.event_id, "clinical.medication_order", {"event_id": event_id, "order_key": order_key, "status": data.status})
        session.commit()
        return order_dict(row)
    finally:
        session.close()


@app.get("/api/migration/state")
def get_migration_state(x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        row = migration_state(session)
        return {"stage": row.stage, "epoch": row.epoch, "result_checkpoint": row.result_checkpoint, "order_checkpoint": row.order_checkpoint, "clinical_events": session.scalar(select(func.count(ClinicalEvent.id))), "audit_records": session.scalar(select(func.count(AuditLog.id)))}
    finally:
        session.close()


@app.post("/api/migration/stage")
def change_migration_stage(data: StageInput, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        row = migration_state(session)
        allowed = {"v1_only": {"dual_write"}, "dual_write": {"backfilling", "rolled_back"}, "backfilling": {"v2_read", "rolled_back"}, "v2_read": {"completed", "rolled_back"}}
        if data.target_stage not in allowed.get(row.stage, set()):
            raise HTTPException(409, "Invalid stage transition")
        row.stage = data.target_stage
        row.epoch += 1
        row.updated_at = "2026-03-01T00:00:00Z"
        session.commit()
        return {"stage": row.stage, "epoch": row.epoch, "result_checkpoint": row.result_checkpoint, "order_checkpoint": row.order_checkpoint}
    finally:
        session.close()


@app.post("/api/migration/backfill")
def backfill(data: BackfillInput | None = None, x_facility_id: str = Header(alias="X-Facility-ID"), x_crash_point: str | None = Header(default=None, alias="X-Crash-Point")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        state = migration_state(session)
        if state.stage not in {"backfilling", "v2_read", "completed"}:
            raise HTTPException(409, "Backfill is not allowed in this stage")
        data = data or BackfillInput()
        inserted = 0
        result_rows = session.scalars(select(Result).where(Result.id > state.result_checkpoint).order_by(Result.id).limit(data.batch_size)).all()
        result_checkpoint = state.result_checkpoint
        order_checkpoint = state.order_checkpoint
        for row in result_rows:
            encounter = session.get(Encounter, row.encounter_id)
            event_id = f"BACKFILL-RESULT-{row.id}-V{row.version}"
            event, was_inserted = add_clinical_event(session, state, event_id, "result", row.result_key, row.version, encounter.patient_id, encounter.facility_id, {"result_key": row.result_key, "encounter_id": row.encounter_id, "code": row.code, "status": row.status, "version": row.version, "value_text": row.value_text})
            if was_inserted:
                inserted += 1
                add_audit(session, event.event_id, "clinical.result", {"event_id": event_id, "result_key": row.result_key, "version": row.version})
        if result_rows:
            result_checkpoint = result_rows[-1].id
            session.flush()
            if x_crash_point == "after_batch_before_checkpoint" and inserted:
                session.commit()
                raise HTTPException(503, "after_batch_before_checkpoint")
        order_rows = session.scalars(select(MedicationOrder).where(MedicationOrder.id > state.order_checkpoint).order_by(MedicationOrder.id).limit(data.batch_size)).all()
        for row in order_rows:
            encounter = session.get(Encounter, row.encounter_id)
            event_id = f"BACKFILL-ORDER-{row.id}-V1"
            event, was_inserted = add_clinical_event(session, state, event_id, "medication_order", row.order_key, 1, encounter.patient_id, encounter.facility_id, {"order_key": row.order_key, "status": row.status})
            if was_inserted:
                inserted += 1
                add_audit(session, event.event_id, "clinical.medication_order", {"event_id": event_id, "order_key": row.order_key})
        if order_rows:
            order_checkpoint = order_rows[-1].id
        session.flush()
        if x_crash_point == "after_batch_before_checkpoint" and inserted:
            session.commit()
            raise HTTPException(503, "after_batch_before_checkpoint")
        state.result_checkpoint = result_checkpoint
        state.order_checkpoint = order_checkpoint
        state.updated_at = "2026-03-01T00:00:00Z"
        session.commit()
        return {"events_inserted": inserted, "checkpoint_kind": "result_and_medication_order", "result_checkpoint": state.result_checkpoint, "order_checkpoint": state.order_checkpoint}
    finally:
        session.close()


@app.post("/api/migration/recover")
def recover(x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        events = session.scalars(select(ClinicalEvent).order_by(ClinicalEvent.id)).all()
        audits_recovered = 0
        mappings_recovered = 0
        for event in events:
            audit = session.scalar(select(AuditLog).where(AuditLog.event_id == event.event_id))
            if audit is None:
                add_audit(session, event.event_id, "clinical.recovery", {"event_id": event.event_id, "event_type": event.event_type})
                audits_recovered += 1
            resolved = resolved_patient_id(session, event.mpi_patient_id)
            if resolved != event.mpi_patient_id:
                event.mpi_patient_id = resolved
                mappings_recovered += 1
        session.commit()
        return {"audits_recovered": audits_recovered, "mpi_mappings_recovered": mappings_recovered}
    finally:
        session.close()


@app.get("/api/migration/audit")
def migration_audit(x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        rows = session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
        return {"items": [{"event_id": row.event_id, "action": row.action, "payload": json.loads(row.payload_json), "created_at": row.created_at} for row in rows]}
    finally:
        session.close()


def merge_result(link):
    return {"event_id": link.event_id, "source_patient_id": link.source_patient_id, "mpi_patient_id": link.target_patient_id, "link_type": link.link_type, "irreversible": bool(link.irreversible)}


@app.post("/api/mpi/merge")
def merge_patients(data: MergeInput, x_facility_id: str = Header(alias="X-Facility-ID"), x_crash_point: str | None = Header(default=None, alias="X-Crash-Point")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        existing = session.scalar(select(MpiLink).where(MpiLink.event_id == data.event_id))
        if existing is not None:
            return merge_result(existing)
        source = session.get(Patient, data.source_patient_id)
        target = session.get(Patient, data.target_patient_id)
        if source is None or target is None:
            raise HTTPException(404, "Patient not found")
        if source.id == target.id or source.status != "active" or target.status != "active":
            raise HTTPException(409, "Patients cannot be merged")
        link = MpiLink(event_id=data.event_id, source_patient_id=source.id, target_patient_id=target.id, link_type="merge", irreversible=True, created_at="2026-03-01T00:00:00Z")
        source.status = "merged"
        source.merged_into_id = target.id
        session.add(link)
        add_audit(session, data.event_id, "mpi.merge", {"event_id": data.event_id, "source_patient_id": source.id, "target_patient_id": target.id})
        if x_crash_point == "after_merge_before_event_map":
            session.commit()
            raise HTTPException(503, "after_merge_before_event_map")
        events = session.scalars(select(ClinicalEvent).where(ClinicalEvent.mpi_patient_id == source.id)).all()
        for event in events:
            event.mpi_patient_id = target.id
        session.commit()
        return merge_result(link)
    finally:
        session.close()


@app.post("/api/mpi/patients/{patient_id}/split")
def split_patient(patient_id: int, data: SplitInput, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        existing = session.scalar(select(MpiLink).where(MpiLink.event_id == data.event_id))
        if existing is not None:
            target = session.get(Patient, existing.target_patient_id)
            return dict(patient_dict(target), mpi_patient_id=target.id, link_type="split")
        source = session.get(Patient, patient_id)
        if source is None:
            raise HTTPException(404, "Patient not found")
        if source.status != "merged" or source.merged_into_id is None:
            raise HTTPException(409, "Only a merged identity can be split")
        version = source.identity_version + 1
        target = Patient(facility_id=source.facility_id, external_ref=f"{source.external_ref}-SPLIT-V{version}", display_name=f"{source.display_name} Split V{version}", status="active", identity_version=version)
        session.add(target)
        session.flush()
        link = MpiLink(event_id=data.event_id, source_patient_id=source.id, target_patient_id=target.id, link_type="split", irreversible=True, created_at="2026-03-01T00:00:00Z")
        session.add(link)
        add_audit(session, data.event_id, "mpi.split", {"event_id": data.event_id, "source_patient_id": source.id, "target_patient_id": target.id, "identity_version": version})
        session.commit()
        return dict(patient_dict(target), mpi_patient_id=target.id, link_type="split")
    finally:
        session.close()


@app.get("/api/mpi/patients/{patient_id}")
def mpi_patient(patient_id: int, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        row = session.get(Patient, patient_id)
        if row is None:
            raise HTTPException(404, "Patient not found")
        resolved = resolved_patient_id(session, patient_id)
        links = session.scalars(select(MpiLink).where((MpiLink.source_patient_id == patient_id) | (MpiLink.target_patient_id == patient_id)).order_by(MpiLink.id)).all()
        return {"patient_id": patient_id, "mpi_patient_id": resolved, "status": row.status, "identity_version": row.identity_version, "links": [merge_result(link) for link in links]}
    finally:
        session.close()


@app.get("/api/mpi/links")
def mpi_links(x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        require_facility(session, x_facility_id)
        rows = session.scalars(select(MpiLink).order_by(MpiLink.id)).all()
        return {"items": [merge_result(row) for row in rows]}
    finally:
        session.close()
