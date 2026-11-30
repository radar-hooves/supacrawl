"""The two faults the one-settings-model fold (#201) fixes."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from supacrawl.cli import app
from supacrawl.config import get_settings
from supacrawl.services.browser import BrowserManager
from supacrawl.services.search.service import SearchService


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


def _store_with_timeout_and_locale(monkeypatch, tmp_path):
    store = tmp_path / "config.toml"
    store.write_text('timeout = 5000\nlocale = "de-DE"\n')
    monkeypatch.setenv("SUPACRAWL_CONFIG_PATH", str(store))
    for key in ("SUPACRAWL_TIMEOUT", "SUPACRAWL_LOCALE"):
        monkeypatch.delenv(key, raising=False)


def test_the_settings_health_reads_are_the_ones_the_services_run_on(monkeypatch, tmp_path):
    _store_with_timeout_and_locale(monkeypatch, tmp_path)
    settings = get_settings()
    assert settings.timeout == BrowserManager().timeout_ms == 5000
    assert settings.locale == "de-DE"


def test_health_tool_reports_what_the_services_run_on(monkeypatch, tmp_path):
    # The tool imports mcp-common, which CI does not install; the test above guards the same fault there.
    pytest.importorskip("mcp_common")
    from supacrawl.mcp.tools.health import _get_browser_config

    _store_with_timeout_and_locale(monkeypatch, tmp_path)
    report = _get_browser_config()
    assert report["timeout_ms"] == 5000
    assert report["locale"] == "de-DE"


def test_no_credential_carrying_field_shows_in_repr_or_dump(monkeypatch):
    values = {
        "SUPACRAWL_HEADERS": "Authorization: Bearer leak-headers",
        "SEARXNG_URL": "https://user:leak-searxng@host.test",
        "SUPACRAWL_LLM_BASE_URL": "https://user:leak-llm@gw.test",
        "OLLAMA_HOST": "http://user:leak-ollama@o.test",
        "OPENAI_BASE_URL": "https://user:leak-openai@oa.test",
        "SUPACRAWL_PROXY": "http://user:leak-proxy@p.test",
        "SUPACRAWL_API_KEY": "leak-apikey",
        "BRAVE_API_KEY": "leak-brave",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    settings = get_settings()
    assert settings.headers == values["SUPACRAWL_HEADERS"]  # still readable by its consumer
    shown = repr(settings) + str(settings.model_dump()) + settings.model_dump_json()
    assert "leak-" not in shown


def test_a_very_low_search_rate_limit_is_honoured(monkeypatch):
    monkeypatch.setenv("SUPACRAWL_SEARCH_RATE_LIMIT", "0.01")
    assert get_settings().search_rate_limit == 0.01
    assert SearchService()._rate_limiter._interval == pytest.approx(100.0)
