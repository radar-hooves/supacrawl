"""Unit tests for the live search health probe (#156, #161).

``_get_search_config`` only ever checked that a provider was *configured*
(``is_available()``), never that a search actually returns results — the
exact gap that let SearXNG's multi-word query bug report "healthy" while
every real search came back empty. The probe now judges a real multi-word
query against a result-count FLOOR, so a token single result no longer
passes for "healthy" (the #161 defect: ``result_count: 1`` read healthy
while every real query returned zero). These tests cover the probe helper
and its effect on ``supacrawl_health``'s reported status.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from supacrawl.mcp.tools import health as health_module
from supacrawl.mcp.tools.health import _SEARCH_PROBE_MIN_RESULTS, _run_search_health_probe, supacrawl_health
from tests.helpers import patch_health_settings

pytestmark = pytest.mark.mcp


# A count that clears the floor, so "healthy" fixtures don't hard-code a number
# that a future floor change would silently invalidate.
_ABOVE_FLOOR = _SEARCH_PROBE_MIN_RESULTS + 2


def _settings_kwargs(**overrides):
    base = {"search_providers": None, "search_provider": "brave", "search_rate_limit": None}
    base.update(overrides)
    return base


def _make_search_service(
    *, success: bool, data: list, error: str | None = None, provider_fallback: bool = False
) -> MagicMock:
    """A search_service double whose .search() resolves to a canned SearchResult."""
    svc = MagicMock(spec=["search"])
    # provider/provider_fallback are real values, not bare MagicMocks: the probe
    # reads them for its own provenance and a truthy mock would fake a fallback.
    svc.search = AsyncMock(
        return_value=MagicMock(
            success=success, data=data, error=error, provider="brave", provider_fallback=provider_fallback
        )
    )
    return svc


class TestRunSearchHealthProbe:
    """Tests for _run_search_health_probe() in isolation."""

    @pytest.mark.asyncio
    async def test_returns_none_without_search_service(self) -> None:
        assert await _run_search_health_probe(None) is None

    @pytest.mark.asyncio
    async def test_returns_none_when_service_has_no_search_method(self) -> None:
        assert await _run_search_health_probe(MagicMock(spec=[])) is None

    @pytest.mark.asyncio
    async def test_ok_true_when_probe_clears_the_floor(self) -> None:
        svc = _make_search_service(success=True, data=[MagicMock() for _ in range(_ABOVE_FLOOR)])

        probe = await _run_search_health_probe(svc)
        assert probe is not None

        assert probe["ok"] is True
        assert probe["result_count"] == _ABOVE_FLOOR
        assert probe["min_results"] == _SEARCH_PROBE_MIN_RESULTS
        svc.search.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_ok_false_when_below_floor(self) -> None:
        """The #161 defect: a single scraped result read "healthy" while real
        multi-word queries returned zero. A success with too few results is not
        a healthy backend."""
        svc = _make_search_service(success=True, data=[MagicMock()])

        probe = await _run_search_health_probe(svc)
        assert probe is not None

        assert probe["ok"] is False, "one result cleared the health bar — the exact #161 lie"
        assert probe["result_count"] == 1
        assert probe["min_results"] == _SEARCH_PROBE_MIN_RESULTS

    @pytest.mark.asyncio
    async def test_ok_false_when_probe_returns_empty_results(self) -> None:
        """The regression #156 exists to catch: success=True but zero results."""
        svc = _make_search_service(success=True, data=[])

        probe = await _run_search_health_probe(svc)
        assert probe is not None

        assert probe["ok"] is False
        assert probe["result_count"] == 0

    @pytest.mark.asyncio
    async def test_ok_false_when_search_reports_failure(self) -> None:
        svc = _make_search_service(success=False, data=[], error="No usable search provider.")

        probe = await _run_search_health_probe(svc)
        assert probe is not None

        assert probe["ok"] is False
        assert probe["error"] == "No usable search provider."

    @pytest.mark.asyncio
    async def test_ok_false_when_search_raises(self) -> None:
        svc = MagicMock(spec=["search"])
        svc.search = AsyncMock(side_effect=RuntimeError("upstream exploded"))

        probe = await _run_search_health_probe(svc)

        assert probe == {
            "probed": True,
            "ok": False,
            "result_count": 0,
            "min_results": _SEARCH_PROBE_MIN_RESULTS,
            "query": health_module._SEARCH_PROBE_QUERY,
            "error": "upstream exploded",
        }

    @pytest.mark.asyncio
    async def test_times_out_instead_of_hanging(self) -> None:
        import asyncio

        async def _hang(*_args, **_kwargs):
            await asyncio.sleep(10)

        svc = MagicMock(spec=["search"])
        svc.search = AsyncMock(side_effect=_hang)

        with patch.object(health_module, "_SEARCH_PROBE_TIMEOUT_S", 0.01):
            probe = await _run_search_health_probe(svc)

        assert probe is not None
        assert probe["ok"] is False
        assert probe["probed"] is True


