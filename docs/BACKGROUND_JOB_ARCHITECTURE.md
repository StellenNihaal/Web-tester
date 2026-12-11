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

## 2. Windows & Docker Worker Notes
- **Celery Configuration (`celery_app.py`)**: `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`, `worker_max_memory_per_child=524288` KB, `task_time_limit=600` s.
- **Local Windows Redis 3.x**: Celery must be launched with `--without-mingle --without-gossip --without-heartbeat` to avoid `ResponseError` on Kombu's Lua scripts; Docker Compose uses `redis:7-alpine`.
