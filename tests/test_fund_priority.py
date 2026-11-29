import pandas as pd

from financial_analytics.fund_priority import prioritize_shriram_schemes


def test_priority_order_does_not_change_plan_or_return_values() -> None:
    metrics = pd.DataFrame(
        {
            "scheme_name": [
                "Peer Hybrid Fund Direct",
                "Shriram Hybrid Fund Regular",
                "Shriram Hybrid Fund Direct",
            ],
            "plan_type": ["Direct", "Regular", "Direct"],
            "period_return": [0.30, 0.10, 0.20],
        }
    )

    ordered = prioritize_shriram_schemes(metrics)

    assert ordered.scheme_name.tolist() == [
        "Shriram Hybrid Fund Direct",
        "Shriram Hybrid Fund Regular",
        "Peer Hybrid Fund Direct",
    ]
    assert ordered.plan_type.tolist() == ["Direct", "Regular", "Direct"]
    assert ordered.period_return.tolist() == [0.20, 0.10, 0.30]


def test_priority_order_handles_empty_input() -> None:
    empty = pd.DataFrame(columns=["scheme_name", "period_return"])

    assert prioritize_shriram_schemes(empty).empty
