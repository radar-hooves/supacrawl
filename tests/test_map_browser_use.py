"""Map renders pages only when it needs to, and shares one browser per call (#204)."""

from typing import Any

import pytest

from supacrawl.services import map as map_module
from supacrawl.services.map import MapService

URLS = [f"https://a.test/{i}" for i in range(5)]


class _FakeBrowser:
    """Counts constructions and page renders; stands in for BrowserManager."""

    created = 0
    rendered = 0

    def __init__(self, **_: Any) -> None:
        type(self).created += 1
        self._browser: object | None = None

    async def __aenter__(self) -> "_FakeBrowser":
        self._browser = object()
        return self

    async def __aexit__(self, *_: object) -> None:
        self._browser = None

    async def extract_links(self, *_: object, **__: object) -> list[str]:
        return []

    async def fetch_page(self, *_: object, **__: object) -> Any:
        type(self).rendered += 1
        return type("Page", (), {"html": "<title>t</title>"})()

    async def extract_metadata(self, _html: str) -> Any:
        return type("Meta", (), {"og_title": None, "title": "t", "og_description": None, "description": None})()


@pytest.fixture
def fake_browser(monkeypatch: pytest.MonkeyPatch) -> type[_FakeBrowser]:
    _FakeBrowser.created = _FakeBrowser.rendered = 0
    monkeypatch.setattr(map_module, "BrowserManager", _FakeBrowser)

    async def fake_sitemap(self: MapService, *_: object, **__: object) -> list[str]:
        return list(URLS)

    monkeypatch.setattr(MapService, "_fetch_sitemap", fake_sitemap)
    return _FakeBrowser


@pytest.mark.asyncio
async def test_sitemap_only_renders_nothing(fake_browser: type[_FakeBrowser]) -> None:
    result = await MapService().map_all("https://a.test/", sitemap="only")

    assert sorted(link.url for link in result.links) == URLS
    assert fake_browser.rendered == 0
    assert fake_browser.created == 0


@pytest.mark.asyncio
async def test_map_builds_one_browser_per_call(fake_browser: type[_FakeBrowser]) -> None:
    result = await MapService().map_all("https://a.test/", sitemap="include")

    assert all(link.title == "t" for link in result.links)
    assert fake_browser.created == 1
