from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel


class BackgroundJobResponse(BaseModel):
    id: int
    project_id: int
    user_id: int
    job_type: str
    status: str
    progress_percent: int
    current_step: Optional[str] = None
    celery_task_id: Optional[str] = None
    result_reference: Optional[dict[str, Any]] = None
    error_details: Optional[str] = None
    # The tests a run job runs (empty for other jobs), so they show as "Running".
    test_case_ids: list[int] = []
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class BackgroundJobResultResponse(BaseModel):
    job: BackgroundJobResponse
    data: Any
