from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field

# Kept to a plain pattern: pydantic's EmailStr needs an extra package and rejects some test domains.
Device = Literal["full_hd", "laptop", "hd", "tablet", "phone"]
_EMAIL_PATTERN = r"^[^@\s\x00-\x1f<>\"']+@[^@\s\x00-\x1f<>\"']+\.[^@\s\x00-\x1f<>\"']+$"
SignupEmail = Annotated[
    Optional[Annotated[str, Field(max_length=254, pattern=_EMAIL_PATTERN)]],
    BeforeValidator(lambda v: (v.strip() or None) if isinstance(v, str) else v),
]


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    base_url: str = Field(..., min_length=1, max_length=512)
    api_base_url: Optional[str] = Field(default=None, max_length=512)
    swagger_url: Optional[str] = Field(default=None, max_length=512)
    allowed_domains: Optional[list[str]] = None
    environment_type: Literal["staging", "qa", "sandbox", "production"] = "staging"
    signup_email: SignupEmail = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    base_url: Optional[str] = Field(default=None, min_length=1, max_length=512)
    api_base_url: Optional[str] = Field(default=None, max_length=512)
    swagger_url: Optional[str] = Field(default=None, max_length=512)
    allowed_domains: Optional[list[str]] = None
    environment_type: Optional[Literal["staging", "qa", "sandbox", "production"]] = None
    signup_email: SignupEmail = None
    auto_run_new_tests: Optional[bool] = None
    extra_instructions: Optional[str] = Field(default=None, max_length=4000)  # null or empty clears them
    login_once_per_run: Optional[bool] = None
    device: Optional[Device] = None
    environment_name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    ai_model: Optional[str] = Field(default=None, max_length=150)  # an id of GET /ai/models; null: automatic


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
    signup_email: Optional[str] = None
    auto_run_new_tests: bool = False
    extra_instructions: Optional[str] = None
    login_once_per_run: bool = True
    device: str = "full_hd"
    environment_name: str = "default"
    ai_model: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
