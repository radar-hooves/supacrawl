"""Request and response models for the batch scrape endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from supacrawl.api.models.scrape import _refuse_location

# Request


class BatchScrapeRequest(BaseModel):
    """Firecrawl v2-compatible batch scrape request body.

    Scrape options are flat at the top level (not nested), with an
    additional ``urls`` array.  Accepts camelCase field names (v2 protocol)
    and silently ignores unsupported fields.
    """

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
        extra="ignore",
    )

    urls: list[str]
    formats: list[str] | None = None
    only_main_content: bool | None = None
    wait_for: int | None = None
    timeout: int | None = None
    include_tags: list[str] | None = None
    exclude_tags: list[str] | None = None
    mobile: bool | None = None
    actions: list[Any] | None = None
    location: dict[str, Any] | None = None
    headers: dict[str, str] | None = None
    max_age: int | None = Field(None, alias="maxAge")
    proxy: str | bool | None = None
    store_in_cache: bool | None = Field(None, alias="storeInCache")
    content_mode: float | None = Field(None, ge=0.0, le=1.0)
    query: str | None = None
    http_first: bool | None = None
    expect: str | None = None

    @field_validator("location")
    @classmethod
    def _refuse_location(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return _refuse_location(v)


# Response


class BatchScrapeCreateResponse(BaseModel):
    """Response for POST /batch/scrape; returns the new job ID."""

    success: bool = True
    id: str


class BatchScrapeStatusResponse(BaseModel):
    """Response for GET /batch/scrape/{id}; includes paginated data."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
        serialize_by_alias=True,
    )

    status: str
    total: int = 0
    completed: int = 0
    data: list[dict[str, Any]] = Field(default_factory=list)
    next: str | None = None
    error: str | None = None