class TestSupacrawlHealthLiveProbeIntegration:
    """Tests for how the probe folds into supacrawl_health()'s overall status."""

    def _api_client(self, search_service: MagicMock) -> MagicMock:
        client = MagicMock()
        client.get_service_status.return_value = {
            "browser": True,
            "scrape": True,
            "crawl": True,
            "map": True,
            "search": True,
        }
        client.search_service = search_service
        return client

    @pytest.mark.asyncio
    async def test_default_runs_probe_and_downgrades_on_empty_results(self) -> None:
        svc = _make_search_service(success=True, data=[])
        client = self._api_client(svc)

        with patch_health_settings(**_settings_kwargs()), patch.dict("os.environ", {"BRAVE_API_KEY": "k"}):
            result = await supacrawl_health(client)

        svc.search.assert_awaited_once()
        assert result["status"] == "degraded"
        assert result["components"]["search"]["status"] == "degraded"
        assert result["components"]["search"]["live_probe"]["ok"] is False
        assert "Live search probe" in result["components"]["search"]["warning"]

    @pytest.mark.asyncio
    async def test_healthy_when_probe_clears_the_floor(self) -> None:
        svc = _make_search_service(success=True, data=[MagicMock() for _ in range(_ABOVE_FLOOR)])
        client = self._api_client(svc)

        with patch_health_settings(**_settings_kwargs()), patch.dict("os.environ", {"BRAVE_API_KEY": "k"}):
            result = await supacrawl_health(client)

        assert result["status"] == "healthy"
        assert result["components"]["search"]["live_probe"]["ok"] is True

    @pytest.mark.asyncio
    async def test_below_floor_result_downgrades_top_line(self) -> None:
        """A single result is worse than none: it looks like success. The old
        `> 0` bar passed it; the floor must drive the top line to degraded."""
        svc = _make_search_service(success=True, data=[MagicMock()])
        client = self._api_client(svc)

        with patch_health_settings(**_settings_kwargs()), patch.dict("os.environ", {"BRAVE_API_KEY": "k"}):
            result = await supacrawl_health(client)

        assert result["status"] == "degraded"
        assert result["components"]["search"]["live_probe"]["ok"] is False
        assert result["components"]["search"]["live_probe"]["result_count"] == 1
        assert "below the healthy floor" in result["components"]["search"]["warning"]

    @pytest.mark.asyncio
    async def test_verify_search_false_skips_the_live_call(self) -> None:
        svc = _make_search_service(success=True, data=[])
        client = self._api_client(svc)

        with patch_health_settings(**_settings_kwargs()), patch.dict("os.environ", {"BRAVE_API_KEY": "k"}):
            result = await supacrawl_health(client, verify_search=False)

        svc.search.assert_not_awaited()
        assert "live_probe" not in result["components"]["search"]
        assert result["status"] == "healthy"
