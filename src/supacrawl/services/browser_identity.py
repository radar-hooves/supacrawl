"""Every non-browser fetch presents an ordinary Chrome on the wire.

curl_cffi's unpinned ``chrome`` target carries a Chrome's navigation header
order, TLS and HTTP/2 fingerprint, but its user agent and client hints name the
newest Chrome curl_cffi has a profile for, which trails the stable release.
:data:`CHROME_MAJOR` is the stable major the identity presents: bump it as Chrome
ships, once the TLS shape still matches. :class:`BrowserTransport` puts it under
``httpx`` so callers, the URL guard and their tests keep the httpx surface;
:func:`browser_client` is the client every fetch builds on.

The guard pins a hop by sending it to an IP-literal URL with the real hostname
in ``extensions["sni_hostname"]``. The transport turns that into curl's
``RESOLVE``: the URL keeps the hostname (Host, SNI and certificate checks stay
on it) and curl connects only to the pinned address. Each request gets a fresh
curl session, so no DNS cache or pooled connection from another hop can serve
it. Through a proxy ``RESOLVE`` does not apply: the proxy resolves the
hostname itself (see ``url_guard``).
"""

import asyncio
import ipaddress
from collections.abc import AsyncIterator
from typing import Any, cast

import httpx
from curl_cffi import CurlError, CurlHttpVersion, CurlOpt
from curl_cffi.requests import AsyncSession, Response
from curl_cffi.requests import exceptions as curl_errors
from curl_cffi.requests.session import HttpMethod

# renovate: datasource=custom.chrome-stable depName=chrome
CHROME_MAJOR = 159

_GREASE_CHARS = (" ", "(", ":", "-", ".", "/", ")", ";", "=", "?", "_")
_GREASE_VERSIONS = ("8", "99", "24")
_BRAND_ORDERS = ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))

# A first load of a page: no cache-control, and image/jxl after apng, as stock Chrome sends it.
_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,image/jxl,"
    "*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"
)


def _sec_ch_ua(major: int) -> str:
    """Chrome's ``sec-ch-ua`` for a major version, GREASE brand and brand order as Chromium derives them."""
    grease = f"Not{_GREASE_CHARS[major % 11]}A{_GREASE_CHARS[(major + 1) % 11]}Brand"
    brands = [
        (grease, _GREASE_VERSIONS[major % 3]),
        ("Chromium", str(major)),
        ("Google Chrome", str(major)),
    ]
    return ", ".join(f'"{name}";v="{version}"' for name, version in (brands[i] for i in _BRAND_ORDERS[major % 6]))


def _identity(major: int = CHROME_MAJOR) -> dict[str, str | None]:
    """The headers that name the Chrome and its first-load navigation; ``None`` drops curl's default."""
    return {
        "sec-ch-ua": _sec_ch_ua(major),
        "user-agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36",
        "accept": _ACCEPT,
        "cache-control": None,
    }


def _forwarded(headers: httpx.Headers) -> dict[str, str]:
    """The request's headers less httpx's own defaults, so curl supplies Chrome's in their place."""
    forwarded = {}
    for name, value in headers.items():
        lower = name.lower()
        if (
            lower in ("host", "connection", "accept-encoding")
            or (lower == "accept" and value == "*/*")
            or (lower == "user-agent" and value.startswith("python-httpx/"))
        ):
            continue
        forwarded[name] = value
    return forwarded


def _headers(request_headers: httpx.Headers) -> dict[str, str | None]:
    """Chrome's identity under whatever the caller set: the caller's header wins."""
    forwarded = _forwarded(request_headers)
    present = {name.lower() for name in forwarded}
    return {**{k: v for k, v in _identity().items() if k not in present}, **forwarded}


def _pinned(url: httpx.URL, sni_hostname: str | None) -> tuple[str, list[str]]:
    """The URL curl requests and its RESOLVE entries: the hostname back in the URL, the IP as the only address."""
    try:
        address = ipaddress.ip_address(url.host)
    except ValueError:
        return str(url), []
    if not sni_hostname or sni_hostname == url.host:
        return str(url), []
    port = url.port or (443 if url.scheme == "https" else 80)
    literal = f"[{address}]" if address.version == 6 else str(address)
    return str(url.copy_with(host=sni_hostname)), [f"{sni_hostname}:{port}:{literal}"]


