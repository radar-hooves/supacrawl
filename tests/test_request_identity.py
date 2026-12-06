"""Every non-browser fetch presents httpx's own identity: no supacrawl, no household, no borrowed browser."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from supacrawl.services.http_fetch import fetch_static
from supacrawl.services.image_details import measure_images
from supacrawl.services.pdf import detect_pdf_content_type, download_pdf

seen: list[dict[str, str]] = []


class _Handler(BaseHTTPRequestHandler):
    def _reply(self) -> None:
        seen.append({k.lower(): v for k, v in self.headers.items()})
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", "5")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b"%PDF-")

    do_GET = do_HEAD = _reply

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def base() -> str:
    seen.clear()
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


async def test_every_changed_path_presents_the_library_identity(base: str) -> None:
    await fetch_static(f"{base}/page", timeout_ms=5000)
    from supacrawl.discovery.robots import fetch_robots  # imported late: robots and crawl import each other

    await fetch_robots(base)
    await detect_pdf_content_type(f"{base}/doc")
    await download_pdf(f"{base}/doc")
    await measure_images(f'<img src="{base}/a.png">', base)

    assert len(seen) >= 5
    for headers in seen:
        assert headers["user-agent"].startswith("python-httpx/")
        assert not any(k.startswith(("sec-ch-", "sec-fetch-")) for k in headers)
        assert "supacrawl" not in " ".join(headers.values()).lower()
