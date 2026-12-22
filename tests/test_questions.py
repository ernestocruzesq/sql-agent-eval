"""Keep the question files consistent."""
from collections import Counter

from evals.run import load_cases
from evals.scoring import tables_in

CASES = load_cases()
TYPES = {"lookup", "join", "aggregation", "date", "refuse"}


def test_ninety_questions_in_three_sets():
    assert Counter(c["split"] for c in CASES) == {"dev": 30, "test": 30, "test2": 30}


def test_ids_are_unique_and_types_known():
    assert len({c["id"] for c in CASES}) == len(CASES)
    assert {c["type"] for c in CASES} <= TYPES


def test_every_data_question_has_a_reference_query():
    for case in CASES:
        if case["type"] != "refuse" or case.get("refusal_ok"):
            assert tables_in(case["sql"]), case["id"]
        else:
            assert "sql" not in case, case["id"]
