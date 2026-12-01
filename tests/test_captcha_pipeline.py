"""CAPTCHA solving is configured like every other option and its page goes through the one pipeline."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from supacrawl.models import QualityVerdict, ScrapeOptions
from supacrawl.services.scrape import ScrapeService
from tests.test_escalation import _CAPTCHA_HTML, _GOOD_HTML, _patch_ladder

pytestmark = pytest.mark.asyncio


async def test_solve_captcha_option_follows_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUPACRAWL_SOLVE_CAPTCHA", raising=False)
    assert ScrapeOptions().solve_captcha is False
    monkeypatch.setenv("SUPACRAWL_SOLVE_CAPTCHA", "1")
    assert ScrapeOptions().solve_captcha is True
    assert ScrapeOptions(solve_captcha=False).solve_captcha is False


async def _scrape_solved(monkeypatch: pytest.MonkeyPatch, **option_overrides: object):
    _patch_ladder(monkeypatch, lambda *_: (_CAPTCHA_HTML, 200))
    telemetry = MagicMock()
    service = ScrapeService(telemetry=telemetry)
    solver = AsyncMock(return_value=_GOOD_HTML)
    monkeypatch.setattr(service, "_scrape_with_captcha_solving", solver)
    options = ScrapeOptions(
        formats=["markdown", "rawHtml"], http_first=False, escalate=False, solve_captcha=True, **option_overrides
    )
    return await service.scrape("https://x.example", options), telemetry, solver


async def test_solved_page_gets_quality_formats_and_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    result, telemetry, solver = await _scrape_solved(monkeypatch)

    solver.assert_awaited_once()
    assert result.success is True
    assert result.quality is not None
    assert result.quality.verdict is QualityVerdict.OK
    assert result.data.raw_html == _GOOD_HTML
    assert "word199" in result.data.markdown
    telemetry.record_scrape.assert_called_once()


async def test_blocked_page_scripts_skip_solving(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPACRAWL_BLOCK_PAGE_SCRIPTS", "1")
    result, _, solver = await _scrape_solved(monkeypatch)

    solver.assert_not_awaited()
    assert result.quality is not None
    assert result.quality.verdict is QualityVerdict.CAPTCHA
