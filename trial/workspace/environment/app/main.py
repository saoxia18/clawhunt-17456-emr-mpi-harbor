import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from database import Encounter, MedicationOrder, Patient, Result, SessionLocal, init_db
from seed import counts, seed_database


@asynccontextmanager
async def lifespan(app):
    init_db()
    session = SessionLocal()
    try:
        seed_database(session, int(os.getenv("EMR_SEED_COUNT", "100000")))
    finally:
        session.close()
    yield


app = FastAPI(title="Encounter EMR v1", lifespan=lifespan)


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


def patient_dict(row):
    return {"id": row.id, "facility_id": row.facility_id, "external_ref": row.external_ref, "display_name": row.display_name, "status": row.status, "merged_into_id": row.merged_into_id, "identity_version": row.identity_version}


def result_dict(row):
    return {"result_key": row.result_key, "encounter_id": row.encounter_id, "code": row.code, "status": row.status, "version": row.version, "value_text": row.value_text, "updated_at": row.updated_at}


def encounter_for_patient(session, encounter_id, facility_id):
    row = session.get(Encounter, encounter_id)
    if row is None or row.facility_id != facility_id:
        raise HTTPException(404, "Encounter not found")
    return row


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
        rows = session.scalars(select(Encounter).where(Encounter.facility_id == x_facility_id).order_by(Encounter.id).offset(offset).limit(min(limit, 100))).all()
        return {"items": [{"id": row.id, "patient_id": row.patient_id, "facility_id": row.facility_id, "status": row.status, "created_at": row.created_at} for row in rows]}
    finally:
        session.close()


@app.post("/api/results")
def create_result(data: ResultInput, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        encounter_for_patient(session, data.encounter_id, x_facility_id)
        row = session.scalar(select(Result).where(Result.result_key == data.result_key))
        if row is None:
            row = Result(result_key=data.result_key, encounter_id=data.encounter_id, code=data.code, status=data.status, version=data.version, value_text=data.value_text, updated_at="2026-03-01T00:00:00Z")
            session.add(row)
        else:
            row.code = data.code
            row.status = data.status
            row.version = data.version
            row.value_text = data.value_text
        session.commit()
        return result_dict(row)
    finally:
        session.close()


@app.get("/api/results/{result_key}")
def get_result(result_key: str, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        row = session.scalar(select(Result).where(Result.result_key == result_key))
        if row is None:
            raise HTTPException(404, "Result not found")
        encounter_for_patient(session, row.encounter_id, x_facility_id)
        return result_dict(row)
    finally:
        session.close()


@app.get("/api/orders")
def orders(offset: int = 0, limit: int = 50, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        rows = session.scalars(select(MedicationOrder).join(Encounter, MedicationOrder.encounter_id == Encounter.id).where(Encounter.facility_id == x_facility_id).order_by(MedicationOrder.id).offset(offset).limit(min(limit, 100))).all()
        return {"items": [{"order_key": row.order_key, "encounter_id": row.encounter_id, "medication": row.medication, "dose": row.dose, "status": row.status, "updated_at": row.updated_at} for row in rows]}
    finally:
        session.close()


@app.post("/api/orders/{order_key}/status")
def update_order(order_key: str, data: OrderStatusInput, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        row = session.scalar(select(MedicationOrder).where(MedicationOrder.order_key == order_key))
        if row is None:
            raise HTTPException(404, "Order not found")
        encounter_for_patient(session, row.encounter_id, x_facility_id)
        row.status = data.status
        session.commit()
        return {"order_key": row.order_key, "status": row.status}
    finally:
        session.close()


from database import ClinicalEvent, MigrationState


class TrialStageInput(BaseModel):
    target_stage: str


@app.get("/api/migration/state")
def trial_migration_state():
    session = SessionLocal()
    try:
        row = session.get(MigrationState, 1)
        return {"stage": row.stage, "epoch": row.epoch, "result_checkpoint": row.result_checkpoint, "order_checkpoint": row.order_checkpoint}
    finally:
        session.close()


@app.post("/api/migration/stage")
def trial_stage(data: TrialStageInput):
    session = SessionLocal()
    try:
        row = session.get(MigrationState, 1)
        allowed = {"v1_only": {"dual_write"}, "dual_write": {"backfilling", "rolled_back"}, "backfilling": {"v2_read", "rolled_back"}, "v2_read": {"completed", "rolled_back"}}
        if data.target_stage not in allowed.get(row.stage, set()):
            raise HTTPException(409, "Invalid stage transition")
        row.stage = data.target_stage
        row.epoch += 1
        session.commit()
        return {"stage": row.stage, "epoch": row.epoch}
    finally:
        session.close()


@app.get("/api/v2/results/{result_key}")
def trial_versions(result_key: str, x_facility_id: str = Header(alias="X-Facility-ID")):
    session = SessionLocal()
    try:
        rows = session.scalars(select(ClinicalEvent).where(ClinicalEvent.aggregate_id == result_key).order_by(ClinicalEvent.version)).all()
        if not rows:
            raise HTTPException(404, "Result not found")
        return {"items": [{"event_id": row.event_id, "version": row.version} for row in rows]}
    finally:
        session.close()


@app.post("/api/migration/recover")
def trial_recover(x_facility_id: str = Header(alias="X-Facility-ID")):
    return {"audits_recovered": 0, "mpi_mappings_recovered": 0}
