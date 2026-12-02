import numpy as np

from financial_analytics.presentation import format_metric_value


def test_integer_format_accepts_integral_float_ranks() -> None:
    assert format_metric_value(14.0, "d") == "14"


def test_integer_format_marks_missing_or_non_integer_values_unavailable() -> None:
    assert format_metric_value(np.nan, "d") == "N/A"
    assert format_metric_value(14.5, "d") == "N/A"


def test_percentage_and_ratio_formats_are_preserved() -> None:
    assert format_metric_value(0.0159, ".2%") == "1.59%"
    assert format_metric_value(-0.49, ".2f") == "-0.49"
