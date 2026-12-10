# Competition lens

Standing lens of every supacrawl holistic review: are we still beating Claude Code's own WebFetch/WebSearch and the field? 22 tasks (16 fetch, 6 search), run through every arm, answers judged blind by another lab.

## Arms

| Arm | What runs | Tasks |
| --- | --- | --- |
| agent W | headless Claude Code, only `WebFetch` + `WebSearch` | all 22 |
| agent S | headless Claude Code, only supacrawl's MCP server (stdio, this checkout's venv, SearXNG chain) | all 22 |
| agent F | headless Claude Code, only `firecrawl-mcp` against a self-hosted Firecrawl | all 22 |
| reader supacrawl / jina / crawl4ai / trafilatura / firecrawl | the reader's own output, then the same model answers from it | 16 fetch |

Every agent arm: same model (`CC_MODEL`, 2026-11-30: `claude-sonnet-5-5`), an empty scratch cwd, `--setting-sources ''`, `--strict-mcp-config`, `--tools` restricted, no household MCP, no hooks. Per task it records the final answer, tool-result size (chars/4 = tokens delivered into the session), wall time, tool calls, usage, whether the walled page's anchors appeared in delivered content, host load. A no-op `baseline` prompt per arm records its fixed context cost (tool schemas). Reader arms record output size, wall time, anchors, load; the answer step caps content at 500k chars.

Not run (no credential vended to this session, nothing minted): Brave, Tavily, Exa, Jina search (`s.jina.ai` needs `JINA_API_KEY`). Add them as arms when a key is vended.

## Task set (`tasks.yaml`)

Drawn 30/11/2026 from Loki `{service_name="supacrawl-mcp"} | json | kind=~"scrape|search"`, one query per day, 30 days: 5,246 scrape events over 1,279 domains, 6,271 searches (2,523 distinct `query_hash`es). Telemetry carries domains only, so a task is a stable generic public page on a high-volume domain class (docs, arXiv, raw GitHub, Wikipedia, vendor support, government, JSON APIs), plus the domains with the highest failure rates for the bot-walled tasks (video, a forum, PubMed Central, a government site). Search queries are generic queries of the household's real search classes (docs, papers, facts, API, protocol, release); real queries are hashed. The Claude Code event stream in Loki carries no tool inputs. Dropped: retail, health, money, legal, employment, household domains. No transcript was read. `volatile: true` tasks need `must_contain` re-verified each run.

## Re-run

```bash
# once: scratch readers venv, and a browsers dir holding every Chromium revision the ladders ask for (docs/development/testing.md)
uv venv /tmp/cc-readers --python 3.12 && uv pip install --python /tmp/cc-readers/bin/python crawl4ai trafilatura httpx pyyaml
# once: self-hosted Firecrawl from its repo: swap the three `build:` lines for ghcr.io/firecrawl/{firecrawl,playwright-service:latest,nuq-postgres:latest},
#   .env = USE_DB_AUTHENTICATION=false, then: docker compose -p cc-firecrawl up -d nuq-postgres redis rabbitmq playwright-service api   (port 3002)
OUT=<scratch dir>; T=docs/research/2026-11-30-competition/tasks.yaml; D=docs/research/2026-11-30-competition
export PLAYWRIGHT_BROWSERS_PATH=<dir above> SEARXNG_URL=<a SearXNG> SUPACRAWL_MCP=$PWD/.venv/bin/supacrawl-mcp FIRECRAWL_API_URL=http://localhost:3002
export CC_CONFIG_DIR=<a Claude config dir with a login>
for a in W S F; do .venv/bin/python $D/agents.py $a $T $OUT; done
for r in trafilatura jina crawl4ai firecrawl; do /tmp/cc-readers/bin/python $D/readers.py $r $T $OUT; done
.venv/bin/python $D/readers.py supacrawl $T $OUT
/tmp/cc-readers/bin/python $D/answer-readers.py $T $OUT
python3 $D/judge.py packet $T $OUT          # judge-packet.txt (to the judge) + judge-key.json (never to the judge)
# judge: foreman agent(model='google/carbon', fallback 'google/argon'), packet inlined in the task; JSON reply -> REPLY.json
python3 $D/judge.py summary $T $OUT REPLY.json YYYY-MM-DD    # -> results-YYYY-MM-DD.json
docker compose -p cc-firecrawl down -v      # tear the stack down
```

Read `cat /proc/loadavg` beside each run (recorded per task). Timings compare within one run only. Anchors are necessary, not sufficient: a "walled page reached" needs anchors present AND a judged correct >= 3.

## Caveats

- WebFetch's tool result is already a small-model summary of the page, so its "tokens delivered" are tiny and its extra model call is not in the figure; compare its `usage`/cost too.
- Agent S/F pay a fixed per-session cost for tool schemas (the baseline); agent W pays almost none.
- A nested foreman dispatch is refused at depth 2, so the judge dispatch may need the orchestrating lane to run it.
