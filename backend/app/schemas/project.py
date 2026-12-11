from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    base_url: str = Field(..., min_length=1, max_length=512)
    api_base_url: Optional[str] = Field(default=None, max_length=512)
    swagger_url: Optional[str] = Field(default=None, max_length=512)
    allowed_domains: Optional[list[str]] = None
    environment_type: Literal["staging", "qa", "sandbox", "production"] = "staging"


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    base_url: Optional[str] = Field(default=None, min_length=1, max_length=512)
    api_base_url: Optional[str] = Field(default=None, max_length=512)
    swagger_url: Optional[str] = Field(default=None, max_length=512)
    allowed_domains: Optional[list[str]] = None
    environment_type: Optional[Literal["staging", "qa", "sandbox", "production"]] = None


class ProjectResponse(BaseModel):
    id: int
    owner_id: int
    name: str
    base_url: str
    api_base_url: Optional[str] = None
    swagger_url: Optional[str] = None
    allowed_domains: list[str]
    environment_type: str
    target_verified: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
