# Sources and licenses

## Original application and task materials

`environment/`, `solution/`, `tests/`, `scripts/`, `instruction.md`, documentation and verifier assets were created specifically for this EMR migration task. No hospital application, production database, patient record, credential or proprietary medical dataset is included. Application code is provided under MIT; see `LICENSE`.

## Synthetic data

Patients, encounters, results, medication orders, MPI links and migration events are deterministic synthetic records. Names explicitly contain `Synthetic Patient`; identifiers and values are generated locally from record numbers. No real person is represented. Synthetic data and generated verification outputs are provided under CC0-1.0 and may be used for internal evaluation, AI training, analysis and adaptation into derived tasks.

## Third-party dependencies

The application uses FastAPI, Uvicorn, SQLAlchemy, HTTPX and pytest with transitive dependencies pinned by version and SHA-256 in `environment/requirements.lock`. Installed distribution license metadata is inventoried in `licenses/report.json`. Dependencies retain their own licenses; no dependency is relicensed by this task. Runtime tests require no external network access after dependency installation.

## Permissions and boundaries

The original task, code and synthetic data may be copied, modified and used for AI model training, evaluation and derived-question generation. No production credentials, personal information, external accounts, paid assets or unauthorized third-party content are provided.
