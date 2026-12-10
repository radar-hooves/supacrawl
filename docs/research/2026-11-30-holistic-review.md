# Holistic review: supacrawl, 30/11/2026

| | |
| --- | --- |
| Repo | radar-hooves/supacrawl |
| Date | 30/11/2026 |
| Commit reviewed | `63d11a6c072b151c15ded4f3045390943b98c9af` |
| Issue | radar-hooves/supacrawl#200 |
| Read by | Purpose: Fable, Gemini (Pro seat); Elegance: Fable, Gemini (Pro seat); Instances: Sonnet; Competition: Sonnet, judged blind by Gemini (Pro seat); checker: Sonnet |

The deployment and usage evidence behind this page (which callers, which hosts, which logs) is on #200's thread; this page carries the verdict, the decisions and the findings about the code.

## Verdict: Refactor, in two places

The promises hold: 87% of production scrapes in 30 days succeeded, and on a fixed set of 22 real-use tasks supacrawl gave the best-judged answers of the eight tools tried (below). The faults do not hold still. 23 of the month's 29 fixes were design faults, and the checked live faults below cluster in the two structures the first review named and left as packages: configuration (three typed settings objects and 68 raw environment reads across 23 files, which disagree at runtime) and the scrape options path (27 options re-listed by hand at every hop, so one gets dropped). Neither package was started, and the faults kept arriving one at a time.

So: one settings model, then one options object and one pipeline, each a module at a time behind tests that pin today's behaviour. Everything else carries on as single-module packages.

**His 30,000-foot question.** The second instance is not a copy of the repo: it is the same container image with six environment keys different, which is already the "configure it differently, don't clone it" shape he asked about. What supacrawl cannot do is hold two policies in one process, because its policy is read from the process environment. One instance with the policy picked per caller at the gateway would remove one container but add a header path, a middleware, fail-closed handling for callers that bypass the gateway, and give up process isolation (no LLM endpoint or strip list in reach, a separate browser pool, a 1 GB memory cap). Neither shape fences the network: both sit on the same bridge, so the guard in code is the only fence either way. The cheaper shape is the one that exists. The real question is whether the second instance should exist at all: it has had no caller since it was built (decision 1).

## Decisions that are his

1. **The strict second instance: put its intended caller on it, or delete it.** It was built on 23/10 for an untrusted-caller agent in another of his projects, so that agent could search and fetch without reaching private addresses or running page scripts. That agent was never wired to it, and in its log window it has served no call but a health probe, which fails every 15 minutes. Wiring it is a change in that agent's project (its MCP list, its tool allowance and a gateway admission row scoped to the strict route); the instance itself needs nothing. Deleting it is one compose row and its route, and nothing else breaks. Recommended: wire it, since his own words on 30/11 are that the agent exists to have supacrawl for general search. **Open**
2. **Captcha solving: cut it, or keep it and route it through the main pipeline.** The optional paid 2Captcha solver has been in since the first release, about 740 lines, is switched off in every deployment, has no asker since, and returns results with no quality verdict and no telemetry because it bypasses the main pipeline. Cutting it breaks `--solve-captcha` and `CAPTCHA_API_KEY` for any outside user and matches both his 22/11 ruling on the `agent` command (same profile) and the product decision to accept the anti-bot ceiling rather than run a CAPTCHA farm. Keeping it means rebuilding it as a hook inside the page lifecycle so it gets quality, formats and telemetry. Recommended: cut. **Open**

## Since the last review

The 10/11 review's three product decisions were all ruled on 22/11/2026 and carried out in `344ef11`: the README promises the MCP server from the maintainer's container image, the `agent` command is gone, and the config-schema endpoint is gone. None is re-asked here. Its packages are mostly not started: the release to PyPI, the honest verdict for infrastructure failures, the health probe's search load, the real-page corpus, the one-ladder and options-model refactors, and the settings fold.

