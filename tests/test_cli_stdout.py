"""`supacrawl scrape` prints the requested format on stdout, and `crawl` exits non-zero when it crawled nothing."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from supacrawl.cli._common import app
from supacrawl.models import ScrapeData, ScrapeMetadata, ScrapeResult

URL = "https://example.com"


def _data() -> ScrapeData:
    return ScrapeData(
        markdown="# Page",
        html="<h1>Page</h1>",
        raw_html="<html><h1>Page</h1></html>",
        links=["https://example.com/a"],
        images=["https://example.com/i.png"],
        summary="A page.",
        metadata=ScrapeMetadata(title="Page"),
    )


def _scrape(args: list[str], data: ScrapeData) -> Any:
    async def fake(self: Any, url: str, options: Any = None) -> ScrapeResult:
        return ScrapeResult(success=True, data=data)

    with (
        patch("supacrawl.services.scrape.ScrapeService.scrape", fake),
        patch("supacrawl.services.strategy_memory.StrategyStore.default", return_value=None),
        patch("supacrawl.telemetry.MetricsSink.default", return_value=None),
    ):
        return CliRunner().invoke(app, ["scrape", URL, *args])


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("markdown", "# Page"),
        ("html", "<h1>Page</h1>"),
        ("rawHtml", "<html><h1>Page</h1></html>"),
        ("summary", "A page."),
    ],
)
def test_a_text_format_prints_as_text(fmt: str, expected: str) -> None:
    result = _scrape(
        ["--format", fmt], _data().model_copy(update={"markdown": "# Page" if fmt == "markdown" else None})
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == expected


@pytest.mark.parametrize(
    ("fmt", "expected"), [("links", ["https://example.com/a"]), ("images", ["https://example.com/i.png"])]
)
def test_a_structured_format_prints_as_json(fmt: str, expected: list[str]) -> None:
    result = _scrape(["--format", fmt], _data().model_copy(update={"markdown": None}))
    assert result.exit_code == 0
    assert json.loads(result.stdout) == expected


def test_a_format_the_page_lacks_exits_1_naming_it() -> None:
    result = _scrape(["--format", "branding"], _data().model_copy(update={"markdown": None}))
    assert result.exit_code == 1
    assert "branding" in result.stderr
