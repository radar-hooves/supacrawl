"""Every environment key supacrawl reads keeps its effect, pinned by what a caller sees.

The settings fold (#201) moves each reader behind one model; these tests are
the contract it must not change.
"""

from __future__ import annotations

import asyncio

import pytest

from supacrawl.config import Settings
from supacrawl.llm.config import load_llm_config, resolve_base_url
from supacrawl.services import browser as browser_mod
from supacrawl.services import captcha, renderers, scrape
from supacrawl.services.browser import BrowserManager
from supacrawl.services.search import registry
from supacrawl.services.search.exa import ExaProvider
from supacrawl.services.search.searxng import SearXNGProvider
from supacrawl.services.search.serpapi import SerpAPIProvider
from supacrawl.services.search.serper import SerperProvider
from supacrawl.services.search.service import SearchService
from supacrawl.services.search.tavily import TavilyProvider
from supacrawl.services.url_guard import block_page_scripts, strict_mode

TRUTHY = ["1", "true", "YES", " on "]
FALSY = ["", "0", "false", "banana"]


# --- guards (the strict instance's two keys) --------------------------------


@pytest.mark.parametrize(
    ("key", "reader"),
    [
        ("SUPACRAWL_BLOCK_PRIVATE_NETWORKS", strict_mode),
        ("SUPACRAWL_BLOCK_PAGE_SCRIPTS", block_page_scripts),
        ("SUPACRAWL_SEARCH_STRICT_PROVIDERS", registry.strict_providers_enabled),
        ("SUPACRAWL_SEARCH_PUBLIC_FALLBACK", registry.public_fallback_enabled),
    ],
)
def test_guard_flags_are_off_unless_truthy(monkeypatch, key, reader):
    monkeypatch.delenv(key, raising=False)
    assert reader() is False
    for value in TRUTHY:
        monkeypatch.setenv(key, value)
        assert reader() is True, value
    for value in FALSY:
        monkeypatch.setenv(key, value)
        assert reader() is False, value


def test_strict_guard_blocks_a_private_address(monkeypatch):
    from supacrawl.services.url_guard import assert_safe_url as validate_url

    monkeypatch.setenv("SUPACRAWL_BLOCK_PRIVATE_NETWORKS", "1")
    with pytest.raises(Exception, match=r"(?i)private|blocked|internal|not allowed"):
        validate_url("http://127.0.0.1/")


def test_scripts_flag_turns_page_javascript_off(monkeypatch):
    monkeypatch.setenv("SUPACRAWL_BLOCK_PAGE_SCRIPTS", "1")
    assert BrowserManager()._build_context_options()["java_script_enabled"] is False


# --- LLM --------------------------------------------------------------------


