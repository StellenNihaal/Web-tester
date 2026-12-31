from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator


class FrontendDiscoverRequest(BaseModel):
    start_url: Optional[str] = Field(default=None, max_length=512)
    max_depth: int = Field(default=2, ge=0, le=5)
    max_pages: int = Field(default=20, ge=1, le=200)
    timeout_ms: int = Field(default=15000, ge=1000, le=60000)
    # Crawl until no new kind of page is left; the three limits above are then ignored.
    auto_limits: bool = False
    browser: Literal["chromium"] = "chromium"
    viewport_width: Optional[int] = Field(default=None, ge=320, le=3840)  # the device of the project
    viewport_height: Optional[int] = Field(default=None, ge=240, le=2160)
    # auto: sign in first (saved login, or one new test account) and crawl public and signed-in pages.
    auth_mode: Literal["none", "auto"] = "none"
    auth_profile_id: Optional[int] = Field(default=None, ge=1)
    confirm_production_signup: bool = False
    generate_tests: bool = False
    # Continue with an SEO check of the found pages; suggest_texts as in SeoCheckRequest.
    check_seo: bool = False
    suggest_texts: bool = False
    live_view: bool = False  # keep a small picture of the page the crawler is on


    @model_validator(mode="after")
    def _profile_means_sign_in(self) -> "FrontendDiscoverRequest":
        if self.auth_profile_id is not None:
            self.auth_mode = "auto"
        return self


class CrawlBatchResponse(BaseModel):
    id: int
    number: int
    start_url: str
    page_count: int
    test_case_count: int
    page_categories: dict[str, int]  # category -> number of pages
    created_at: datetime


class DiscoveredPageResponse(BaseModel):
    id: int
    project_id: int
    crawl_batch_id: Optional[int] = None
    url: str
    route_path: str
    title: Optional[str] = None
    category: str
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
