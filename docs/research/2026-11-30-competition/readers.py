"""Reader-level arms: each reader turns one URL into text, one task at a time.

    python readers.py READER tasks.yaml OUTDIR      # READER: supacrawl | crawl4ai | jina | trafilatura | firecrawl

Writes OUTDIR/reader-READER.json (per task: ok, chars, seconds, anchors, load) and OUTDIR/text/READER/<id>.md.
supacrawl runs in the repo's venv; the others in a scratch venv (see README). Fetch tasks only.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx
import yaml

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


async def supacrawl(urls_q: asyncio.Queue):
    from supacrawl.services.scrape import ScrapeService

    svc = ScrapeService()

    async def one(url: str, kind: str) -> str:
        r = await svc.scrape(
            url,
            formats=["markdown"],
            only_main_content=True,
            parse_pdf="auto" if kind == "pdf" else None,
            http_first=True,
            timeout=30000,
        )
        if not r.success or r.data is None:
            raise RuntimeError(r.error or "failed")
        return r.data.markdown or ""

    return one, svc.close


async def trafilatura(_):
    import trafilatura as tf

    client = httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": UA})

    async def one(url: str, kind: str) -> str:
        if kind == "pdf":
            raise RuntimeError("trafilatura reads HTML only")
        r = await client.get(url)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}")
        out = tf.extract(r.text, url=url, output_format="markdown", include_tables=True, include_links=False)
        if not out:
            raise RuntimeError("no content extracted")
        return out

    return one, client.aclose


async def jina(_):
    client = httpx.AsyncClient(timeout=90, headers={"X-Return-Format": "markdown", "Accept": "text/plain"})
    last = [0.0]

    async def one(url: str, kind: str) -> str:
        wait = last[0] + 3.1 - time.monotonic()  # keyless: 20 requests a minute
        if wait > 0:
            await asyncio.sleep(wait)
        last[0] = time.monotonic()
        r = await client.get("https://r.jina.ai/" + url)
        if r.status_code >= 400 or not r.text.strip():
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:120]}")
        return r.text

    return one, client.aclose


async def crawl4ai(_):
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig, DefaultMarkdownGenerator
    from crawl4ai.content_filter_strategy import PruningContentFilter

    crawler = AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False))
    await crawler.start()
    cfg = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        page_timeout=30_000,
        markdown_generator=DefaultMarkdownGenerator(content_filter=PruningContentFilter()),
        verbose=False,
    )

    async def one(url: str, kind: str) -> str:
        r = await crawler.arun(url, config=cfg)
        md = ""
        if r.markdown is not None:
            md = getattr(r.markdown, "fit_markdown", None) or str(r.markdown)
        if not r.success or not md.strip():
            raise RuntimeError(r.error_message or "no content extracted")
        return md

    return one, crawler.close


async def firecrawl(_):
    base = os.getenv("FIRECRAWL_API_URL", "http://localhost:3002").rstrip("/")
    client = httpx.AsyncClient(timeout=120)

    async def one(url: str, kind: str) -> str:
        body = {"url": url, "formats": ["markdown"], "onlyMainContent": True, "timeout": 60_000}
        if kind == "pdf":
            body["parsers"] = ["pdf"]
        r = await client.post(f"{base}/v2/scrape", json=body)
        p = r.json()
        md = (p.get("data") or {}).get("markdown") or ""
        if r.status_code >= 400 or not p.get("success") or not md.strip():
            raise RuntimeError(p.get("error") or f"HTTP {r.status_code}: no content")
        return md

    return one, client.aclose


READERS = {f.__name__: f for f in (supacrawl, trafilatura, jina, crawl4ai, firecrawl)}


def anchors_hit(text: str, anchors: list[str]) -> bool:
    low = text.lower()
    return all(a.lower() in low for a in anchors)


async def main(name: str, tasks_path: str, out: str) -> None:
    tasks = [t for t in yaml.safe_load(Path(tasks_path).read_text())["tasks"] if t["kind"] != "search"]
    outdir = Path(out)
    (outdir / "text" / name).mkdir(parents=True, exist_ok=True)
    one, close = await READERS[name](None)
    results = {}
    for t in tasks:
        load = Path("/proc/loadavg").read_text().split()[0]
        t0 = time.monotonic()
        try:
            text, err = await asyncio.wait_for(one(t["url"], t["kind"]), 120), None
        except Exception as e:  # a reader's failure is the measurement
            text, err = "", f"{type(e).__name__}: {e}"[:200]
        secs = round(time.monotonic() - t0, 2)
        (outdir / "text" / name / f"{t['id']}.md").write_text(text)
        results[t["id"]] = {
            "ok": bool(text.strip()),
            "error": err,
            "chars": len(text),
            "tokens_est": len(text) // 4,
            "seconds": secs,
            "anchors_reached": anchors_hit(text, t["anchors"]),
            "load1": load,
        }
        print(name, t["id"], results[t["id"]], flush=True)
    await close()
    (outdir / f"reader-{name}.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:4]))
