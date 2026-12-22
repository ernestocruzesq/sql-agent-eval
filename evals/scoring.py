"""Compare the agent's rows with the reference rows (execution accuracy).

Two different queries can both be right, so SQL text is never compared.
Extra columns, column names and small rounding differences are ignored.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import product

import sqlglot
from sqlglot import exp


def normalize(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 2)
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    if isinstance(value, timedelta):
        return round(value.total_seconds() / 86400, 2)  # intervals compare as days
    return str(value).strip().lower()


def same_result(expected: list[tuple], actual: list[tuple], ordered: bool = False) -> bool:
    if len(expected) != len(actual):
        return False
    if not expected:
        return True
    exp_rows = [tuple(map(normalize, r)) for r in expected]
    act_rows = [tuple(map(normalize, r)) for r in actual]
    exp_cols, act_cols = list(zip(*exp_rows)), list(zip(*act_rows))

    # For each expected column, which of the agent's columns hold the same values?
    candidates = [[i for i, col in enumerate(act_cols) if Counter(col) == Counter(want)] for want in exp_cols]
    for choice in product(*candidates):
        if len(set(choice)) != len(choice):
            continue
        picked = [tuple(row[i] for i in choice) for row in act_rows]
        if picked == exp_rows if ordered else Counter(picked) == Counter(exp_rows):
            return True
    return False


def tables_in(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, read="postgres")
    return {f"{t.db}.{t.name}".lower() for t in tree.find_all(exp.Table) if t.db}