Targets set on 10/11 against foreman `keys`, read 30/11/2026 09:40 AEST:

| Key | Target | Actual (W46 / W47 / W48) | Met |
| --- | --- | --- | --- |
| deploys | none | 4 / 6 / 4 | no target |
| lead_median_min | ≤ 60 every week | 2.5 / 11.5 / 19 | met (rising) |
| change_failure_rate | ≤ 10% over the four weeks before the review | W45–W48: 2 of 17 = 11.8%; since the target was set: 1 of 14 = 7.1% | missed by one deploy over four weeks; met since set |
| red_main_runs | 0 a week | 2 / 0 / 0 | met since W47 |
| restore_median_min | ≤ 60 | 1,628.8 / – / – | missed (one 27-hour red main) |
| fixes | falling week on week, at or under features | 11 / 4 / 4 against 0 / 1 / 0 | missed |
| features | none | 0 / 1 / 0 | no target |

## Findings

Checked ones only. Verdicts are the checking lane's against the pinned commit, each reproduced or read at the file:line given; C confirmed, P partly. The full table, with the refuted and unchecked claims, is on #200.

### Live faults (all reproduced)

- **A caller's `timeout` is ignored on a shared browser** (C). MCP and REST share one browser; `fetch_page` takes no timeout and navigates with the browser's own (`services/browser.py:1465-1486`, `:1570`). `scrape(timeout=2000)` navigated with 60000. In since the first release.
- **`scrape --max-age` ignores `SUPACRAWL_CACHE_DIR`** (C), and so do crawl and MCP crawl: each passes `CacheManager.DEFAULT_CACHE_DIR` (`cli/scrape.py:437-441`, `cli/crawl.py:238`, `mcp/tools/crawl.py:204`).
- **Checking whether Camoufox is installed would download it** (C): `camoufox_path(download_if_missing=True)` is the default. **The Chromium check ignores the revision an engine needs** (C, `browser.py:469-485`): Patchright read available, then failed to launch.
- **A browser that cannot launch is reported as `empty`** with a "larger wait_for" hint, not as an infrastructure failure (C; `scrape.py:1586-1609`). A stalled connection costs two page timeouts and gets the hint "use a higher timeout", naming the value in use (P: unresolvable and unrouted hosts fail in seconds).
- **Health and the capabilities resource report from a different settings object than the services run on** (C): with a store setting `timeout=5000, locale=de-DE`, the services ran with both, health reported `60000 en-US`. **The LLM resource reports "configured" with no LLM** (C).
- **The CLI ignores `SUPACRAWL_TIMEOUT`, `SUPACRAWL_ENGINE`, `SUPACRAWL_STEALTH`, `SUPACRAWL_SOLVE_CAPTCHA` and the config store** (C): no CLI command calls `load_config()`, and `--timeout` defaults to 60000. `escalate` and `only_main_content` have no reader anywhere; `wait_until` from the store is never passed (C; docs/configuration.md lines 55 and 58 list them as live).
- **Crawl is a shared singleton that rewrites its own fields per call** (C; `services/crawl.py:203-204`, `registry.py:193`): two overlapping crawls ran with the later one's formats. Its scrape phase is sequential and its `concurrency` reaches only map.
- **Map renders every discovered URL in a browser for its title, even with `sitemap="only"`, and builds a browser per URL when none is shared** (C); `ignore_cache` is never read.
- **`LLMClient.close()` leaves the Ollama client open** (C; `llm/client.py`).
- **REST returns 200 with `success:false` where its reference says 400, 404 or 429; a validation error leaks a local file path; `/extract` drops `scrapeOptions`; `/supacrawl/health` reports healthy without checking anything** (C). Whether the fix is code or the reference is a package question: Firecrawl's own envelope decides it.
- **CLI stdout fails for most formats without `-o`** (P): `html`, `rawHtml`, `links`, `linkDetails`, `images` and `branding` exit 1 with nothing on stdout; `summary` prints the markdown. A failed scrape with `-o` writes no file, and a crawl of a dead host exits 0.
- **"Drop-in for Firecrawl clients" is false at the paths** (C): `/v1/...` and `/v2/...` return 404; only unprefixed paths exist.
- **The captcha path skips the main pipeline** (C): no quality, no telemetry, most formats dropped, and its page scripts run without the script-blocking check (`scrape.py:3008-3036`, `captcha.py:452,478,498`). Decision 2.

