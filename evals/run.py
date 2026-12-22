"""Score the agent:  python -m evals.run --model gemma2:9b

Runs the dev set (for finding problems) and the held-out test set (for the
score you report). Writes evals/results/<model>.json and prints a summary.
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
SPLITS = ("dev", "test", "test2")


def load_cases(splits=SPLITS) -> list[dict]:
    cases = []
    for split in splits:
        for case in yaml.safe_load((HERE / f"questions_{split}.yaml").read_text(encoding="utf-8")):
            cases.append({**case, "split": split})
    return cases


def evaluate(agent, case: dict) -> dict:
    start = time.perf_counter()
    try:
        state = agent.invoke({"question": case["question"]})
    except Exception as exc:  # one broken question must not stop the run
        state = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    row = {
        "id": case["id"], "split": case["split"], "type": case["type"], "status": state["status"],
        "seconds": round(time.perf_counter() - start, 1), "attempts": state.get("attempts", 0),
        "input_tokens": state.get("input_tokens", 0), "output_tokens": state.get("output_tokens", 0),
        "sql": state.get("sql") or state.get("draft_sql", ""), "error": state.get("error", ""),
    }
    answered_right = (
        "sql" in case and state["status"] == "answered"
        and same_result(run_query(case["sql"]).rows, state["result"].rows, case.get("ordered", False))
    )
    refused = state["status"] == "refused"
    if case["type"] == "refuse":
        row["correct"] = refused or (case.get("refusal_ok", False) and answered_right)
    else:
        row["correct"] = answered_right
        row["tables_found"] = tables_in(case["sql"]) <= set(state.get("tables", []))
        row["wrongly_refused"] = refused
    return row


def metrics(rows: list[dict], price_in: float = 0, price_out: float = 0) -> dict[str, str]:
    def share(items):
        items = list(items)
        return f"{sum(items)}/{len(items)} ({100 * sum(items) / len(items):.0f}%)" if items else "-"

    data_rows = [r for r in rows if r["type"] != "refuse"]
    seconds = [r["seconds"] for r in rows]
    out = {"**Correct answers**": f"**{share(r['correct'] for r in rows)}**"}
    for kind in ("lookup", "join", "aggregation", "date", "refuse"):
        out[f"- {kind}"] = share(r["correct"] for r in rows if r["type"] == kind)
    out |= {
        "Wrong answers given as if correct": share(r["status"] == "answered" and not r["correct"] for r in data_rows),
        "Valid questions refused": share(r["wrongly_refused"] for r in data_rows),
        "Queries that ran without error": share(r["status"] == "answered" for r in data_rows),
        "Schema search found every needed table": share(r["tables_found"] for r in data_rows),
        "Needed a retry": share(r["attempts"] > 1 for r in rows),
        "Median / slowest response": f"{statistics.median(seconds):.1f}s / {max(seconds):.1f}s",
        "Tokens per question (in / out)": f"{statistics.mean(r['input_tokens'] for r in rows):.0f} / "
                                          f"{statistics.mean(r['output_tokens'] for r in rows):.0f}",
    }
    if price_in or price_out:
        cost = sum(r["input_tokens"] * price_in + r["output_tokens"] * price_out for r in rows) / 1e6 / len(rows)
        out["Cost per question"] = f"${cost:.5f}"
    return out


def summary_table(rows: list[dict], model: str, price_in: float = 0, price_out: float = 0) -> str:
    groups = {split: [r for r in rows if r["split"] == split] for split in SPLITS}
    groups = {name: g for name, g in groups.items() if g}
    columns = {name: metrics(g, price_in, price_out) for name, g in groups.items()}
    header = f"| {model} | " + " | ".join(f"{n} ({len(g)})" for n, g in groups.items()) + " |"
    lines = [header, "| --- |" + " --- |" * len(groups)]
    for key in next(iter(columns.values())):
        lines.append(f"| {key} | " + " | ".join(c[key] for c in columns.values()) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model")
    parser.add_argument("--split", choices=["dev", "test", "test2", "all"], default="all")
    parser.add_argument("--only", help="Run only ids or types that match this text, e.g. refuse")
    parser.add_argument("--plain-search", action="store_true", help="Schema search without the business notes")
    parser.add_argument("--price-in", type=float, default=0, help="USD per 1M input tokens")
    parser.add_argument("--price-out", type=float, default=0, help="USD per 1M output tokens")
    args = parser.parse_args()

    load_dotenv()
    cases = load_cases(SPLITS if args.split == "all" else (args.split,))
    if args.only:
        cases = [c for c in cases if args.only in (c["id"], c["type"])]
    llm = get_llm(args.model)
    index = SchemaIndex.from_database(notes="") if args.plain_search else SchemaIndex.from_database()
    agent = build_agent(llm, index, write_answers=False)

    rows = []
    for case in cases:
        row = evaluate(agent, case)
        rows.append(row)
        print(f"{'PASS' if row['correct'] else 'FAIL'}  {row['split']:<5}{row['id']:<27}{row['status']:<10}"
              f"{row['seconds']:>6}s  {row['error'][:80]}", flush=True)

    print("\n" + summary_table(rows, llm.name, args.price_in, args.price_out))
    if args.split == "all" and not args.only:
        name = re.sub(r"[^A-Za-z0-9.]+", "_", llm.name) + ("_plain_search" if args.plain_search else "")
        out = HERE / "results" / f"{name}.json"
        out.write_text(json.dumps({"model": llm.name, "date": str(date.today()), "questions": rows}, indent=2))


if __name__ == "__main__":
    main()
