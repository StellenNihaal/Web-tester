from typing import Any, List, Optional

from pydantic import BaseModel


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: List[Any] = []


class ErrorResponse(BaseModel):
    error: ErrorDetail


class HealthResponse(BaseModel):
    status: str
    app_name: str
    environment: str
    database: str
    components: Optional[dict[str, str]] = None
    error: Optional[str] = None