### Promises and documents

- **The public release is 29 days and 48 commits behind** (C): PyPI's latest is 2026.11.4 (01/11); everything since, the boundary fix in `82721e1` among it, reaches only the maintainer's image.
- **P01 still describes the June product** (C): it lists the deleted Agent module (`P01:44`) and MCP zero-config as a primary metric (`P01:66`), and `features/agent/` still exists. The PRD rewrite was ruled on 06/11; his sentence for it came on 22/11; the rewrite was not done.
- **The packaged skill still teaches the deleted `supacrawl agent`, `--max-depth` and glob patterns** (C, `resources/SKILL.md:66-75`); `llms.txt:3-4` still lists an MCP server in the one install; `mcp/prompts.py:438-439` contradicts the extract and summary tools; `docs/configuration.md` says three settings are read at runtime (13 or more now); `README.md:72` links a gitignored directory.
- **The health probe is 45% of all search traffic** (C): 2,642 of 5,898 search events in 30 days are its own query, because the fleet probe calls `supacrawl_health` with `verify_search` left on.
- **`quality.tried` omits the HTTP rung** (P), so "every strategy that ran" is not true for HTTP-first results. **Strategy memory** does not seed `only_main_content`, cannot remember the fourth rung, merges the HTTP and Playwright champions, and lives in the container's writable layer, so a recreate loses it (P).

### Shape (question 3: configurable per instance?)

- **An instance is already pure configuration** (C): one image, environment and command per container, and `SUPACRAWL_OUTPUT_FILTER=module:callable` as the one seam that takes code. What an instance cannot configure: its tool list (the strict instance advertises extract and summary with no LLM, `mcp/wiring.py:65-79`), and anything in-process, because `create_supacrawl_services()` and `create_app()` take no config object and the guards read the environment at call time.
- **Still three typed settings systems** (C/P): `SupacrawlConfig` with `SupacrawlSecrets` and the TOML store, `SupacrawlSettings` (which duplicates 13 scrape and search fields the services never read), and `LLMConfig`, beside 68 raw `os.getenv`/`os.environ` reads in 23 files and three `.env` readers. The fold the first review directed has not happened.
- **`services/scrape.py`, 3,047 lines** (C): `scrape()` is 642 lines with 27 parameters; the same options are re-declared at four inner hops and re-listed when an escalation builds a new `ScrapeService` (`:1165-1215`). The 60000 default is restated in a dozen places, so the config model's own default is never what a request uses.
- **Smaller duplications** (C/P): two `validate_url`s (the 15/11 fix reached one), a second summariser inside `scrape.py` without `think=False`, nine BeautifulSoup parses of one page on a six-format scrape, `au-en` hardcoded in DuckDuckGo, residue of the 22/11 cuts (`mcp/wiring.py:60-62`, `registry.py:9-11`, `resources.py:215-218`, the `x-ui` metadata and `supacrawl config schema`).

### Competition (question 4)

The standing harness, task set and results are in `docs/research/2026-11-30-competition/`. 22 tasks (16 fetches, four of them bot-walled, and six searches) drawn from the household's real use in the last 30 days by domain class; every agent arm is headless Claude Code on `claude-sonnet-5-5` with only that arm's tools; reader arms give each reader's output to the same model. 146 answers judged blind (mean of correct, complete and supported, 0 to 5) by Gemini.

