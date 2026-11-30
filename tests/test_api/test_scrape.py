"""Tests for POST /scrape endpoint."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from supacrawl.models import (
    QualityAssessment,
    QualityVerdict,
    ScrapeData,
    ScrapeMetadata,
    ScrapeResult,
    StructuredData,
)


def _make_rich_scrape_result() -> ScrapeResult:
    """Build a ``ScrapeResult`` with images, pdf, summary, llm_extraction, and structured data."""
    return ScrapeResult(
        success=True,
        data=ScrapeData(
            markdown="# Example",
            html="<h1>Example</h1>",
            raw_html="<html><body><h1>Example</h1></body></html>",
            links=["https://example.com/about"],
            images=["https://example.com/logo.png", "https://example.com/hero.jpg"],
            pdf="JVBERi0xLjQ=",  # minimal base64 placeholder
            summary="A brief summary of the page.",
            llm_extraction={"name": "Example Corp", "founded": 2001},
            structured_data=StructuredData(
                json_ld=[{"@type": "Organization", "name": "Example Corp"}],
                opengraph={"og:title": "Example"},
            ),
            metadata=ScrapeMetadata(
                title="Example Domain",
                description="Example page",
                source_url="https://example.com",
                status_code=200,
                language="en",
            ),
        ),
    )


class TestScrapeEndpoint:
    """POST /scrape returns a v2-compatible camelCase response."""

    def test_basic_scrape(self, client: TestClient) -> None:
        """A minimal request returns success with correct shape."""
        resp = client.post("/scrape", json={"url": "https://example.com"})
        assert resp.status_code == 200

        body = resp.json()
        assert body["success"] is True
        data = body["data"]

        assert data["markdown"] == "# Example"
        assert data["html"] == "<h1>Example</h1>"
        assert data["rawHtml"] == "<html><body><h1>Example</h1></body></html>"
        assert data["links"] == ["https://example.com/about"]

    def test_metadata_camel_case(self, client: TestClient) -> None:
        """Metadata fields are serialised in camelCase with v2 aliases."""
        resp = client.post("/scrape", json={"url": "https://example.com"})
        meta = resp.json()["data"]["metadata"]

        assert meta["title"] == "Example Domain"
        assert meta["description"] == "Example page"
        assert meta["sourceURL"] == "https://example.com"
        assert meta["url"] == "https://example.com"
        assert meta["statusCode"] == 200
        assert meta["language"] == "en"

    def test_service_called_with_url(self, client: TestClient, mock_scrape_service: AsyncMock) -> None:
        """The service receives the requested URL."""
        client.post("/scrape", json={"url": "https://example.com"})
        mock_scrape_service.scrape.assert_awaited_once()
        assert mock_scrape_service.scrape.call_args.args[0] == "https://example.com"

    def test_formats_passed_through(self, client: TestClient, mock_scrape_service: AsyncMock) -> None:
        """Requested formats are forwarded to the service."""
        client.post(
            "/scrape",
            json={"url": "https://example.com", "formats": ["markdown", "html"]},
        )
        assert mock_scrape_service.scrape.call_args.args[1].formats == ["markdown", "html"]

    def test_missing_url_returns_400(self, client: TestClient) -> None:
        """Omitting ``url`` triggers a 400 Bad Request."""
        resp = client.post("/scrape", json={})
        assert resp.status_code == 400

    def test_error_response_shape(self, client: TestClient) -> None:
        """Validation errors return the standard error envelope."""
        resp = client.post("/scrape", json={})
        body = resp.json()
        assert body["success"] is False
        assert "error" in body

    def test_images_in_response(self, client: TestClient, mock_scrape_service: AsyncMock) -> None:
        """images list is present in the response when the service returns it."""
        mock_scrape_service.scrape.return_value = _make_rich_scrape_result()
        resp = client.post("/scrape", json={"url": "https://example.com"})
        data = resp.json()["data"]
        assert data["images"] == [
            "https://example.com/logo.png",
            "https://example.com/hero.jpg",
        ]

    def test_pdf_in_response(self, client: TestClient, mock_scrape_service: AsyncMock) -> None:
        """pdf field is present in the response when the service returns it."""
        mock_scrape_service.scrape.return_value = _make_rich_scrape_result()
        resp = client.post("/scrape", json={"url": "https://example.com"})
        data = resp.json()["data"]
        assert data["pdf"] == "JVBERi0xLjQ="

    def test_summary_in_response(self, client: TestClient, mock_scrape_service: AsyncMock) -> None:
        """summary field is present in the response when the service returns it."""
        mock_scrape_service.scrape.return_value = _make_rich_scrape_result()
        resp = client.post("/scrape", json={"url": "https://example.com"})
        data = resp.json()["data"]
        assert data["summary"] == "A brief summary of the page."

    def test_llm_extraction_serialised_as_json_key(self, client: TestClient, mock_scrape_service: AsyncMock) -> None:
        """llm_extraction is serialised under the wire key 'json'."""
        mock_scrape_service.scrape.return_value = _make_rich_scrape_result()
        resp = client.post("/scrape", json={"url": "https://example.com"})
        data = resp.json()["data"]
        assert data["json"] == {"name": "Example Corp", "founded": 2001}
        assert "llm_extraction" not in data

    def test_structured_data_serialised_as_camel_case(self, client: TestClient, mock_scrape_service: AsyncMock) -> None:
        """Embedded structured data is surfaced under the camelCase key 'structuredData'."""
        mock_scrape_service.scrape.return_value = _make_rich_scrape_result()
        resp = client.post("/scrape", json={"url": "https://example.com", "formats": ["structuredData"]})
        data = resp.json()["data"]
        assert data["structuredData"]["json_ld"] == [{"@type": "Organization", "name": "Example Corp"}]
        assert data["structuredData"]["opengraph"] == {"og:title": "Example"}
        assert "structured_data" not in data

    def test_absent_fields_are_null(self, client: TestClient) -> None:
        """images, pdf, summary, json, and structuredData are null when the service omits them."""
        resp = client.post("/scrape", json={"url": "https://example.com"})
        data = resp.json()["data"]
        assert data["images"] is None
        assert data["pdf"] is None
        assert data["summary"] is None
        assert data["json"] is None
        assert data["structuredData"] is None


class TestScrapeQualityOnTheEnvelope:
    """The REST surface must carry the same failure signal as the MCP tool (#160).

    A failure is exactly when a caller needs the verdict most — and exactly when
    there is no ``data`` to hang it off — so it lives on the envelope.
    """

    def test_a_failure_carries_the_verdict_and_suggestion(
        self, client: TestClient, mock_scrape_service: AsyncMock
    ) -> None:
        mock_scrape_service.scrape.return_value = ScrapeResult(
            success=False,
            error="Browser engine died mid-fetch",
            quality=QualityAssessment(verdict=QualityVerdict.INFRASTRUCTURE, score=0),
        )

        body = client.post("/scrape", json={"url": "https://example.com"}).json()

        assert body["success"] is False
        assert body["quality"]["verdict"] == "infrastructure"
        assert body["quality"]["suggestion"] is not None

    def test_a_site_failure_stays_distinguishable_from_a_scraper_failure(
        self, client: TestClient, mock_scrape_service: AsyncMock
    ) -> None:
        mock_scrape_service.scrape.return_value = ScrapeResult(
            success=False,
            error="Timeout 30000ms exceeded",
            quality=QualityAssessment(verdict=QualityVerdict.EMPTY, score=0),
        )

        body = client.post("/scrape", json={"url": "https://example.com"}).json()

        assert body["quality"]["verdict"] == "empty"
        assert body["quality"]["suggestion"] is not None

    def test_a_successful_scrape_carries_its_verdict_too(
        self, client: TestClient, mock_scrape_service: AsyncMock
    ) -> None:
        result = _make_rich_scrape_result()
        result.quality = QualityAssessment(verdict=QualityVerdict.OK, score=91)
        mock_scrape_service.scrape.return_value = result

        body = client.post("/scrape", json={"url": "https://example.com"}).json()

        assert body["quality"]["verdict"] == "ok"
        assert body["quality"]["score"] == 91


@pytest.mark.parametrize("prefix", ["/v1", "/v2"])
def test_firecrawl_clients_reach_the_versioned_paths(client: TestClient, prefix: str) -> None:
    assert client.post(f"{prefix}/scrape", json={"url": "https://example.com"}).status_code == 200
    assert client.get(f"{prefix}/team/credit-usage").status_code == 200
    assert client.post(f"{prefix}/map", json={}).status_code == 400
