"""Formatting helpers for readable financial metric displays."""

from __future__ import annotations

import math

import pandas as pd


def format_metric_value(value: object, format_spec: str) -> str:
    """Format scalar metrics safely, including integer ranks stored as floats."""
    if pd.isna(value):
        return "N/A"
    if format_spec == "d":
        numeric = float(value)
        if not math.isfinite(numeric) or not numeric.is_integer():
            return "N/A"
        return str(int(numeric))
    return format(value, format_spec)