def test_llm_keys(monkeypatch):
    for var in (
        "SUPACRAWL_LLM_PROVIDER",
        "SUPACRAWL_LLM_MODEL",
        "SUPACRAWL_LLM_BASE_URL",
        "OLLAMA_HOST",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("SUPACRAWL_LLM_PROVIDER", "Ollama")
    monkeypatch.setenv("SUPACRAWL_LLM_MODEL", "m")
    assert load_llm_config().base_url == "http://localhost:11434"
    monkeypatch.setenv("OLLAMA_HOST", "http://ollama.test:1/")
    assert load_llm_config().base_url == "http://ollama.test:1"
    monkeypatch.setenv("SUPACRAWL_LLM_BASE_URL", "http://gw.test/v1")
    assert resolve_base_url("ollama") == "http://gw.test/v1"
    assert resolve_base_url("openai") == "http://gw.test"
    monkeypatch.delenv("SUPACRAWL_LLM_BASE_URL")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://oa.test/v1")
    assert resolve_base_url("openai") == "http://oa.test"
    monkeypatch.setenv("SUPACRAWL_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k-anthropic")
    assert load_llm_config().api_key == "k-anthropic"
    monkeypatch.setenv("SUPACRAWL_LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "k-openai")
    assert load_llm_config().api_key == "k-openai"


def test_llm_resource_and_availability_read_the_same_keys(monkeypatch):
    import json

    from supacrawl.mcp.resources import check_llm_available, get_llm_config_resource

    for var in ("SUPACRAWL_LLM_PROVIDER", "SUPACRAWL_LLM_MODEL", "OLLAMA_HOST", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    cfg = json.loads(asyncio.run(get_llm_config_resource()))
    assert (cfg["provider"], cfg["model"], cfg["host"]) == ("ollama", "llama3.2", "http://localhost:11434")
    monkeypatch.setenv("OLLAMA_HOST", "http://o.test")
    monkeypatch.setenv("SUPACRAWL_LLM_MODEL", "qwen")
    cfg = json.loads(asyncio.run(get_llm_config_resource()))
    assert (cfg["model"], cfg["host"]) == ("qwen", "http://o.test")
    monkeypatch.setenv("SUPACRAWL_LLM_PROVIDER", "openai")
    assert check_llm_available()[0] is False
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert check_llm_available()[0] is True


def test_health_llm_report(monkeypatch):
    pytest.importorskip("mcp_common")
    from supacrawl.mcp.tools.health import _get_llm_config

    monkeypatch.delenv("SUPACRAWL_LLM_PROVIDER", raising=False)
    assert _get_llm_config() == {"configured": False}
    monkeypatch.setenv("SUPACRAWL_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("SUPACRAWL_LLM_MODEL", "qwen")
    report = _get_llm_config()
    assert (report["provider"], report["model"]) == ("ollama", "qwen")


# --- search -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "cls"),
    [
        ("EXA_API_KEY", ExaProvider),
        ("SERPAPI_API_KEY", SerpAPIProvider),
        ("SERPER_API_KEY", SerperProvider),
        ("TAVILY_API_KEY", TavilyProvider),
    ],
)
def test_provider_api_keys(monkeypatch, key, cls):
    assert cls().is_available() is False
    monkeypatch.setenv(key, "k")
    assert cls().is_available() is True
    assert cls(api_key="explicit")._api_key == "explicit"


def test_brave_key_and_chain_and_rate_limit(monkeypatch):
    assert SearchService()._brave_api_key is None
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    assert SearchService()._brave_api_key == "k"
    monkeypatch.setenv("SUPACRAWL_SEARCH_PROVIDERS", "tavily, Exa")
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("EXA_API_KEY", "k")
    assert registry.build_provider_chain().configured_names == ["tavily", "exa"]


def test_search_rate_limit_env(monkeypatch):
    monkeypatch.delenv("SUPACRAWL_SEARCH_RATE_LIMIT", raising=False)
    default = SearchService()._rate_limiter._interval
    monkeypatch.setenv("SUPACRAWL_SEARCH_RATE_LIMIT", "2.5")
    assert SearchService()._rate_limiter._interval == pytest.approx(0.4)
    monkeypatch.setenv("SUPACRAWL_SEARCH_RATE_LIMIT", "garbage")
    assert SearchService()._rate_limiter._interval == default


def test_search_locale_env_sets_accept_language(monkeypatch):
    svc = SearchService()
    assert "de-DE" not in str(svc._build_headers())
    monkeypatch.setenv("SUPACRAWL_LOCALE", "de-DE")
    assert "de-DE" in str(SearchService()._build_headers())


def test_searxng_keys(monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://sx.test/")
    monkeypatch.setenv("SEARXNG_USERNAME", "u")
    monkeypatch.setenv("SEARXNG_PASSWORD", "p")
    p = SearXNGProvider()
    assert p._url == "http://sx.test"
    assert p._auth is not None
    monkeypatch.delenv("SEARXNG_PASSWORD")
    assert SearXNGProvider()._auth is None


# --- browser ----------------------------------------------------------------


def test_browser_env_defaults_and_overrides(monkeypatch):
    for key in ("SUPACRAWL_TIMEOUT", "SUPACRAWL_USER_AGENT", "SUPACRAWL_PROXY", "SUPACRAWL_HEADLESS"):
        monkeypatch.delenv(key, raising=False)
    bm = BrowserManager()
    assert (bm.timeout_ms, bm.user_agent, bm.proxy, bm.headless) == (60000, None, None, True)
    monkeypatch.setenv("SUPACRAWL_TIMEOUT", "5000")
    monkeypatch.setenv("SUPACRAWL_USER_AGENT", "ua/1")
    monkeypatch.setenv("SUPACRAWL_PROXY", "http://p.test:8")
    monkeypatch.setenv("SUPACRAWL_HEADLESS", "no")
    bm = BrowserManager()
    assert (bm.timeout_ms, bm.user_agent, bm.proxy, bm.headless) == (5000, "ua/1", "http://p.test:8", False)
    assert BrowserManager(timeout_ms=7000, user_agent="x", headless=True).timeout_ms == 7000


def test_browser_locale_and_timezone_only_when_set(monkeypatch):
    monkeypatch.delenv("SUPACRAWL_LOCALE", raising=False)
    monkeypatch.delenv("SUPACRAWL_TIMEZONE", raising=False)
    options = BrowserManager()._build_context_options()
    assert "locale" not in options and "timezone_id" not in options
    monkeypatch.setenv("SUPACRAWL_LOCALE", "en-AU")
    monkeypatch.setenv("SUPACRAWL_TIMEZONE", "Australia/Brisbane")
    options = BrowserManager()._build_context_options()
    assert (options["locale"], options["timezone_id"]) == ("en-AU", "Australia/Brisbane")


def test_close_timeout_and_renderer_budget(monkeypatch):
    for fn, key, default in (
        (
            browser_mod._close_timeout_s,
            "SUPACRAWL_BROWSER_CLOSE_TIMEOUT",
            Settings.model_fields["browser_close_timeout"].default,
        ),
        (renderers.renderer_budget_s, "SUPACRAWL_RENDERER_BUDGET", Settings.model_fields["renderer_budget"].default),
    ):
        monkeypatch.delenv(key, raising=False)
        assert fn() == default
        monkeypatch.setenv(key, "3.5")
        assert fn() == 3.5
        monkeypatch.setenv(key, "-4")
        assert fn() == 0.0
        monkeypatch.setenv(key, "soon")
        assert fn() == default


def test_dev_shm_override_wins_both_ways(monkeypatch):
    monkeypatch.setattr(browser_mod, "_is_containerised", lambda: True)
    monkeypatch.delenv("SUPACRAWL_DISABLE_DEV_SHM", raising=False)
    assert browser_mod._should_disable_dev_shm() is True
    monkeypatch.setenv("SUPACRAWL_DISABLE_DEV_SHM", "0")
    assert browser_mod._should_disable_dev_shm() is False
    monkeypatch.setattr(browser_mod, "_is_containerised", lambda: False)
    monkeypatch.setenv("SUPACRAWL_DISABLE_DEV_SHM", "yes")
    assert browser_mod._should_disable_dev_shm() is True


def test_browser_path_and_display_keys(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(browser_mod.sys, "platform", "linux")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "/pw")
    assert browser_mod._playwright_browsers_dir() == Path("/pw")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "0")
    assert browser_mod._playwright_browsers_dir() is None
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert browser_mod._display_available() is False
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert browser_mod._display_available() is True


# --- captcha ----------------------------------------------------------------


def test_captcha_keys(monkeypatch):
    monkeypatch.delenv("CAPTCHA_API_KEY", raising=False)
    monkeypatch.delenv("CAPTCHA_TIMEOUT", raising=False)
    assert captcha._get_api_key() is None
    assert captcha._get_timeout() == 120
    monkeypatch.setenv("CAPTCHA_API_KEY", "k")
    monkeypatch.setenv("CAPTCHA_TIMEOUT", "30")
    assert captcha._get_api_key() == "k"
    assert captcha._get_timeout() == 30
    monkeypatch.setenv("CAPTCHA_TIMEOUT", "x")
    assert captcha._get_timeout() == 120


def test_captcha_fail_fast_is_on_unless_falsy(monkeypatch):
    monkeypatch.delenv("SUPACRAWL_CAPTCHA_FAIL_FAST", raising=False)
    assert scrape._captcha_fail_fast() is True
    for value in ("0", "false", " No "):
        monkeypatch.setenv("SUPACRAWL_CAPTCHA_FAIL_FAST", value)
        assert scrape._captcha_fail_fast() is False, value
    for value in ("1", "banana", ""):
        monkeypatch.setenv("SUPACRAWL_CAPTCHA_FAIL_FAST", value)
        assert scrape._captcha_fail_fast() is True, value


# --- directories ------------------------------------------------------------


def test_directory_keys(monkeypatch, tmp_path):
    from supacrawl.cache import CacheManager
    from supacrawl.services.strategy_memory import StrategyStore
    from supacrawl.telemetry import MetricsReader, MetricsSink

    monkeypatch.setenv("SUPACRAWL_CACHE_DIR", str(tmp_path / "c"))
    monkeypatch.setenv("SUPACRAWL_STRATEGY_DIR", str(tmp_path / "s"))
    monkeypatch.setenv("SUPACRAWL_METRICS_DIR", str(tmp_path / "m"))
    assert CacheManager().cache_dir == tmp_path / "c"
    assert StrategyStore().strategy_dir == tmp_path / "s"
    assert MetricsSink().metrics_dir == tmp_path / "m"
    assert MetricsReader().metrics_dir == tmp_path / "m"


# --- API --------------------------------------------------------------------


def test_job_store_keys(monkeypatch):
    from supacrawl.api.jobs import JobStore

    monkeypatch.setenv("SUPACRAWL_API_MAX_JOBS", "7")
    monkeypatch.setenv("SUPACRAWL_API_JOB_TTL", "99")
    store = JobStore()
    assert (store._max_jobs, store._ttl) == (7, 99)


# --- CLI --------------------------------------------------------------------


def test_headers_env(monkeypatch):
    from supacrawl.cli._common import parse_headers_env

    monkeypatch.setenv("SUPACRAWL_HEADERS", "Authorization: Bearer a:b, X-K: v, junk")
    assert parse_headers_env() == {"Authorization": "Bearer a:b", "X-K": "v"}
    monkeypatch.setenv("SUPACRAWL_HEADERS", " ")
    assert parse_headers_env() is None


def test_secrets_command_reports_names_not_values(monkeypatch):
    from click.testing import CliRunner

    from supacrawl.cli import app

    monkeypatch.setenv("BRAVE_API_KEY", "value-must-not-print")
    monkeypatch.setenv("SEARXNG_PORTCULLIS_CREDENTIAL", "searxng-basic")
    out = CliRunner().invoke(app, ["config", "secrets"]).output
    assert "brave_api_key: set" in out
    assert "tavily_api_key: -" in out
    assert "searxng_portcullis_credential: searxng-basic" in out
    assert "value-must-not-print" not in out


def test_config_path_env(monkeypatch, tmp_path):
    from supacrawl.config import config_path, load_config

    target = tmp_path / "c.toml"
    target.write_text("timeout = 5000\n")
    monkeypatch.setenv("SUPACRAWL_CONFIG_PATH", str(target))
    assert config_path() == target
    assert load_config().timeout == 5000
    monkeypatch.setenv("SUPACRAWL_TIMEOUT", "7000")
    assert load_config().timeout == 7000


def test_llm_resource_reports_not_configured_without_an_llm(monkeypatch):
    import json

    from supacrawl.mcp.resources import get_llm_config_resource

    for var in ("SUPACRAWL_LLM_PROVIDER", "SUPACRAWL_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    assert json.loads(asyncio.run(get_llm_config_resource()))["configured"] is False
    monkeypatch.setenv("SUPACRAWL_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("SUPACRAWL_LLM_MODEL", "qwen")
    assert json.loads(asyncio.run(get_llm_config_resource()))["configured"] is True
