"""Every scrape option reaches the call that consumes it, on every rung of the escalation ladder.

Each attempt of a blocked page builds its own browser, so the ladder below runs
four attempts (playwright, patchright, camoufox, camoufox over HTTP/1.1) and the
recorders see each option once per attempt.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from supacrawl.models import ScrapeOptions
from supacrawl.services import scrape as scrape_module
from supacrawl.services.actions import Action
from supacrawl.services.browser import PageContent, PageMetadata
from supacrawl.services.converter import MarkdownConverter
from supacrawl.services.scrape import ScrapeService

_BLOCKED = "<html><body><h1>Access Denied</h1><p>You have been blocked.</p></body></html>"
_GOOD = "<html><body><main><p>" + " ".join(f"word{i}" for i in range(200)) + "</p></main></body></html>"
_URL = "https://x.example/page"


class _Calls:
    def __init__(self) -> None:
        self.browsers: list[dict[str, Any]] = []
        self.fetches: list[dict[str, Any]] = []
        self.converts: list[dict[str, Any]] = []
        self.extracts: list[tuple[Any, Any]] = []
        self.tracking: list[Any] = []
        self.cache_sets: list[int] = []


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> _Calls:
    """Drive a ladder that is blocked until its last rung, recording each consumer's arguments."""
    seen = _Calls()
    monkeypatch.setattr(scrape_module, "_engine_available", lambda engine: True)

    class FakeBrowser:
        def __init__(self, **kwargs: Any) -> None:
            seen.browsers.append(kwargs)
            self.engine = kwargs.get("engine")
            self.stealth = bool(kwargs.get("stealth"))
            self.proxy = kwargs.get("proxy")
            self.prefs = kwargs.get("firefox_user_prefs")

        async def __aenter__(self) -> FakeBrowser:
            return self

        async def __aexit__(self, *_: object) -> bool:
            return False

        async def fetch_page(self, url: str, **kwargs: Any) -> PageContent:
            seen.fetches.append(kwargs)
            good = self.engine == "camoufox" and self.prefs
            return PageContent(url=url, html=_GOOD if good else _BLOCKED, title="T", status_code=200 if good else 403)

        async def extract_metadata(self, _html: str) -> PageMetadata:
            return PageMetadata(*([None] * 11))

        async def extract_images(self, _html: str, _url: str) -> list[str]:
            return []

    real_tracking = scrape_module._build_change_tracking

    def tracking(**kwargs: Any) -> Any:
        seen.tracking.append(kwargs["change_tracking_modes"])
        return real_tracking(**kwargs)

    async def extract(self: Any, markdown: str, schema: Any, prompt: Any, *, strict: bool = False) -> dict[str, Any]:
        seen.extracts.append((schema, prompt))
        return {"ok": True}

    real_set = scrape_module.CacheManager.set

    def cache_set(self: Any, url: str, response: Any, max_age: int, **kwargs: Any) -> Any:
        seen.cache_sets.append(max_age)
        return real_set(self, url, response, max_age, **kwargs)

    monkeypatch.setattr(scrape_module, "BrowserManager", FakeBrowser)
    monkeypatch.setattr(scrape_module, "_build_change_tracking", tracking)
    monkeypatch.setattr(ScrapeService, "_extract_json", extract)
    monkeypatch.setattr(scrape_module.CacheManager, "set", cache_set)
    return seen


class _RecordingConverter(MarkdownConverter):
    def __init__(self, seen: _Calls) -> None:
        super().__init__()
        self._seen = seen

    def convert(self, html: str, **kwargs: Any) -> str:
        self._seen.converts.append(kwargs)
        return super().convert(html, **kwargs)


def _service(calls: _Calls, tmp_path: Path) -> ScrapeService:
    return ScrapeService(converter=_RecordingConverter(calls), cache_dir=tmp_path)


_ACTIONS = [Action(type="wait", milliseconds=1)]

# (option, value, extra scrape arguments, where the value lands, what each attempt must see)
_CASES: list[tuple[str, Any, dict[str, Any], str, Any]] = [
    ("timeout", 7000, {}, "browser:timeout_ms", None),
    ("proxy", "http://proxy.example:8080", {}, "browser:proxy", None),
    ("wait_for", 20000, {}, "fetch:spa_timeout_ms", None),
    ("wait_until", "networkidle", {}, "fetch:wait_until", None),
    ("screenshot_full_page", False, {"formats": ["markdown", "screenshot"]}, "fetch:screenshot_full_page", None),
    ("formats", ["markdown", "screenshot"], {}, "fetch:capture_screenshot", True),
    ("actions", _ACTIONS, {}, "fetch:actions", None),
    ("expand_iframes", "none", {}, "fetch:expand_iframes", None),
    ("expand_disclosures", False, {}, "fetch:expand_disclosures", None),
    ("headers", {"X-Probe": "1"}, {}, "fetch:extra_headers", None),
    ("expect", "#app", {}, "fetch:wait_for_selector", None),
    ("device", "iPhone 14", {}, "fetch:device", ["iPhone 14", "iPhone 14", None, None]),
    ("only_main_content", False, {}, "convert:only_main_content", None),
    ("include_tags", ["article"], {}, "convert:include_tags", None),
    ("exclude_tags", ["nav"], {}, "convert:exclude_tags", None),
    ("content_mode", 0.9, {}, "convert:content_mode", None),
    ("query", "word10", {}, "convert:query", None),
    ("json_schema", {"type": "object"}, {"formats": ["json"]}, "extract:0", None),
    ("json_prompt", "pull it", {"formats": ["json"]}, "extract:1", None),
    ("change_tracking_modes", ["git-diff"], {"formats": ["changeTracking"]}, "tracking", None),
]


