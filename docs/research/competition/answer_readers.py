"""Give each reader's output to the same model with the task's question, so every reader arm ends in a short answer.

    python answer_readers.py tasks.yaml OUTDIR      # after readers.py has filled OUTDIR/reader-*.json and OUTDIR/text/

Writes OUTDIR/answers-readers.json. The content is capped at CAP chars (flagged `truncated`); the reader's own size is
what readers.py recorded. Environment as agents.py (CC_MODEL, CC_CONFIG_DIR).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

MODEL = os.getenv("CC_MODEL", "claude-sonnet-5-5")
CAP = 500_000
SYSTEM = (
    "You are given the text a web reader extracted from a page. Answer from that text only, never from memory. "
    "Be brief: at most three sentences stating the specific facts asked. If the text does not contain the answer "
    "(an error, a block page, an empty page), say so."
)


def answer(question: str, text: str) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "OTEL_"))}
    env["CLAUDE_CONFIG_DIR"] = os.getenv("CC_CONFIG_DIR", str(Path.home() / ".claude"))
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    body = f"<page_text>\n{text[:CAP]}\n</page_text>\n\nQuestion: {question}"
    with tempfile.TemporaryDirectory(prefix="cc-ans-") as d:
        p = subprocess.run(
            [
                "claude",
                "-p",
                "--setting-sources",
                "",
                "--model",
                MODEL,
                "--no-session-persistence",
                "--tools",
                "",
                "--strict-mcp-config",
                "--output-format",
                "json",
                "--append-system-prompt",
                SYSTEM,
            ],
            input=body,
            cwd=d,
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
        )
    try:
        j = json.loads(p.stdout)
        return {"answer": j.get("result", ""), "cost_usd": j.get("total_cost_usd"), "truncated": len(text) > CAP}
    except ValueError:
        return {
            "answer": f"(answer step failed: {p.stdout[:100]} {p.stderr[:100]})",
            "cost_usd": None,
            "truncated": False,
        }


def main(tasks_path: str, out: str) -> None:
    outdir = Path(out)
    tasks = {t["id"]: t for t in yaml.safe_load(Path(tasks_path).read_text())["tasks"] if t["kind"] != "search"}
    jobs = []
    for f in sorted(outdir.glob("reader-*.json")):
        name = f.stem.removeprefix("reader-")
        for tid, r in json.loads(f.read_text()).items():
            jobs.append((name, tid, r["ok"]))

    def run(job):
        name, tid, ok = job
        if not ok:
            return name, tid, {"answer": "(the reader returned no content)", "cost_usd": 0, "truncated": False}
        return name, tid, answer(tasks[tid]["question"], (outdir / "text" / name / f"{tid}.md").read_text())

    res: dict = {}
    with ThreadPoolExecutor(4) as ex:
        for name, tid, a in ex.map(run, jobs):
            res.setdefault(name, {})[tid] = a
            print(name, tid, a["answer"][:90].replace("\n", " "), flush=True)
    (outdir / "answers-readers.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:3])
