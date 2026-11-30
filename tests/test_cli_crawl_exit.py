"""`supacrawl crawl` exits non-zero when it crawled nothing."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from click.testing import CliRunner

from supacrawl.cli._common import app
from supacrawl.models import CrawlEvent

URL = "https://example.com"


def test_a_dead_host_crawl_exits_1(tmp_path: Path) -> None:
    async def fake_crawl(self: Any, **kwargs: Any) -> Any:
        yield CrawlEvent(type="error", url=URL, error="connection refused")
        yield CrawlEvent(type="complete", completed=0, total=1)

    with (
        patch("supacrawl.services.crawl.CrawlService.crawl", fake_crawl),
        patch("supacrawl.services.strategy_memory.StrategyStore.default", return_value=None),
        patch("supacrawl.telemetry.MetricsSink.default", return_value=None),
    ):
        result = CliRunner().invoke(app, ["crawl", URL, "-o", str(tmp_path / "out")])
    assert result.exit_code == 1
