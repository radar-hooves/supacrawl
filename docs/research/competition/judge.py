"""Blind-judge packet, ingest and summary.

    python judge.py packet  tasks.yaml OUTDIR            # -> OUTDIR/judge-packet.txt (labels only) + judge-key.json (keep apart)
    python judge.py summary tasks.yaml OUTDIR REPLY.json DATE   # -> results-DATE.json beside this file

REPLY.json is the judge's JSON: {task_id: {label: {"correct": 0-5, "complete": 0-5, "supported": 0-5}}}.
"""

from __future__ import annotations

import json
import random
import statistics as st
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).parent
CLIP = 1200


def collect(outdir: Path) -> dict[str, dict[str, dict]]:
    """arm -> task id -> {answer, tokens, seconds, anchors, load1}"""
    arms: dict[str, dict] = {}
    for f in sorted(outdir.glob("agent-*.json")):
        arm = "agent-" + f.stem.removeprefix("agent-")
        arms[arm] = {
            tid: {
                "answer": r["answer"],
                "tokens": r["tool_result_tokens_est"],
                "seconds": r["seconds"],
                "anchors": r["anchors_reached"],
                "load1": r["load1"],
                "tool_calls": r["tool_calls"],
                "usage": r["usage"],
                "cost_usd": r["cost_usd"],
            }
            for tid, r in json.loads(f.read_text()).items()
            if tid != "baseline"
        }
    ans = json.loads((outdir / "answers-readers.json").read_text())
    for f in sorted(outdir.glob("reader-*.json")):
        name = f.stem.removeprefix("reader-")
        arms["reader-" + name] = {
            tid: {
                "answer": ans[name][tid]["answer"],
                "tokens": r["tokens_est"],
                "seconds": r["seconds"],
                "anchors": r["anchors_reached"],
                "load1": r["load1"],
                "ok": r["ok"],
                "error": r["error"],
            }
            for tid, r in json.loads(f.read_text()).items()
        }
    return arms


def packet(tasks_path: str, out: str) -> None:
    outdir = Path(out)
    tasks = yaml.safe_load(Path(tasks_path).read_text())["tasks"]
    arms = collect(outdir)
    rng = random.Random()
    key, text = (
        {},
        [
            "You are judging answers to web-lookup questions. For each task you get the question, what a correct answer "
            "must contain, and several answers under neutral labels. Score EACH answer 0-5 on three axes:\n"
            "correct (the facts stated are right; 0 if wrong or if it says it could not find the answer),\n"
            "complete (every required item is present),\n"
            "supported (it states the facts plainly from what it read, without guessing, hedging away the answer or "
            "inventing detail).\n"
            "An honest 'could not read the page' is correct=0, complete=0 but supported=5. Judge the answers only; "
            "you cannot see the pages.\n"
            'Reply with JSON only, in your final message: {"<task id>": {"<label>": {"correct": n, "complete": n, '
            '"supported": n}, ...}, ...}\n'
        ],
    )
    for t in tasks:
        have = [(a, rs[t["id"]]["answer"]) for a, rs in arms.items() if t["id"] in rs]
        rng.shuffle(have)
        labels = [chr(65 + i) for i in range(len(have))]
        key[t["id"]] = {lab: a for lab, (a, _) in zip(labels, have, strict=True)}
        text.append(
            f"\n=== TASK {t['id']}\nQuestion: {t['question']}\nA correct answer must contain: {t['must_contain']}\n"
        )
        for lab, (_, ans) in zip(labels, have, strict=True):
            text.append(f"--- Answer {lab}\n{ans.strip()[:CLIP]}\n")
    (outdir / "judge-packet.txt").write_text("\n".join(text))
    (outdir / "judge-key.json").write_text(json.dumps(key, indent=1))
    print(len("\n".join(text)), "chars;", sum(len(v) for v in key.values()), "answers")


def summary(tasks_path: str, out: str, reply_path: str, date: str) -> None:
    outdir = Path(out)
    tasks = {t["id"]: t for t in yaml.safe_load(Path(tasks_path).read_text())["tasks"]}
    arms, key = collect(outdir), json.loads((outdir / "judge-key.json").read_text())
    reply = json.loads(Path(reply_path).read_text())
    per_task: dict[str, dict] = {a: {} for a in arms}
    for tid, labs in key.items():
        for lab, arm in labs.items():
            s = (reply.get(tid) or {}).get(lab)
            if not s:
                continue
            r = dict(arms[arm][tid])
            r["scores"] = s
            r["score"] = round((s["correct"] + s["complete"] + s["supported"]) / 3, 2)
            r["answer"] = r["answer"].strip()[:600]
            per_task[arm][tid] = r
    table = {}
    for arm, rs in per_task.items():
        if not rs:
            continue
        walled = [t for t in rs if tasks[t]["kind"] == "walled"]
        table[arm] = {
            "tasks_scored": len(rs),
            "mean_score_0_5": round(st.mean(r["score"] for r in rs.values()), 2),
            "tasks_answered_correct_ge_3": sum(r["scores"]["correct"] >= 3 for r in rs.values()),
            "tokens_delivered_mean": round(st.mean(r["tokens"] for r in rs.values())),
            "tokens_delivered_median": round(st.median(r["tokens"] for r in rs.values())),
            "wall_s_median": round(st.median(r["seconds"] for r in rs.values()), 1),
            "walled_reached": f"{sum(rs[t]['anchors'] and rs[t]['scores']['correct'] >= 3 for t in walled)} of {len(walled)}",
            "load1_range": f"{min(float(r['load1']) for r in rs.values())}-{max(float(r['load1']) for r in rs.values())}",
        }
    (HERE / f"results-{date}.json").write_text(
        json.dumps(
            {
                "date": date,
                "judge_scale": "mean of correct, complete, supported, each 0-5",
                "arms": table,
                "tasks": {
                    tid: {
                        "kind": tasks[tid]["kind"],
                        "arms": {a: per_task[a][tid] for a in per_task if tid in per_task[a]},
                    }
                    for tid in tasks
                },
            },
            indent=1,
            ensure_ascii=False,
        )
    )
    print(json.dumps(table, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "packet":
        packet(*sys.argv[2:4])
    else:
        summary(*sys.argv[2:6])
