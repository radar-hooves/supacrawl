"""Agent-level arms: a headless Claude Code session per task, one tool set per arm, no household config.

    python agents.py ARM tasks.yaml OUTDIR [task-id ...]     # ARM: W | S | F

W: WebFetch + WebSearch only.  S: supacrawl's MCP server run locally (stdio) from the repo's venv.
F: a Firecrawl MCP server (needs FIRECRAWL_API_URL, e.g. a self-hosted stack; skipped otherwise).
Env: CC_MODEL (default claude-sonnet-5-5), CC_CONFIG_DIR (a Claude config dir that holds a login; default ~/.claude),
SUPACRAWL_MCP (path to the supacrawl-mcp script), SEARXNG_URL (supacrawl's search backend).
Writes OUTDIR/agent-ARM.json (no page bodies) and OUTDIR/raw/ARM-<id>.jsonl (the stream; keep it out of git).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

MODEL = os.getenv("CC_MODEL", "claude-sonnet-5-5")
SYSTEM = (
    "Answer from what the web tools return, never from memory. Be brief: at most three sentences "
    "stating the specific facts asked. If the tools could not reach the page or result, say so."
)


def prompt_for(t: dict) -> str:
    if t["kind"] == "baseline":
        return "Reply with the single word ok."
    if t["kind"] == "search":
        return f"Search the web for: {t['query']}\n\nThen answer: {t['question']}"
    return f"Read this page: {t['url']}\n\nThen answer: {t['question']}"


def arm_flags(arm: str, tmp: Path) -> list[str]:
    if arm == "W":
        return ["--tools", "WebFetch,WebSearch", "--strict-mcp-config"]
    cfg = tmp / "mcp.json"
    if arm == "S":
        env = {
            k: os.environ[k]
            for k in ("SEARXNG_URL", "PLAYWRIGHT_BROWSERS_PATH", "SUPACRAWL_CAMOUFOX_LIBS")
            if k in os.environ
        }
        server = {"command": os.environ["SUPACRAWL_MCP"], "args": [], "env": env}
        name = "supacrawl"
    else:
        server = {
            "command": "npx",
            "args": ["-y", "firecrawl-mcp"],
            "env": {"FIRECRAWL_API_URL": os.environ["FIRECRAWL_API_URL"], "FIRECRAWL_API_KEY": "local"},
        }
        name = "firecrawl"
    cfg.write_text(json.dumps({"mcpServers": {name: server}}))
    return ["--tools", "", "--strict-mcp-config", "--mcp-config", str(cfg)]


def result_text(block: dict) -> str:
    c = block.get("content")
    if isinstance(c, str):
        return c
    return "".join(x.get("text", "") for x in c or [] if isinstance(x, dict))


def run_task(arm: str, t: dict, outdir: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "OTEL_"))}
    env["CLAUDE_CONFIG_DIR"] = os.getenv("CC_CONFIG_DIR", str(Path.home() / ".claude"))
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    with tempfile.TemporaryDirectory(prefix="cc-arm-") as d:  # an empty scratch cwd outside every repo
        cmd = [
            "claude",
            "-p",
            "--setting-sources",
            "",
            "--model",
            MODEL,
            "--no-session-persistence",
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            "bypassPermissions",
            "--append-system-prompt",
            SYSTEM,
            *arm_flags(arm, Path(d)),
            "--",
            prompt_for(t),
        ]
        load = Path("/proc/loadavg").read_text().split()[0]
        t0 = time.monotonic()
        try:
            p = subprocess.run(
                cmd, cwd=d, env=env, capture_output=True, text=True, timeout=420, stdin=subprocess.DEVNULL
            )
            out, timed_out = p.stdout, False
        except subprocess.TimeoutExpired as e:
            out, timed_out = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), True
        secs = round(time.monotonic() - t0, 1)
    (outdir / "raw").mkdir(exist_ok=True)
    (outdir / "raw" / f"{arm}-{t['id']}.jsonl").write_text(out)
    calls, delivered, answer, usage, cost, tool_text = [], 0, "", {}, None, ""
    names = {}
    for line in out.splitlines():
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if j.get("type") == "assistant":
            for b in j["message"]["content"]:
                if b.get("type") == "tool_use":
                    calls.append(b["name"])
                    names[b["id"]] = b["name"]
        elif j.get("type") == "user" and isinstance(j["message"].get("content"), list):
            for b in j["message"]["content"]:
                if b.get("type") == "tool_result":
                    s = result_text(b)
                    delivered += len(s)
                    tool_text += s
        elif j.get("type") == "result":
            answer, usage, cost = j.get("result", ""), j.get("usage", {}), j.get("total_cost_usd")
    return {
        "arm": arm,
        "answer": answer,
        "timed_out": timed_out,
        "seconds": secs,
        "load1": load,
        "tool_calls": len(calls),
        "tools": calls,
        "tool_result_chars": delivered,
        "tool_result_tokens_est": delivered // 4,
        "usage": {
            k: usage.get(k)
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        },
        "cost_usd": cost,
        "anchors_reached": bool(t["anchors"]) and all(a.lower() in tool_text.lower() for a in t["anchors"]),
    }


if __name__ == "__main__":
    arm, tasks_path, out = sys.argv[1:4]
    only = set(sys.argv[4:])
    outdir = Path(out)
    outdir.mkdir(parents=True, exist_ok=True)
    tasks = [t for t in yaml.safe_load(Path(tasks_path).read_text())["tasks"] if not only or t["id"] in only]
    results = {}
    # one no-op prompt first: the usage figures of an empty task are the arm's fixed context cost (tool schemas)
    tasks.insert(0, {"id": "baseline", "kind": "baseline", "anchors": []})
    for t in tasks:
        results[t["id"]] = run_task(arm, t, outdir)
        r = results[t["id"]]
        print(
            arm,
            t["id"],
            r["seconds"],
            r["tool_calls"],
            r["tool_result_tokens_est"],
            r["anchors_reached"],
            r["answer"][:100].replace("\n", " "),
            flush=True,
        )
    (outdir / f"agent-{arm}.json").write_text(json.dumps(results, indent=1))
