from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class FrontendDiscoverRequest(BaseModel):
    start_url: Optional[str] = Field(default=None, max_length=512)
    max_depth: int = Field(default=2, ge=0, le=5)
    max_pages: int = Field(default=20, ge=1, le=200)
    timeout_ms: int = Field(default=15000, ge=1000, le=60000)
    browser: Literal["chromium"] = "chromium"
    viewport_width: int = Field(default=1280, ge=320, le=3840)
    viewport_height: int = Field(default=720, ge=240, le=2160)


class DiscoveredPageResponse(BaseModel):
    id: int
    project_id: int
    url: str
    route_path: str
    title: Optional[str] = None
    requires_auth: bool
    http_status: Optional[int] = None
    interactive_elements: dict[str, Any]
    navigation_links: list[str]
    discovered_at: datetime

    model_config = {"from_attributes": True}


class FrontendDiscoverResponse(BaseModel):
    project_id: int
    pages_discovered: int
    pages: list[DiscoveredPageResponse]
