"""The two faults the one-settings-model fold (#201) fixes."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from supacrawl.cli import app
from supacrawl.services.browser import BrowserManager


class _Stop(Exception):
    pass


def _capture(monkeypatch, module: str, name: str) -> dict:
    seen: dict = {}

    class Stub:
        def __init__(self, *args, **kwargs):
            seen.update(kwargs)
            raise _Stop

    monkeypatch.setattr(f"{module}.{name}", Stub)
    return seen


def test_scrape_honours_cache_dir_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SUPACRAWL_CACHE_DIR", str(tmp_path))
    seen = _capture(monkeypatch, "supacrawl.services.scrape", "ScrapeService")
    CliRunner().invoke(app, ["scrape", "https://example.test", "--max-age", "60"])
    assert str(seen["cache_dir"]) == str(tmp_path)


def test_crawl_honours_cache_dir_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SUPACRAWL_CACHE_DIR", str(tmp_path))
    seen: dict = {}

    class Stub:
        def __init__(self, *args, **kwargs):
            pass

        async def crawl(self, **kwargs):
            seen.update(kwargs)
            raise _Stop
            yield

    monkeypatch.setattr("supacrawl.services.crawl.CrawlService", Stub)
    CliRunner().invoke(
        app, ["crawl", "https://example.test", "-o", str(tmp_path / "out"), "--format", "changeTracking"]
    )
    assert str(seen["cache_dir"]) == str(tmp_path)


def test_health_reports_what_the_services_run_on(monkeypatch, tmp_path):
    pytest.importorskip("mcp_common")
    from supacrawl.mcp.tools.health import _get_browser_config

    store = tmp_path / "config.toml"
    store.write_text('timeout = 5000\nlocale = "de-DE"\n')
    monkeypatch.setenv("SUPACRAWL_CONFIG_PATH", str(store))
    for key in ("SUPACRAWL_TIMEOUT", "SUPACRAWL_LOCALE"):
        monkeypatch.delenv(key, raising=False)
    report = _get_browser_config()
    assert report["timeout_ms"] == BrowserManager().timeout_ms == 5000
    assert report["locale"] == "de-DE"
