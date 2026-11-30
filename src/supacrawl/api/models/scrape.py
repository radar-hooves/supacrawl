"""Request and response models for the POST /scrape endpoint."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

# Request


def _refuse_location(v: dict[str, Any] | None) -> dict[str, Any] | None:
    """Locale is fixed when the service is built, so a per-request one cannot be honoured."""
    if v:
        raise ValueError("location is not supported per request; set the service locale instead")
    return v


class ScrapeRequest(BaseModel):
    """Firecrawl v2-compatible scrape request body.

    Accepts camelCase field names (v2 protocol) and silently ignores
    fields that Supacrawl does not support.
    """

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
        extra="ignore",
    )

    url: str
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


class ScrapeMetadataResponse(BaseModel):
    """Metadata portion of the scrape response (camelCase output)."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
        serialize_by_alias=True,
    )

    title: str | None = None
    description: str | None = None
    source_url: str | None = Field(None, serialization_alias="sourceURL")
    url: str | None = None
    status_code: int | None = None
    language: str | None = None


class ScrapeDataResponse(BaseModel):
    """Data envelope for a single scrape result (camelCase output)."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
        serialize_by_alias=True,
    )

    markdown: str | None = None
    html: str | None = None
    raw_html: str | None = Field(None, serialization_alias="rawHtml")
    links: list[str] | None = None
    link_details: list[dict[str, Any]] | None = Field(None, serialization_alias="linkDetails")
    screenshot: str | None = None
    images: list[str] | None = None
    image_details: list[dict[str, Any]] | None = None
    pdf: str | None = None
    summary: str | None = None
    llm_extraction: dict[str, Any] | None = Field(
        None,
        serialization_alias="json",
        description="Structured data extracted by the LLM extraction pipeline.",
    )
    structured_data: dict[str, Any] | None = Field(
        None,
        serialization_alias="structuredData",
        description="Deterministic embedded structured data (JSON-LD, microdata, OpenGraph, __NEXT_DATA__).",
    )
    metadata: ScrapeMetadataResponse
    actions: dict[str, Any] | None = None
    branding: dict[str, Any] | None = None
    change_tracking: dict[str, Any] | None = None


class ScrapeResponse(BaseModel):
    """Top-level scrape response envelope."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
        serialize_by_alias=True,
    )

    success: bool
    data: ScrapeDataResponse | None = None
    error: str | None = None
    quality: dict[str, Any] | None = Field(
        None,
        description=(
            "Verdict, score, reasons and a concrete suggestion. Sits on the envelope rather than inside "
            "`data` so it survives a failure, where there is no data — a REST caller needs it most exactly "
            "then, to tell a scraper-side fault (verdict 'infrastructure') from a site-side one."
        ),
    )
