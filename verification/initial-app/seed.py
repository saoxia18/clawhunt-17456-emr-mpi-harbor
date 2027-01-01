from sqlalchemy import func, select

from database import Encounter, Facility, MedicationOrder, MigrationState, Patient, Result, SeedMarker


def seed_database(session, count):
    if session.get(SeedMarker, 1) is not None:
        return
    if count < 8:
        raise ValueError("EMR_SEED_COUNT must be at least 8")
    if session.get(MigrationState, 1) is None:
        session.add(MigrationState(id=1, updated_at="2026-01-01T00:00:00Z"))
    for facility_id, name in (("site-a", "Synthetic North Clinic"), ("site-b", "Synthetic East Clinic")):
        if session.get(Facility, facility_id) is None:
            session.add(Facility(id=facility_id, name=name))
    patient_count = max(8, count // 1000)
    encounter_count = max(8, count // 100)
    order_count = max(4, count // 1000)
    patients = []
    for number in range(1, patient_count + 1):
        patients.append(Patient(id=number, facility_id="site-a" if number % 2 else "site-b", external_ref=f"PAT-{number:07d}", display_name=f"Synthetic Patient {number:07d}", status="active", identity_version=1))
    session.add_all(patients)
    session.flush()
    encounters = []
    for number in range(1, encounter_count + 1):
        patient = patients[(number - 1) % len(patients)]
        encounters.append(Encounter(id=number, patient_id=patient.id, facility_id=patient.facility_id, status="open" if number % 5 else "closed", created_at=f"2026-01-{1 + number % 28:02d}T08:00:00Z"))
    session.add_all(encounters)
    session.flush()
    codes = ("A1C", "CRP", "HGB", "K", "NA")
    batch = []
    for number in range(1, count + 1):
        encounter = encounters[(number - 1) % len(encounters)]
        batch.append({"id": number, "result_key": f"RES-{number:07d}", "encounter_id": encounter.id, "code": codes[number % len(codes)], "status": "corrected" if number % 11 == 0 else "final", "version": 2 if number % 11 == 0 else 1, "value_text": f"{3 + number % 170 / 10:.1f}", "updated_at": f"2026-02-{1 + number % 28:02d}T09:00:00Z"})
        if len(batch) == 5000:
            session.execute(Result.__table__.insert(), batch)
            batch = []
    if batch:
        session.execute(Result.__table__.insert(), batch)
    orders = []
    for number in range(1, order_count + 1):
        encounter = encounters[(number - 1) % len(encounters)]
        orders.append(MedicationOrder(id=number, order_key=f"MED-{number:07d}", encounter_id=encounter.id, medication=f"Synthetic Medication {number % 17}", dose=f"{1 + number % 4} mg", status="ordered", updated_at="2026-02-01T10:00:00Z"))
    session.add_all(orders)
    session.add(SeedMarker(id=1, result_count=count))
    session.commit()


def counts(session):
    return {"patients": session.scalar(select(func.count(Patient.id))), "encounters": session.scalar(select(func.count(Encounter.id))), "results": session.scalar(select(func.count(Result.id))), "medication_orders": session.scalar(select(func.count(MedicationOrder.id)))}