| Arm | Judged score | Answered (correct ≥ 3) | Tokens delivered, mean / median | Median wall s | Walled reached | Load |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Claude Code + supacrawl MCP | **4.71** | 20 / 22 | 2,529 / 1,880 | 10.6 | 2 of 4 | 13–37 |
| Claude Code + WebFetch, WebSearch | 4.53 | 20 / 22 | 326 / 194 | 7.3 | 3 of 4 | 10–13 |
| Claude Code + Firecrawl MCP (self-hosted) | 3.70 | 13 / 22 | 2,790 / 2,141 | 9.2 | 3 of 4 | 15–25 |
| supacrawl (reader) | **4.77** | 15 / 16 | 21,844 / 7,733 | 7.2 | 3 of 4 | 34–39 |
| Jina Reader (keyless) | 4.69 | 15 / 16 | 43,185 / 10,174 | 4.4 | 3 of 4 | 14–20 |
| Firecrawl (reader) | 4.48 | 14 / 16 | 23,570 / 6,196 | 2.8 | 2 of 4 | 21–30 |
| Crawl4AI | 4.38 | 13 / 16 | 37,288 / 4,156 | 2.5 | 2 of 4 | 20–23 |
| trafilatura | 3.40 | 8 / 16 | 10,832 / 541 | 0.3 | 1 of 4 | 14–15 |

Timings compare within this table only; the host was loaded throughout, supacrawl's reader run most of all.

- **We are still ahead on answers.** supacrawl's MCP arm out-scored WebFetch on a JavaScript documentation page WebFetch could not read, a PDF, a government site behind a bot manager and a video page; WebFetch out-scored it on a research article (5 against 3), and narrowly on an FAQ page and one search. Cost for the 22 tasks was about the same ($0.60 against $0.66); Firecrawl's MCP cost twice either and scored lowest.
- **Where we lose:**
  - *Context tokens.* WebFetch delivers about 8 times fewer tokens, because its result is a small model's summary of the page (whose cost is hidden from the count). What would close it: a tighter default bound on `supacrawl_scrape` output and the `section`/`query` paths the caller already has, and a smaller per-session tool-schema load (direction measured, exact figure unchecked).
  - *A research article on PubMed Central.* supacrawl's library failed with `Page.content: page is navigating` and its MCP session read a bot challenge; Jina returned it. A supacrawl fault to fix at its source.
  - *A forum behind a CAPTCHA.* Both supacrawl's MCP arm and WebFetch failed it; supacrawl's library run returned it, so the gap is between the two supacrawl paths.
  - *Speed.* Jina, Firecrawl and Crawl4AI return pages two to three times faster at lower load; supacrawl's ladder and quality work is the price.
- **Adoption:** none. Firecrawl's MCP is worse and heavier; Jina keeps more chrome at twice the tokens. Not run, for want of a key: Brave, Tavily, Exa and Jina search.

## Next review's targets

| Key | Starts from | Target |
| --- | --- | --- |
| deploys | 4 (W48) | none: a library ships when a consumer needs it |
| lead_median_min | 19 (W48) | ≤ 60 every week |
| change_failure_rate | 11.8% (W45–W48) | ≤ 10% over the four weeks before the review |
| red_main_runs | 0 (W47, W48) | 0 a week |
| restore_median_min | 1,628.8 (W46) | ≤ 60 |
| fixes | 4 against 0 features (W48) | falling week on week, and at or under features |
| features | 0 (W48) | none |
| competition (standing) | supacrawl MCP 4.71 against WebFetch 4.53; walled 2 of 4 | at or above WebFetch's score, walled 3 of 4 or better, on the same task set |

## Reads

All on #200: the numbers (keys, fixes classed by cause, usage), and each lens's read as foreman posted it: Instances, Purpose (Fable), Purpose (Gemini), Elegance (Fable), Elegance (Gemini), Competition, and the checker's table. A Gemini purpose read's competitor figures were refuted against `docs/benchmark.md` and are not used here.
