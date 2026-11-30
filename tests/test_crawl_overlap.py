"""One CrawlService serves overlapping crawls: per-call state lives in the call (#204)."""

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from supacrawl.models import MapEvent, MapLink, MapResult, ScrapeData, ScrapeMetadata, ScrapeOptions, ScrapeResult
from supacrawl.services.crawl import CrawlService


def _map_service(links: list[str], barrier: asyncio.Barrier | None = None) -> MagicMock:
    result = MapResult(success=True, links=[MapLink(url=u) for u in links])

    async def fake_map(**kwargs: object) -> AsyncGenerator[MapEvent]:
        if barrier is not None:
            await barrier.wait()
        yield MapEvent(type="complete", result=result)

    service = MagicMock()
    service.map = fake_map
    return service


def _scrape_service(seen: list[tuple[str, list[str]]], delay: float = 0.0) -> MagicMock:
    async def fake_scrape(url: str, options: ScrapeOptions) -> ScrapeResult:
        seen.append((url, list(options.formats)))
        await asyncio.sleep(delay)
        return ScrapeResult(
            success=True,
            data=ScrapeData(metadata=ScrapeMetadata(source_url=url), markdown="md", html="<p>h</p>"),  # type: ignore[call-arg]
        )

    service = MagicMock()
    service.scrape = fake_scrape
    return service


@pytest.mark.asyncio
async def test_overlapping_crawls_keep_their_own_formats(tmp_path: Path) -> None:
    """Two crawls on one service, started together, each scrape and save with their own formats."""
    seen: list[tuple[str, list[str]]] = []
    service = CrawlService(
        browser=MagicMock(),
        map_service=_map_service(["https://a.test/1", "https://b.test/1"], asyncio.Barrier(2)),
        scrape_service=_scrape_service(seen),
    )
    # Each crawl is told to map via the same stand-in; filter by pattern to give each its own URL.
    dir_a, dir_b = tmp_path / "a", tmp_path / "b"

    async def run(url: str, formats: list[str], out: Path) -> None:
        async for _ in service.crawl(url, formats=formats, output_dir=out, include_patterns=[url]):
            pass

    await asyncio.gather(
        run("https://a.test/1", ["markdown"], dir_a),
        run("https://b.test/1", ["html"], dir_b),
    )

    assert dict(seen)["https://a.test/1"] == ["markdown"]
    assert dict(seen)["https://b.test/1"] == ["html"]
    assert list(dir_a.glob("*.md")) and not list(dir_a.glob("*.html"))
    assert list(dir_b.glob("*.html")) and not list(dir_b.glob("*.md"))
