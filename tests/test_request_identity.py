"""Every non-browser fetch presents Chrome, over a connection pinned to the address the guard checked."""

import gzip
import io
import ipaddress
import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from PIL import Image

from supacrawl.services import url_guard
from supacrawl.services.browser_identity import CHROME_MAJOR, _sec_ch_ua, browser_client
from supacrawl.services.http_fetch import fetch_static
from supacrawl.services.image_details import measure_images
from supacrawl.services.pdf import detect_pdf_content_type, download_pdf

seen: list[dict[str, str]] = []
_PNG = io.BytesIO()
Image.new("RGB", (640, 480)).save(_PNG, "PNG")


class _Handler(BaseHTTPRequestHandler):
    def _reply(self) -> None:
        seen.append({k.lower(): v for k, v in self.headers.items()})
        port = self.server.server_address[1]
        if self.path == "/hop":
            self.send_response(302)
            self.send_header("Location", f"http://second.invalid:{port}/page")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/gz":
            body = gzip.compress(b"<html>" + b"x" * 1000 + b"</html>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path in ("/slow", "/stall"):
            self.send_response(200) if self.path == "/stall" else time.sleep(4)
            if self.path == "/stall":
                self.send_header("Content-Length", "10")
                self.end_headers()
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(4)
            return
        if self.path == "/a.png":
            # Ignores Range and streams far more than the probe reads.
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            try:
                self.wfile.write(_PNG.getvalue())
                for _ in range(2000):
                    self.wfile.write(b"\0" * 65536)
            except OSError:
                pass
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf" if self.path == "/doc" else "text/html")
        self.send_header("Content-Length", "5")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b"%PDF-")

    do_GET = do_HEAD = _reply

    def log_message(self, *args: object) -> None:
        pass


def _serve(family: socket.AddressFamily, host: str) -> Iterator[int]:
    server_cls = type("Server", (ThreadingHTTPServer,), {"address_family": family, "daemon_threads": True})
    server = server_cls((host, 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()
    server.server_close()


@pytest.fixture
def port(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """A capture server on 127.0.0.1; every ``*.invalid`` host is pinned to it by the guard."""
    seen.clear()
    real = url_guard._resolve
    monkeypatch.setattr(
        url_guard,
        "_resolve",
        lambda host, p: [ipaddress.ip_address("127.0.0.1")] if host.endswith(".invalid") else real(host, p),
    )
    yield from _serve(socket.AF_INET, "127.0.0.1")


def _is_chrome_navigation(headers: dict[str, str]) -> bool:
    return (
        "Chrome/" in headers["user-agent"]
        and "python-httpx" not in headers["user-agent"]
        and headers["sec-fetch-mode"] == "navigate"
        and "sec-ch-ua" in headers
        and "upgrade" not in headers
        and "http2-settings" not in headers
        and "supacrawl" not in " ".join(headers.values()).lower()
    )


async def test_every_converted_path_presents_chrome(port: int) -> None:
    base = f"http://site.invalid:{port}"
    assert await fetch_static(f"{base}/page", timeout_ms=5000)
    from supacrawl.discovery.robots import fetch_robots  # imported late: robots and crawl import each other

    await fetch_robots(base)
    assert await detect_pdf_content_type(f"{base}/doc")
    assert await download_pdf(f"{base}/doc") == b"%PDF-"

    assert len(seen) == 4
    for headers in seen:
        assert _is_chrome_navigation(headers), headers


async def test_a_redirect_is_pinned_per_hop_and_reports_its_logical_url(port: int) -> None:
    result = await fetch_static(f"http://first.invalid:{port}/hop", timeout_ms=5000)

    assert result is not None
    assert result.url == f"http://second.invalid:{port}/page"
    assert [h["host"] for h in seen] == [f"first.invalid:{port}", f"second.invalid:{port}"]


async def test_caller_headers_join_chromes_own(port: int) -> None:
    await fetch_static(
        f"http://site.invalid:{port}/page",
        timeout_ms=5000,
        accept_language="en-AU,en;q=0.9",
        headers={"Authorization": "Bearer t"},
    )

    assert seen[0]["accept-language"] == "en-AU,en;q=0.9"
    assert seen[0]["authorization"] == "Bearer t"
    assert seen[0]["accept"].startswith("text/html,application/xhtml+xml")


async def test_environment_proxies_cannot_unpin(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")

    assert await fetch_static(f"http://site.invalid:{port}/page", timeout_ms=5000)


async def test_an_ipv6_pin_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    if not socket.has_ipv6:
        pytest.skip("no IPv6")
    monkeypatch.setattr(url_guard, "_resolve", lambda host, p: [ipaddress.ip_address("::1")])
    for server_port in _serve(socket.AF_INET6, "::1"):
        assert await fetch_static(f"http://six.invalid:{server_port}/page", timeout_ms=5000)


async def test_an_encoded_body_is_decoded_once(port: int) -> None:
    result = await fetch_static(f"http://site.invalid:{port}/gz", timeout_ms=5000)

    assert result is not None
    assert result.html == "<html>" + "x" * 1000 + "</html>"


async def test_a_probe_stops_reading_once_it_has_the_size(port: int) -> None:
    base = f"http://site.invalid:{port}"
    started = time.perf_counter()
    [detail] = await measure_images(f'<img src="{base}/a.png">', base)

    assert (detail.width, detail.height) == (640, 480)
    assert time.perf_counter() - started < 5
    assert _is_chrome_navigation(seen[0])


async def test_browser_client_is_the_public_guarded_fetch(port: int) -> None:
    async with browser_client(timeout=5) as client:
        response = await url_guard.guarded_request(client, "GET", f"http://site.invalid:{port}/page", strict=False)

    assert response.status_code == 200
    assert _is_chrome_navigation(seen[0])


@pytest.mark.parametrize("path", ["/slow", "/stall"])
async def test_a_streamed_fetch_honours_the_read_timeout(port: int, path: str) -> None:
    started = time.perf_counter()
    async with browser_client(timeout=httpx.Timeout(0.3)) as client:
        with pytest.raises(httpx.ReadTimeout):
            async with url_guard.guarded_stream(
                client, "GET", f"http://site.invalid:{port}{path}", strict=False
            ) as response:
                await response.aread()

    assert time.perf_counter() - started < 3


async def test_the_identity_is_the_current_chrome_on_a_first_load(port: int) -> None:
    await fetch_static(f"http://site.invalid:{port}/page", timeout_ms=5000)

    headers = seen[0]
    assert f"Chrome/{CHROME_MAJOR}.0.0.0" in headers["user-agent"]
    assert f'"Google Chrome";v="{CHROME_MAJOR}"' in headers["sec-ch-ua"]
    assert "image/apng,image/jxl," in headers["accept"]
    assert "cache-control" not in headers


@pytest.mark.parametrize(
    ("major", "expected"),
    [
        (152, '"Chromium";v="152", "Not?A_Brand";v="24", "Google Chrome";v="152"'),
        (138, '"Not)A;Brand";v="8", "Chromium";v="138", "Google Chrome";v="138"'),
    ],
)
def test_sec_ch_ua_follows_chromiums_grease_rule(major: int, expected: str) -> None:
    assert _sec_ch_ua(major) == expected
