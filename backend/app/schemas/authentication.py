from datetime import datetime
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field


class FrontendFormCredentials(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)
    username_selector: str = Field(
        default='input[name="email"], input[name="username"], input[type="email"]'
    )
    password_selector: str = Field(default='input[type="password"]')
    submit_selector: str = Field(
        default='button[type="submit"], input[type="submit"]'
    )
    success_url_pattern: Optional[str] = None
    success_selector: Optional[str] = None


class FrontendAuthProfileCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    login_url: str = Field(..., min_length=1, max_length=512)
    instructions: Optional[str] = None
    credentials: FrontendFormCredentials


class BearerCredentials(BaseModel):
    auth_type: Literal["bearer"] = "bearer"
    token: str = Field(..., min_length=1)
    prefix: str = "Bearer"


class BasicCredentials(BaseModel):
    auth_type: Literal["basic"] = "basic"
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class ApiKeyCredentials(BaseModel):
    auth_type: Literal["api_key"] = "api_key"
    key_name: str = Field(default="X-API-Key", min_length=1)
    api_key: str = Field(..., min_length=1)
    location: Literal["header", "query"] = "header"


class OAuth2Credentials(BaseModel):
    auth_type: Literal["oauth2"] = "oauth2"
    token_url: str = Field(..., min_length=1, max_length=512)
    client_id: str = Field(..., min_length=1)
    client_secret: str = Field(..., min_length=1)
    grant_type: Literal["client_credentials", "password"] = "client_credentials"
    scope: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None


class CookieCredentials(BaseModel):
    auth_type: Literal["cookie"] = "cookie"
    cookies: dict[str, str] = Field(..., min_length=1)


class CustomHeadersCredentials(BaseModel):
    auth_type: Literal["custom_headers"] = "custom_headers"
    headers: dict[str, str] = Field(..., min_length=1)


BackendCredentialsUnion = Union[
    BearerCredentials,
    BasicCredentials,
    ApiKeyCredentials,
    OAuth2Credentials,
    CookieCredentials,
    CustomHeadersCredentials,
]


class BackendAuthProfileCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    instructions: Optional[str] = None
    credentials: BackendCredentialsUnion = Field(..., discriminator="auth_type")


class AuthProfileUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    login_url: Optional[str] = Field(default=None, max_length=512)
    instructions: Optional[str] = None
    is_active: Optional[bool] = None
    credentials: Optional[dict[str, Any]] = None


class AuthProfileResponse(BaseModel):
    id: int
    project_id: int
    name: str
    module_type: str
    auth_type: str
    login_url: Optional[str] = None
    instructions: Optional[str] = None
    masked_credentials: dict[str, Any]
    has_storage_state: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime


class AuthTestRequest(BaseModel):
    test_url: Optional[str] = Field(default=None, max_length=512)


class AuthTestResponse(BaseModel):
    profile_id: int
    module_type: str
    auth_type: str
    success: bool
    message: str
    status_code: Optional[int] = None
    has_storage_state: bool = False
