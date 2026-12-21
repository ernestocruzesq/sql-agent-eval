"""Score the agent:  python -m evals.run --model gemma2:9b

Writes evals/results/<model>.json and prints a Markdown summary.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from datetime import date
from pathlib import Path

import yaml
from dotenv import load_dotenv

from sql_agent.agent import build_agent
from sql_agent.db import run_query
from sql_agent.llm import get_llm
from sql_agent.schema import SchemaIndex

from .scoring import same_result, tables_in

HERE = Path(__file__).parent


def evaluate(agent, case: dict) -> dict:
    start = time.perf_counter()
    try:
        state = agent.invoke({"question": case["question"]})
    except Exception as exc:  # one broken question must not stop the run
        state = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    row = {
        "id": case["id"], "type": case["type"], "status": state["status"],
        "seconds": round(time.perf_counter() - start, 1), "attempts": state.get("attempts", 0),
        "input_tokens": state.get("input_tokens", 0), "output_tokens": state.get("output_tokens", 0),
        "sql": state.get("sql") or state.get("draft_sql", ""), "error": state.get("error", ""),
    }
    if case["type"] == "refuse":
        row["correct"] = state["status"] == "refused"
    else:
        expected = run_query(case["sql"]).rows
        row["correct"] = state["status"] == "answered" and same_result(
            expected, state["result"].rows, case.get("ordered", False))
        row["tables_found"] = tables_in(case["sql"]) <= set(state.get("tables", []))
    return row


def summarize(rows: list[dict], model: str, price_in: float, price_out: float) -> str:
    share = lambda items: f"{sum(items)}/{len(items)} ({100 * sum(items) / len(items):.0f}%)" if items else "-"
    data_rows = [r for r in rows if r["type"] != "refuse"]
    seconds = [r["seconds"] for r in rows]
    cost = sum(r["input_tokens"] * price_in + r["output_tokens"] * price_out for r in rows) / 1e6 / len(rows)
    lines = [f"| Metric | {model} |", "| --- | --- |", f"| **Correct answers** | **{share([r['correct'] for r in rows])}** |"]
    for kind in dict.fromkeys(r["type"] for r in rows):
        lines.append(f"| - {kind} | {share([r['correct'] for r in rows if r['type'] == kind])} |")
    lines += [
        f"| Queries that ran without error | {share([r['status'] == 'answered' for r in data_rows])} |",
        f"| Schema search found every needed table | {share([r['tables_found'] for r in data_rows])} |",
        f"| Needed a retry | {share([r['attempts'] > 1 for r in rows])} |",
        f"| Median / slowest response | {statistics.median(seconds):.1f}s / {max(seconds):.1f}s |",
        f"| Tokens per question (in / out) | {statistics.mean(r['input_tokens'] for r in rows):.0f} / "
        f"{statistics.mean(r['output_tokens'] for r in rows):.0f} |",
    ]
    if price_in or price_out:
        lines.append(f"| Cost per question | ${cost:.5f} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model")
    parser.add_argument("--only", help="Run only ids or types that match this text, e.g. refuse")
    parser.add_argument("--plain-search", action="store_true", help="Schema search without the business notes")
    parser.add_argument("--price-in", type=float, default=0, help="USD per 1M input tokens")
    parser.add_argument("--price-out", type=float, default=0, help="USD per 1M output tokens")
    args = parser.parse_args()

    load_dotenv()
    cases = yaml.safe_load((HERE / "questions.yaml").read_text(encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if args.only in (c["id"], c["type"])]
    llm = get_llm(args.model)
    index = SchemaIndex.from_database(notes="") if args.plain_search else SchemaIndex.from_database()
    agent = build_agent(llm, index, write_answers=False)

    rows = []
    for case in cases:
        row = evaluate(agent, case)
        rows.append(row)
        print(f"{'PASS' if row['correct'] else 'FAIL'}  {row['id']:<26}{row['status']:<10}{row['seconds']:>6}s  "
              f"{row['error'][:90]}", flush=True)

    print("\n" + summarize(rows, llm.name, args.price_in, args.price_out))
    if not args.only:
        out = HERE / "results" / (re.sub(r"[^A-Za-z0-9.]+", "_", llm.name) + ("_plain_search" if args.plain_search else "") + ".json")
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({"model": llm.name, "date": str(date.today()), "questions": rows}, indent=2))


if __name__ == "__main__":
    main()
