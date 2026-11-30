"""Native supacrawl endpoints (health, diagnose, summary, config, metrics)."""

from __future__ import annotations

import time
from datetime import UTC
from importlib.metadata import version
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from supacrawl.api.auth import get_api_key
from supacrawl.api.dependencies import get_services
from supacrawl.services.registry import SupacrawlServices

router = APIRouter(prefix="/supacrawl", tags=["supacrawl"])

# Captured at import time; close enough to app start for uptime tracking.
_START_TIME = time.monotonic()


# --- Request / response models -------------------------------------------


class DiagnoseRequest(BaseModel):
    """Body for POST /supacrawl/diagnose."""

    url: str


class SummaryRequest(BaseModel):
    """Body for POST /supacrawl/summary."""

    url: str
    max_length: int | None = Field(default=None, alias="maxLength", ge=1)
    focus: str | None = None

    model_config = {"populate_by_name": True}


# --- Endpoints ------------------------------------------------------------


@router.get("/health")
async def health(services: SupacrawlServices = Depends(get_services)) -> JSONResponse:
    """Report whether the services this process runs on are up. No auth required.

    A service that is missing, or a shared browser that launched and then died,
    answers 503 with ``status: "degraded"``. A browser not yet launched is
    healthy: the engine starts on the first scrape.
    """
    service_status = services.get_service_status()
    browser = services.browser_manager
    browser_alive = browser is None or not getattr(browser, "has_launched", True) or browser.is_alive
    healthy = all(service_status.values()) and browser_alive
    body = {
        "success": healthy,
        "version": version("supacrawl"),
        "status": "healthy" if healthy else "degraded",
        "uptime_seconds": round(time.monotonic() - _START_TIME),
        "services": service_status,
        "browser_alive": browser_alive,
    }
    return JSONResponse(body, status_code=200 if healthy else 503)


@router.get("/config")
async def config_effective(
    _api_key: str | None = Depends(get_api_key),
) -> dict[str, Any]:
    """Return the effective non-secret config and a secrets presence map.

    The ``config`` object mirrors ``supacrawl config get --json``: the resolved
    effective values (default < stored TOML < environment). The ``secrets``
    object reports only *whether* each credential is configured — never its
    value — so a GUI can show "configured" / "not set" indicators safely.
    """
    from supacrawl.config import SupacrawlConfig, SupacrawlSecrets, get_settings

    config_dump = get_settings().model_dump(mode="json", include=set(SupacrawlConfig.model_fields))
    return {
        "config": config_dump,
        "secrets": SupacrawlSecrets.from_env().configured(),
    }


@router.get("/metrics/summary")
async def metrics_summary(
    days: int = Query(default=7, ge=1, description="Summarise only events from the last N days."),
    _api_key: str | None = Depends(get_api_key),
) -> dict[str, Any]:
    """Return a headline telemetry rollup for the last ``days`` days.

    Aggregates the local ``events.jsonl`` into scrape/search counts, success
    and escalation rates, verdict mix, and the top domains. A separate GUI
    plane can consume this endpoint without touching the raw JSONL.
    """
    from datetime import datetime, timedelta

    from supacrawl.telemetry import MetricsReader

    since = datetime.now(UTC) - timedelta(days=days)
    return MetricsReader().summary(since=since)


@router.post("/diagnose")
async def diagnose(
    req: DiagnoseRequest,
    services: SupacrawlServices = Depends(get_services),
    _api_key: str | None = Depends(get_api_key),
) -> dict[str, Any]:
    """Run pre-scrape diagnostics on a URL."""
    from supacrawl.services.diagnose import supacrawl_diagnose

    return await supacrawl_diagnose(api_client=services, url=req.url)


@router.post("/summary")
async def summary(
    req: SummaryRequest,
    services: SupacrawlServices = Depends(get_services),
    _api_key: str | None = Depends(get_api_key),
) -> dict[str, Any]:
    """Scrape a URL and return a word-bounded summary from the configured LLM."""
    from supacrawl.services.summary import supacrawl_summary

    return await supacrawl_summary(
        api_client=services,
        url=req.url,
        max_length=req.max_length,
        focus=req.focus,
    )