def _httpx_error(exc: CurlError, request: httpx.Request) -> httpx.TransportError:
    if isinstance(exc, curl_errors.ConnectTimeout):
        return httpx.ConnectTimeout(str(exc), request=request)
    if isinstance(exc, curl_errors.Timeout):
        return httpx.ReadTimeout(str(exc), request=request)
    if isinstance(exc, curl_errors.ProxyError):
        return httpx.ProxyError(str(exc), request=request)
    if isinstance(exc, curl_errors.ConnectionError):  # DNS and TLS failures included
        return httpx.ConnectError(str(exc), request=request)
    return httpx.ReadError(str(exc), request=request)


class _CurlStream(httpx.AsyncByteStream):
    def __init__(
        self, session: AsyncSession, response: Response, request: httpx.Request, read_timeout: float | None
    ) -> None:
        self._session = session
        self._response = response
        self._request = request
        self._read_timeout = read_timeout

    async def __aiter__(self) -> AsyncIterator[bytes]:
        chunks = self._response.aiter_content().__aiter__()  # type: ignore[no-untyped-call]  # curl_cffi leaves it unannotated
        while True:
            try:
                chunk = await asyncio.wait_for(anext(chunks), self._read_timeout)
            except StopAsyncIteration:
                return
            except TimeoutError as exc:  # curl does not enforce the read timeout on a streamed body
                raise httpx.ReadTimeout("body stalled", request=self._request) from exc
            yield chunk

    async def aclose(self) -> None:
        await self._response.aclose()  # type: ignore[no-untyped-call]  # curl_cffi leaves it unannotated
        await self._session.close()


class BrowserTransport(httpx.AsyncBaseTransport):
    """Send httpx requests as Chrome, over curl_cffi, honouring the guard's pin.

    Args:
        proxy: Proxy URL for every request; the environment's proxy variables are ignored.
    """

    def __init__(self, *, proxy: str | None = None) -> None:
        self._proxy = proxy

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        headers = _headers(request.headers)
        url, resolve = _pinned(request.url, request.extensions.get("sni_hostname"))
        timeout = request.extensions.get("timeout", {}).get("read")
        body = await request.aread()

        session = AsyncSession(
            impersonate="chrome",
            # curl-impersonate otherwise offers an h2c upgrade over plain http, which no browser sends.
            http_version=CurlHttpVersion.V2TLS,
            proxy=self._proxy,
            trust_env=False,
            curl_options=cast(Any, {CurlOpt.RESOLVE: resolve}) if resolve else None,
        )
        try:
            # curl does not enforce the timeout on a streamed request, so the wait for headers is bounded here.
            response = await asyncio.wait_for(
                session.request(
                    cast(HttpMethod, request.method),
                    url,
                    headers=headers,
                    data=body or None,
                    timeout=timeout,
                    allow_redirects=False,
                    stream=True,
                ),
                timeout,
            )
        except CurlError as exc:
            await session.close()
            raise _httpx_error(exc, request) from exc
        except TimeoutError as exc:
            await session.close()
            raise httpx.ReadTimeout("no response in time", request=request) from exc

        # curl has already undone a content encoding; httpx must not decode it again.
        decoded = "content-encoding" in response.headers and request.method != "HEAD"
        return httpx.Response(
            status_code=response.status_code,
            headers=[
                (name, value)
                for name, value in response.headers.multi_items()
                if value is not None and not (decoded and name.lower() in ("content-encoding", "content-length"))
            ],
            stream=_CurlStream(session, response, request, timeout),
            request=request,
        )


def browser_client(
    *,
    timeout: float | httpx.Timeout = 30.0,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
) -> httpx.AsyncClient:
    """An httpx client that fetches as Chrome and never follows a redirect itself.

    Pass it to ``url_guard.guarded_request`` / ``guarded_stream`` for a guarded,
    pinned fetch. ``headers`` adds to or replaces Chrome's own, keeping its order.
    """
    return httpx.AsyncClient(
        transport=BrowserTransport(proxy=proxy),
        follow_redirects=False,
        timeout=timeout,
        headers=headers,
    )
