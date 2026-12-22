from datetime import datetime, timedelta
from decimal import Decimal

from evals.scoring import same_result, tables_in


def test_ignores_row_order_column_order_extra_columns_and_rounding():
    expected = [("Bikes", Decimal("10.001")), ("Clothing", Decimal("5"))]
    assert same_result(expected, [(5.0, 1, "clothing"), (10.0, 2, "Bikes ")])


def test_wrong_values_or_row_counts_fail():
    assert not same_result([("a", 1)], [("a", 2)])
    assert not same_result([("a", 1)], [("a", 1), ("b", 2)])


def test_values_must_belong_to_the_same_row():
    assert not same_result([("a", 1), ("b", 2)], [("a", 2), ("b", 1)])


def test_ordered_questions_check_the_order():
    assert not same_result([("a",), ("b",)], [("b",), ("a",)], ordered=True)
    assert same_result([("a",), ("b",)], [("b",), ("a",)])


def test_dates_and_empty_results():
    assert same_result([(datetime(2024, 1, 1),)], [("2024-01-01",)])
    assert same_result([], [])


def test_tables_in():
    assert tables_in("WITH x AS (SELECT 1 FROM sales.store) SELECT * FROM x JOIN sales.customer c ON true") == {
        "sales.store", "sales.customer"}


def test_intervals_compare_as_days():
    assert same_result([(7.0002,)], [(timedelta(days=7, seconds=24),)])
