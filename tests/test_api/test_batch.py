"""Tests for batch scrape endpoints (POST /batch/scrape, GET /batch/scrape/{id})."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from supacrawl.api.app import create_app
from supacrawl.api.dependencies import (
    get_map_service,
    get_scrape_service,
    get_search_service,
)
from supacrawl.api.jobs import JobStore
from supacrawl.models import ScrapeData, ScrapeMetadata, ScrapeResult


def _make_scrape_result(url: str = "https://example.com") -> ScrapeResult:
    """Build a minimal successful ``ScrapeResult`` for the given URL."""
    return ScrapeResult(
        success=True,
        data=ScrapeData(
            markdown="# Example",
            html="<h1>Example</h1>",
            metadata=ScrapeMetadata(
                title="Example",
                source_url=url,
                status_code=200,
            ),
        ),
    )


@pytest.fixture()
def mock_batch_scrape_service() -> AsyncMock:
    """Return an ``AsyncMock`` whose ``.scrape()`` returns per-URL results."""
    mock = AsyncMock()
    mock.scrape.side_effect = lambda url, *_: _make_scrape_result(url)
    return mock


@pytest.fixture()
def batch_app(
    mock_batch_scrape_service: AsyncMock,
    mock_map_service: AsyncMock,
    mock_search_service: AsyncMock,
) -> FastAPI:
    """Create the FastAPI app with mocked services and a real JobStore."""
    application = create_app()
    application.dependency_overrides[get_scrape_service] = lambda: mock_batch_scrape_service
    application.dependency_overrides[get_map_service] = lambda: mock_map_service
    application.dependency_overrides[get_search_service] = lambda: mock_search_service

    application.state.job_store = JobStore()
    return application


@pytest.fixture()
def batch_client(batch_app: FastAPI) -> TestClient:
    return TestClient(batch_app)


def _wait_for_tasks(client: TestClient | None = None, job_id: str | None = None, retries: int = 20) -> None:
    """Poll until a batch job reaches a terminal state, or sleep briefly.

    When ``client`` and ``job_id`` are provided, polls GET /batch/scrape/{id}
    until status is not ``"scraping"`` or until ``retries`` attempts are
    exhausted.  This works regardless of which event-loop backend TestClient
    uses, because it drives forward via real HTTP round-trips.

    When called without arguments, falls back to a short sleep to give the
    anyio event loop time to process pending tasks.

    Args:
        client: Optional TestClient for polling.
        job_id: Optional job ID to poll.
        retries: Maximum number of 0.05-second poll cycles (default 20 = 1s).
    """
    import time

    if client is not None and job_id is not None:
        for _ in range(retries):
            resp = client.get(f"/batch/scrape/{job_id}")
            if resp.json().get("status") != "scraping":
                return
            time.sleep(0.05)
        return

    # Fallback: give the anyio event loop a moment to drain pending tasks.
    time.sleep(0.2)


class TestBatchScrapeCreate:
    """POST /batch/scrape creates a job and returns its ID."""

    def test_returns_job_id(self, batch_client: TestClient) -> None:
        resp = batch_client.post(
            "/batch/scrape",
            json={"urls": ["https://a.com", "https://b.com"]},
        )
        assert resp.status_code == 200

        body = resp.json()
        assert body["success"] is True
        assert "id" in body
        assert isinstance(body["id"], str)

    def test_a_full_job_store_answers_429(self, batch_client: TestClient, batch_app: FastAPI) -> None:
        batch_app.state.job_store._max_jobs = 0
        resp = batch_client.post("/batch/scrape", json={"urls": ["https://example.com"]})
        assert resp.status_code == 429
        assert resp.json()["success"] is False

    def test_missing_urls_returns_400(self, batch_client: TestClient) -> None:
        resp = batch_client.post("/batch/scrape", json={})
        assert resp.status_code == 400

    def test_unknown_fields_ignored(self, batch_client: TestClient) -> None:
        resp = batch_client.post(
            "/batch/scrape",
            json={
                "urls": ["https://a.com"],
                "webhook": "https://hook.example.com",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["success"] is True


class TestBatchScrapeStatus:
    """GET /batch/scrape/{id} returns job status with paginated data."""

    def test_job_not_found(self, batch_client: TestClient) -> None:
        resp = batch_client.get("/batch/scrape/nonexistent")
        assert resp.status_code == 404
        body = resp.json()
        assert body["success"] is False
        assert "not found" in body["error"]

    def test_lifecycle_post_then_get(self, batch_client: TestClient) -> None:
        """POST creates job, background task runs, GET returns completed data."""
        post_resp = batch_client.post(
            "/batch/scrape",
            json={"urls": ["https://a.com", "https://b.com"]},
        )
        job_id = post_resp.json()["id"]

        _wait_for_tasks(batch_client, job_id)

        get_resp = batch_client.get(f"/batch/scrape/{job_id}")
        assert get_resp.status_code == 200

        body = get_resp.json()
        assert body["status"] == "completed"
        assert body["total"] == 2
        assert body["completed"] == 2
        assert len(body["data"]) == 2

        # Verify data shape matches v2 scrape output
        page = body["data"][0]
        assert "markdown" in page
        assert "metadata" in page

    def test_scrape_options_forwarded(
        self,
        batch_client: TestClient,
        mock_batch_scrape_service: AsyncMock,
    ) -> None:
        """The full v2 scrape-option set is forwarded to the scrape service.

        Regression guard: batch must honour the same options as /v1/scrape,
        including include/exclude tags, actions and waitFor — not just the
        handful the batch path used to forward.
        """
        post_resp = batch_client.post(
            "/batch/scrape",
            json={
                "urls": ["https://a.com"],
                "formats": ["markdown"],
                "onlyMainContent": False,
                "timeout": 60000,
                "waitFor": 1500,
                "includeTags": ["article"],
                "excludeTags": ["nav"],
                "actions": [{"type": "wait", "milliseconds": 100}],
            },
        )
        job_id_opts = post_resp.json()["id"]
        assert job_id_opts

        _wait_for_tasks(batch_client, job_id_opts)

        # Verify the scrape service was called with the translated options
        call = mock_batch_scrape_service.scrape.call_args
        assert call is not None
        options = call.args[1]
        assert options.only_main_content is False
        assert options.timeout == 60000
        assert options.formats == ["markdown"]
        assert options.wait_for == 1500
        assert options.include_tags == ["article"]
        assert options.exclude_tags == ["nav"]
        assert options.actions == [{"type": "wait", "milliseconds": 100}]


class TestBatchScrapeRichFields:
    """Regression guard: images, pdf, summary, and json appear in batch results."""

    def test_rich_fields_in_batch_results(
        self,
        batch_client: TestClient,
        mock_batch_scrape_service: AsyncMock,
    ) -> None:
        """images, pdf, summary, and json (llm_extraction) appear under correct wire keys.

        The batch router reuses ``_scrape_result_to_response`` from the scrape
        router. This test guards against that indirection silently dropping the
        four fields added in #117, and confirms that ``llm_extraction`` is NOT
        present as a raw key (it must be serialised as ``json``).
        """
        rich_result = ScrapeResult(
            success=True,
            data=ScrapeData(
                markdown="# Rich",
                html="<h1>Rich</h1>",
                metadata=ScrapeMetadata(
                    title="Rich Page",
                    source_url="https://rich.example.com",
                    status_code=200,
                ),
                images=["https://rich.example.com/logo.png"],
                pdf="JVBERi0xLjQ=",
                summary="A rich summary.",
                llm_extraction={"key": "value"},
            ),
        )
        mock_batch_scrape_service.scrape.side_effect = lambda url, *_: rich_result

        post_resp = batch_client.post(
            "/batch/scrape",
            json={"urls": ["https://rich.example.com"]},
        )
        job_id = post_resp.json()["id"]
        _wait_for_tasks(batch_client, job_id)

        get_resp = batch_client.get(f"/batch/scrape/{job_id}")
        assert get_resp.status_code == 200

        body = get_resp.json()
        assert body["status"] == "completed"
        assert len(body["data"]) == 1

        item = body["data"][0]
        assert item["images"] == ["https://rich.example.com/logo.png"]
        assert item["pdf"] == "JVBERi0xLjQ="
        assert item["summary"] == "A rich summary."
        assert item["json"] == {"key": "value"}
        assert "llm_extraction" not in item


class TestBatchScrapeErrorHandling:
    """Individual URL failures are recorded but do not stop the batch."""

    def test_partial_failure(
        self,
        batch_client: TestClient,
        mock_batch_scrape_service: AsyncMock,
    ) -> None:
        """One URL fails; the other succeeds. Job still completes."""
        call_count = 0

        async def _side_effect(url: str, *_: object) -> ScrapeResult:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise RuntimeError("Network error")
            return _make_scrape_result(url)

        mock_batch_scrape_service.scrape.side_effect = _side_effect

        post_resp = batch_client.post(
            "/batch/scrape",
            json={"urls": ["https://fail.com", "https://ok.com"]},
        )
        job_id = post_resp.json()["id"]

        _wait_for_tasks(batch_client, job_id)

        get_resp = batch_client.get(f"/batch/scrape/{job_id}")
        body = get_resp.json()

        assert body["status"] == "completed"
        assert body["completed"] == 2
        assert len(body["data"]) == 2

        # First entry should be an error record
        assert "error" in body["data"][0]
        # Second entry should be normal scrape data
        assert "markdown" in body["data"][1]
