from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class OpenAPIDiscoveryRequest(BaseModel):
    swagger_url: Optional[str] = Field(default=None, max_length=512)
    spec_content: Optional[str] = None


class PostmanDiscoveryRequest(BaseModel):
    collection_json: dict[str, Any]


class BrowserNetworkDiscoveryRequest(BaseModel):
    start_url: Optional[str] = Field(default=None, max_length=512)
    max_depth: int = Field(default=1, ge=0, le=3)
    max_pages: int = Field(default=10, ge=1, le=50)
    timeout_ms: int = Field(default=15000, ge=1000, le=60000)


class ManualEndpointItem(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
    path: str = Field(..., min_length=1, max_length=512)
    full_url: Optional[str] = Field(default=None, max_length=1024)
    summary: Optional[str] = Field(default=None, max_length=255)
    auth_required: bool = False
    request_schema: Optional[dict[str, Any]] = None
    response_schema: Optional[dict[str, Any]] = None
    headers_template: Optional[dict[str, Any]] = None


class ManualEndpointsRequest(BaseModel):
    endpoints: list[ManualEndpointItem] = Field(..., min_length=1)


class DiscoveredEndpointResponse(BaseModel):
    id: int
    project_id: int
    source: str
    method: str
    path: str
    full_url: str
    summary: Optional[str] = None
    auth_required: bool
    is_destructive: bool
    request_schema: Optional[dict[str, Any]] = None
    response_schema: Optional[dict[str, Any]] = None
    headers_template: Optional[dict[str, Any]] = None
    discovered_at: datetime

    model_config = {"from_attributes": True}


class ApiDiscoveryResponse(BaseModel):
    project_id: int
    source: str
    endpoints_discovered: int
    endpoints: list[DiscoveredEndpointResponse]
