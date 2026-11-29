"""Display helpers for prioritizing Shriram schemes in peer research views."""

from __future__ import annotations

import pandas as pd


def prioritize_shriram_schemes(metrics: pd.DataFrame) -> pd.DataFrame:
    """Place Shriram rows first, then order schemes by period return.

    This affects presentation order only. It does not change peer-group membership,
    metric values, or ranks; callers should calculate metrics within category and plan.
    """
    if metrics.empty:
        return metrics.copy()
    priority = metrics["scheme_name"].astype(str).str.contains(
        r"\bShriram\b", case=False, regex=True
    )
    return (
        metrics.assign(_priority=priority)
        .sort_values(
            ["_priority", "period_return", "scheme_name"],
            ascending=[False, False, True],
            na_position="last",
        )
        .drop(columns="_priority")
        .reset_index(drop=True)
    )
