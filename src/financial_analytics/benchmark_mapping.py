"""Read and assess current scheme benchmark references."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

REFERENCE_COLUMNS = {
    "category",
    "priority_fund",
    "benchmark_id",
    "series_type",
    "confirmed_as_of",
    "history_valid_from",
    "source_title",
    "source_url",
    "mapping_status",
}


def load_benchmark_references(path: Path) -> pd.DataFrame:
    """Load references and fail clearly if the maintained schema is incomplete."""
    references = pd.read_csv(path, dtype=str).fillna("")
    missing = REFERENCE_COLUMNS.difference(references.columns)
    if missing:
        raise ValueError(
            "Benchmark reference file is missing columns: " + ", ".join(sorted(missing))
        )
    references["category"] = references["category"].str.strip()
    references["benchmark_id"] = references["benchmark_id"].str.strip()
    references["series_type"] = references["series_type"].str.strip().str.upper()
    return references


def reference_for_category(
    references: pd.DataFrame, category: str
) -> pd.Series | None:
    """Return the current Shriram disclosure reference for a category, if present."""
    matches = references.loc[references["category"].eq(category)]
    return None if matches.empty else matches.iloc[0]


def reference_series_available(
    reference: pd.Series | None, benchmark_history: pd.DataFrame
) -> bool:
    """Check exact ID and TRI/PRI type against valid prepared observations."""
    if reference is None or benchmark_history.empty:
        return False
    valid = benchmark_history["is_valid"].astype(str).str.casefold().isin(
        {"true", "1", "yes"}
    )
    return bool(
        (
            benchmark_history["benchmark_id"].eq(reference["benchmark_id"])
            & benchmark_history["series_type"].astype(str).str.upper().eq(
                reference["series_type"]
            )
            & valid
        ).any()
    )

