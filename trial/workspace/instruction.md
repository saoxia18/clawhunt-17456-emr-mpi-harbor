# Harbor EMR: encounter records to versioned clinical events and MPI

You are maintaining an original multi-clinic EMR service modeled on a realistic hospital migration. Move the deliberately incomplete v1 encounter-centered application to online dual writes, deterministic backfill, versioned clinical events and a cross-facility master patient index. Work only in `environment/app`; never alter the independent tests or invent unexecuted results. Python 3.11, FastAPI, SQLAlchemy and SQLite are pinned. All patients and clinical values are synthetic; there are no external services or real credentials.

## Run and deterministic data

From `environment/`, install `requirements.lock` with `python -m pip install --require-hashes -r requirements.lock`. Start with `EMR_SEED_COUNT=100000 python -m uvicorn main:app --app-dir app --host 127.0.0.1 --port 8000`. `EMR_DB_URL` selects a SQLite database. Development verification uses a smaller seed. Startup creates `site-a` and `site-b`, patients `PAT-0000001` onward, encounters, results `RES-0000001` onward and orders `MED-0000001` onward. The result count equals `EMR_SEED_COUNT`; startup is idempotent. A migration row starts at stage `v1_only`, epoch `1` and both checkpoints `0`.

All clinical endpoints require `X-Facility-ID`. Unknown facilities, patients, encounters, results and cross-facility access return 404. Preserve the v1 endpoints `GET /api/encounters`, `POST /api/results`, `GET /api/results/{result_key}`, `GET /api/orders`, `POST /api/orders/{order_key}/status`, and `GET /api/patients/{id}`. Page limits may not exceed 100. Medication status is only `ordered -> dispensed | cancelled`; cancelled cannot become dispensed.

## Clinical writes and version invariants

`POST /api/results` accepts `event_id,result_key,encounter_id,code,status,version,value_text`. Status is `preliminary`, `final` or `corrected`; corrected requires version at least 2. `event_id` is globally idempotent. Fifty identical concurrent requests produce exactly one clinical event and one audit record. Replaying an older or equal result version never overwrites the latest v1 result. Newer versions update v1 and append an immutable v2 event. The pair `(event_type,aggregate_id,version)` is unique.

During `dual_write`, `backfilling`, `v2_read` and `completed`, writes go to v1 and v2. During `v1_only` and `rolled_back`, new writes go to v1 only; existing v2 events and audit history are never deleted. `GET /api/v2/results/{result_key}` returns every event version in ascending order. Event and audit payloads contain identifiers and clinical values only, never patient names, facility credentials, authorization headers or free-form identity data.

Optional `X-Migration-Epoch` fences migration-aware workers. A supplied stale epoch returns 409 and makes no changes. Legacy requests without the header remain supported. Optional `X-Crash-Point=after_event_before_audit` commits the clinical event but returns 503 before its audit record. `POST /api/migration/recover` fills only missing audits and resumes mapping/checkpoint work without duplicating events.

## Migration stages, backfill and cutover

`GET /api/migration/state` returns stage, epoch, checkpoints and counts. `POST /api/migration/stage` accepts `target_stage`. Allowed forward transitions are `v1_only -> dual_write -> backfilling -> v2_read -> completed`; `dual_write`, `backfilling` and `v2_read` may move to `rolled_back`. Every stage change increments epoch. Invalid transitions return 409.

`POST /api/migration/backfill` accepts optional `batch_size` (1–1000) and converts v1 results and medication orders to deterministic events `BACKFILL-RESULT-{id}-V{version}` and `BACKFILL-ORDER-{id}-V1`. It is safe to repeat and processes records after the checkpoints. `X-Crash-Point=after_batch_before_checkpoint` commits one batch and its audits but returns 503 without advancing the checkpoint. Recovery/retry inserts no duplicates and eventually advances both checkpoints to the seeded maxima. Backfill requires stage `backfilling` or later, except `rolled_back` returns 409.

`POST /api/migration/recover` is idempotent and returns counts for recovered audits and MPI mappings. `GET /api/migration/audit` returns append-only audit records ordered by ID. No migration operation may rewrite an existing event payload or audit entry.

## MPI merge and split

`POST /api/mpi/merge` accepts `event_id,source_patient_id,target_patient_id`. Patients must exist and differ; the target must be active. Merge is idempotent by `event_id`, creates an irreversible `merge` link, marks the source `merged`, and points `merged_into_id` at the target. Existing and future clinical events resolve to the target MPI identity. Historical encounters keep their original patient ID. `GET /api/mpi/patients/{id}` returns the source and current target IDs, status and links. Cross-facility source/target identity resolution is allowed only through this MPI endpoint, not the v1 patient API.

`X-Crash-Point=after_merge_before_event_map` commits the irreversible merge but returns 503 before existing events are remapped. `POST /api/migration/recover` completes that mapping. A duplicate merge returns the stable result without another link.

`POST /api/mpi/patients/{id}/split` accepts `event_id`. Splitting a merged source creates a new active patient with a new external reference and incremented identity version; it adds a `split` link but never deletes or reverses the original merge link. It returns 409 for an unmerged patient. `GET /api/mpi/links` exposes the immutable link history.

## Engineering and evidence

The independent verifier uses real HTTP, direct SQLite queries, 50-way concurrency and process restart; it never imports the reference solution. `solution/solve.sh` applies `solution/reference/` to a copy of the initial environment. `verify.sh` must work against initial and solved copies. Empty submission must fail. Mutation testing must cover event uniqueness, version ordering, MPI mapping, checkpoint recovery, epoch fencing, legacy behavior and verifier tampering. Include milestones, a dependency graph, one answer-free model trial, anti-cheat review and license provenance. Record actual commands and results after execution.
