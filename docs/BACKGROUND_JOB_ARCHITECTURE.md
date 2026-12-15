# Background Job Architecture (`docs/BACKGROUND_JOB_ARCHITECTURE.md`)

## 1. Persistent Async Execution Model

Long-running operations (website crawling, AI test generation, and frontend/backend test execution) run outside HTTP request lifecycles using **MySQL (`BackgroundJob`) + Redis + Celery** (`backend/app/api/jobs.py`, `backend/app/workers/jobs_worker.py`, `frontend/dashboard/src/context/BackgroundJobsContext.tsx`).

```mermaid
sequenceDiagram
    participant UI as React (BackgroundJobsContext)
    participant API as FastAPI (/api/v1/.../jobs)
    participant DB as MySQL (background_jobs)
    participant Redis as Redis Broker
    participant Worker as Celery Worker (jobs_worker.py)

    UI->>API: POST /jobs/crawl (or generate / execute)
    API->>DB: Insert BackgroundJob (status='queued', idempotency_key)
    API->>Redis: Enqueue Celery task (delay)
    API-->>UI: Return BackgroundJob (job_id) immediately
    Note over UI: User can navigate or refresh browser
    Worker->>DB: _mark_job_started (skip if completed/cancelled)
    Worker->>DB: _update_job_progress (monotonic 0-99%)
    Worker->>DB: _mark_job_completed / _mark_job_failed
    UI->>API: Poll GET /api/v1/jobs/active
    API-->>UI: Live status & result_reference
```

---

## 2. Capability Plan Jobs: Case Mapping

`CapabilityExecutionDispatcher` queues one job per capability. Scenarios are tied to `TestCase` rows by ID, never by list position or database order (`backend/app/testing_library/case_mapping.py`).

- **Primary key**: `test_case_db_id`. The row's persisted `functional_case_id`, `capability_id` and `plan_id` must agree with the plan. Client-supplied values are only compared with the row.
- **Isolation**: `approved_test_case_db_ids` are assigned to a capability only if the row belongs to it. A row can be claimed once per plan.
- **Unlabelled rows**: `TestGeneratorService` rows have no capability or plan label. Only `api_testing` (backend) and `form_testing` (frontend) accept them.
- **All or nothing**: a missing, duplicate or mismatched mapping, or an unapproved case, rejects the plan before any capability job is queued (`CASE_MAPPING_MISSING`, `_DUPLICATE`, `_MISMATCH`).
- **Payload**: `test_case_ids` (plan order), `case_mapping` (`{test_case_db_id: functional_case_id}`) and `functional_cases`. The worker checks all three against current rows before executing.
- **Duplicate execution**: dispatch serializes duplicate checks with a lock on the project row. The worker atomically moves a job from `queued` to `running`, so a redelivered message is skipped. If the worker died, `reconcile_stale_jobs()` later marks the job failed.
- **Auto Signup** is not mapped here; it is delegated to `AutoSignupBatchService`.

---

## 3. Windows & Docker Worker Notes
- **Celery Configuration (`celery_app.py`)**: `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`, `worker_max_memory_per_child=524288` KB, `task_time_limit=600` s.
- **Local Windows Redis 3.x**: Celery must be launched with `--without-mingle --without-gossip --without-heartbeat` to avoid `ResponseError` on Kombu's Lua scripts; Docker Compose uses `redis:7-alpine`.