def _observed(calls: _Calls, where: str) -> list[Any]:
    kind, _, key = where.partition(":")
    if kind == "browser":
        return [b.get(key) for b in calls.browsers]
    if kind == "fetch":
        return [f.get(key) for f in calls.fetches]
    if kind == "convert":
        return [c.get(key) for c in calls.converts]
    if kind == "extract":
        return [e[int(key)] for e in calls.extracts]
    return calls.tracking


@pytest.mark.parametrize(("option", "value", "extra", "where", "expected"), _CASES, ids=[c[0] for c in _CASES])
async def test_an_option_reaches_every_attempt_unchanged(
    calls: _Calls, tmp_path: Path, option: str, value: Any, extra: dict[str, Any], where: str, expected: Any
) -> None:
    kwargs = {"http_first": False, **extra, option: value}
    result = await _service(calls, tmp_path).scrape(_URL, ScrapeOptions(**kwargs))

    assert result.quality is not None and result.quality.attempts == 4
    observed = _observed(calls, where)
    assert len(observed) >= 4
    if isinstance(expected, list):
        assert observed == expected
    else:
        assert observed == [value if expected is None else expected] * len(observed)


async def test_max_age_reaches_the_cache_write(calls: _Calls, tmp_path: Path) -> None:
    await _service(calls, tmp_path).scrape(_URL, ScrapeOptions(http_first=False, max_age=900))

    assert calls.cache_sets == [900]


async def test_escalate_false_stops_after_one_attempt(calls: _Calls, tmp_path: Path) -> None:
    result = await _service(calls, tmp_path).scrape(_URL, ScrapeOptions(http_first=False, escalate=False))

    assert result.quality is not None and result.quality.attempts == 1
    assert len(calls.browsers) == 1


async def test_a_pinned_engine_reaches_the_browser_and_holds(calls: _Calls, tmp_path: Path) -> None:
    await _service(calls, tmp_path).scrape(_URL, ScrapeOptions(http_first=False, engine="patchright"))

    assert [b["engine"] for b in calls.browsers] == ["patchright"]


async def test_stealth_reaches_the_first_browser(calls: _Calls, tmp_path: Path) -> None:
    await _service(calls, tmp_path).scrape(_URL, ScrapeOptions(http_first=False, stealth=True))

    assert calls.browsers[0]["stealth"] is True
    assert [b["engine"] for b in calls.browsers] == [None, "camoufox", "camoufox"]


async def test_a_callers_timeout_reaches_the_shared_browser(calls: _Calls, tmp_path: Path) -> None:
    shared = scrape_module.BrowserManager(timeout_ms=60000)
    service = ScrapeService(browser=shared, converter=_RecordingConverter(calls), cache_dir=tmp_path)

    await service.scrape(_URL, ScrapeOptions(http_first=False, escalate=False, timeout=7000))

    assert len(calls.browsers) == 1, "the shared browser served the attempt"
    assert [f.get("timeout_ms") for f in calls.fetches] == [7000]


def test_an_unset_cli_flag_falls_through_to_the_store_and_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from click.testing import CliRunner

    from supacrawl.cli import app
    from supacrawl.models import ScrapeData, ScrapeMetadata, ScrapeResult

    seen: list[ScrapeOptions] = []

    async def scrape(self: ScrapeService, url: str, options: ScrapeOptions) -> ScrapeResult:
        seen.append(options)
        return ScrapeResult(success=True, data=ScrapeData(markdown="ok", metadata=ScrapeMetadata()))

    monkeypatch.setattr(ScrapeService, "scrape", scrape)
    store = tmp_path / "config.toml"
    store.write_text("only_main_content = false\n")
    monkeypatch.setenv("SUPACRAWL_CONFIG_PATH", str(store))
    monkeypatch.setenv("SUPACRAWL_TIMEOUT", "5000")

    unset = CliRunner().invoke(app, ["scrape", "https://example.com"])
    flagged = CliRunner().invoke(app, ["scrape", "https://example.com", "--timeout", "9000", "--only-main-content"])

    assert unset.exit_code == 0 and flagged.exit_code == 0, unset.output + flagged.output
    assert (seen[0].timeout, seen[0].only_main_content) == (5000, False)
    assert (seen[1].timeout, seen[1].only_main_content) == (9000, True)
