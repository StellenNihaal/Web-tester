from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class EnvironmentWrite(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    base_url: str = Field(..., min_length=1, max_length=512)
    api_base_url: Optional[str] = Field(default=None, max_length=512)
    swagger_url: Optional[str] = Field(default=None, max_length=512)
    allowed_domains: Optional[list[str]] = None  # empty: the hosts of the addresses
    environment_type: Literal["staging", "qa", "sandbox", "production"]

    @field_validator("name")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Give the environment a name.")
        return value.strip()


class EnvironmentResponse(BaseModel):
    id: Optional[int]  # null for the default one: its addresses are those of the project
    name: str
    is_default: bool
    base_url: str
    api_base_url: Optional[str] = None
    swagger_url: Optional[str] = None
    allowed_domains: list[str]
    environment_type: str
    # How the browser logs in; "live": by hand in the live browser, so no password is saved. Never the login itself.
    login: Optional[Literal["password", "live"]] = None
