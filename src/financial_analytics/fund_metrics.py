"""Frequency-aware fund performance, risk and peer-rank calculations."""

from __future__ import annotations

import numpy as np
import pandas as pd

UNAVAILABLE_INPUT_METRICS = ("forward_ratio", "expense_ratio", "portfolio_turnover_rate")
FREQUENCIES = {
    "Weekly": ("W-FRI", 52, 10),
    "Monthly": ("ME", 12, 45),
    "Quarterly": ("QE", 4, 110),
    "Yearly": ("YE", 1, 380),
}


def _resampled_series(frame: pd.DataFrame, date_col: str, value_col: str, rule: str) -> pd.Series:
    values = frame[[date_col, value_col]].copy()
    values[date_col] = pd.to_datetime(values[date_col], errors="coerce")
    values[value_col] = pd.to_numeric(values[value_col], errors="coerce")
    values = values.dropna().sort_values(date_col)
    values = values.drop_duplicates(date_col, keep="last").set_index(date_col)[value_col]
    return values.resample(rule).last().dropna()


def _drawdown(values: pd.Series) -> pd.Series:
    if values.empty:
        return values
    return values / values.cummax() - 1.0


def _cagr(values: pd.Series) -> float:
    if len(values) < 2 or values.iloc[0] <= 0 or values.iloc[-1] <= 0:
        return float("nan")
    elapsed_days = (pd.Timestamp(values.index[-1]) - pd.Timestamp(values.index[0])).days
    if elapsed_days <= 0:
        return float("nan")
    return float((values.iloc[-1] / values.iloc[0]) ** (365.25 / elapsed_days) - 1.0)


def _period_path(series: pd.Series, start: pd.Timestamp, end: pd.Timestamp, tolerance_days: int) -> pd.Series:
    available = series.loc[series.index <= end]
    before = available.loc[available.index <= start]
    after = available.loc[available.index > start]
    candidates = []
    if not before.empty:
        candidates.append(pd.Timestamp(before.index[-1]))
    if not after.empty:
        candidates.append(pd.Timestamp(after.index[0]))
    if not candidates:
        return pd.Series(dtype=float)
    baseline_date = min(candidates, key=lambda date: abs((date - start).days))
    if abs((start - baseline_date).days) > tolerance_days:
        return pd.Series(dtype=float)
    return available.loc[available.index >= baseline_date].astype(float)


def _blank_metrics() -> dict[str, float]:
    return {
        key: float("nan")
        for key in (
            "period_return", "annualized_return", "annualized_volatility", "sharpe_ratio",
            "sortino_ratio", "tracking_error", "information_ratio", "alpha", "beta",
            "max_drawdown", "benchmark_return", "drawdown_vs_benchmark",
        )
    }


def _risk_metrics(
    nav: pd.Series,
    benchmark: pd.Series | None,
    annual_risk_free_rate: float,
    periods_per_year: int,
) -> dict[str, float]:
    result = _blank_metrics()
    if len(nav) < 2 or nav.iloc[0] <= 0:
        return result
    returns = nav.pct_change().dropna()
    if returns.empty:
        return result
    annual_return = _cagr(nav)
    volatility = float(returns.std(ddof=1) * np.sqrt(periods_per_year)) if len(returns) > 1 else np.nan
    downside = np.minimum(returns.to_numpy(dtype=float), 0.0)
    downside_deviation = float(np.sqrt(np.mean(downside**2) * periods_per_year))
    drawdowns = _drawdown(nav)
    result.update({
        "period_return": float(nav.iloc[-1] / nav.iloc[0] - 1.0),
        "annualized_return": annual_return,
        "annualized_volatility": volatility,
        "sharpe_ratio": (annual_return - annual_risk_free_rate) / volatility
        if pd.notna(volatility) and volatility > 0 else np.nan,
        "sortino_ratio": annual_return / downside_deviation
        if downside_deviation > 0 else np.nan,
        "max_drawdown": float(drawdowns.min()),
    })
    if benchmark is None:
        return result
    aligned = pd.concat([nav.rename("fund"), benchmark.rename("benchmark")], axis=1).dropna()
    if len(aligned) < 2:
        return result
    fund_aligned = aligned["fund"]
    benchmark_aligned = aligned["benchmark"]
    fund_returns = fund_aligned.pct_change().dropna()
    benchmark_returns = benchmark_aligned.pct_change().dropna()
    aligned_returns = pd.concat([fund_returns, benchmark_returns], axis=1).dropna()
    result["benchmark_return"] = float(benchmark_aligned.iloc[-1] / benchmark_aligned.iloc[0] - 1.0)
    result["drawdown_vs_benchmark"] = float(
        _drawdown(fund_aligned).min() - _drawdown(benchmark_aligned).min()
    )
    if len(aligned_returns) < 2:
        return result
    active = aligned_returns["fund"] - aligned_returns["benchmark"]
    tracking_error = float(active.std(ddof=1) * np.sqrt(periods_per_year))
    result["tracking_error"] = tracking_error
    fund_cagr = _cagr(fund_aligned)
    benchmark_cagr = _cagr(benchmark_aligned)
    if pd.notna(fund_cagr) and pd.notna(benchmark_cagr) and tracking_error > 0:
        result["information_ratio"] = (fund_cagr - benchmark_cagr) / tracking_error
    benchmark_variance = float(aligned_returns["benchmark"].var(ddof=1))
    if benchmark_variance > 0:
        beta = float(aligned_returns["fund"].cov(aligned_returns["benchmark"]) / benchmark_variance)
        result["beta"] = beta
        periodic_rf = (1.0 + annual_risk_free_rate) ** (1.0 / periods_per_year) - 1.0
        periodic_alpha = (
            (aligned_returns["fund"] - periodic_rf).mean()
            - beta * (aligned_returns["benchmark"] - periodic_rf).mean()
        )
        result["alpha"] = float(periodic_alpha * periods_per_year)
    return result


def peer_growth_paths(
    data: pd.DataFrame,
    category: str,
    plan_type: str,
    *,
    start_date: str | pd.Timestamp,
    end_date: str | pd.Timestamp,
    frequency: str,
) -> pd.DataFrame:
    """Return peer NAV paths rebased to 100 at the closest valid period baseline."""
    if frequency not in FREQUENCIES:
        raise ValueError(f"Unsupported frequency: {frequency}")
    rule, _, cadence_limit = FREQUENCIES[frequency]
    start = pd.Timestamp(start_date).normalize()
    end = pd.Timestamp(end_date).normalize()
    group = data.loc[
        data.category.eq(category) & data.plan_type.eq(plan_type) & data.nav_date.le(end)
    ]
    pieces = []
    for scheme_id, rows in group.groupby("scheme_id", sort=False):
        dates = pd.to_datetime(rows.nav_date, errors="coerce").dropna().sort_values()
        in_window = dates.loc[(dates >= start - pd.Timedelta(days=cadence_limit)) & (dates <= end)]
        median_gap = in_window.diff().dt.days.median() if len(in_window) > 1 else np.nan
        if pd.isna(median_gap) or median_gap > cadence_limit:
            continue
        nav = _resampled_series(rows, "nav_date", "nav", rule)
        path = _period_path(nav, start, end, cadence_limit)
        if len(path) < 2 or path.iloc[0] <= 0:
            continue
        meta = rows.sort_values("nav_date").iloc[-1]
        pieces.append(pd.DataFrame({
            "date": path.index,
            "scheme_id": scheme_id,
            "scheme_name": meta.get("scheme_name", str(scheme_id)),
            "growth_index": path.to_numpy() / float(path.iloc[0]) * 100.0,
        }))
    return pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame(
        columns=["date", "scheme_id", "scheme_name", "growth_index"]
    )


def calculate_fund_peer_metrics(
    data: pd.DataFrame,
    benchmark_history: pd.DataFrame,
    category: str,
    plan_type: str,
    *,
    as_of_date: str | pd.Timestamp,
    years: int | None = None,
    start_date: str | pd.Timestamp | None = None,
    frequency: str = "Weekly",
    benchmark_id: str | None = None,
    annual_risk_free_rate: float = 0.072,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return peer metrics and NAV drawdown paths at a selected observation frequency."""
    if frequency not in FREQUENCIES:
        raise ValueError(f"Unsupported frequency: {frequency}")
    rule, periods_per_year, cadence_limit = FREQUENCIES[frequency]
    as_of = pd.Timestamp(as_of_date).normalize()
    start = (
        pd.Timestamp(start_date).normalize()
        if start_date is not None
        else as_of - pd.DateOffset(years=years or 1)
    )
    if start >= as_of:
        raise ValueError("The analysis start date must be before the as-of date.")
    group = data.loc[data.category.eq(category) & data.plan_type.eq(plan_type)].copy()
    group = group.loc[group.nav_date <= as_of]
    benchmark_series = None
    benchmark_label = None
    if benchmark_id:
        rows = benchmark_history.loc[
            benchmark_history.benchmark_id.eq(benchmark_id)
            & benchmark_history.is_valid.astype(str).str.casefold().isin({"true", "1", "yes"})
        ].copy()
        if not rows.empty:
            benchmark_series = _resampled_series(rows, "date", "close", rule)
            benchmark_series = benchmark_series.loc[benchmark_series.index <= as_of]
            benchmark_label = str(rows.iloc[0].get("series_type", ""))
    records = []
    drawdown_paths = []
    for scheme_id, rows in group.groupby("scheme_id", sort=False):
        raw_dates = pd.to_datetime(rows.nav_date, errors="coerce").dropna().sort_values()
        selected_dates = raw_dates.loc[(raw_dates >= start - pd.Timedelta(days=cadence_limit))
                                       & (raw_dates <= as_of)]
        observed_gap = selected_dates.diff().dt.days.median() if len(selected_dates) > 1 else np.nan
        cadence_available = pd.notna(observed_gap) and observed_gap <= cadence_limit
        nav = _resampled_series(rows, "nav_date", "nav", rule)
        nav = nav.loc[nav.index <= as_of]
        path = _period_path(nav, start, as_of, cadence_limit) if cadence_available else pd.Series(dtype=float)
        metrics = _blank_metrics()
        if len(path) >= 2:
            aligned_benchmark = benchmark_series.reindex(path.index) if benchmark_series is not None else None
            metrics = _risk_metrics(path, aligned_benchmark, annual_risk_free_rate, periods_per_year)
        meta = rows.sort_values("nav_date").iloc[-1]
        full_history = _resampled_series(
            data.loc[data.scheme_id.eq(scheme_id) & data.plan_type.eq(plan_type) & data.nav_date.le(as_of)],
            "nav_date", "nav", rule,
        )
        full_history = full_history.loc[full_history.index <= as_of]
        inception_return = (
            float(full_history.iloc[-1] / full_history.iloc[0] - 1.0)
            if len(full_history) > 1 else np.nan
        )
        record = {
            "scheme_id": scheme_id,
            "scheme_name": meta.get("scheme_name", str(scheme_id)),
            "scheme_isin": meta.get("scheme_isin", ""),
            "category": category,
            "plan_type": plan_type,
            "period_start": path.index[0].date().isoformat() if len(path) >= 2 else "",
            "period_end": path.index[-1].date().isoformat() if len(path) >= 2 else "",
            "observations": max(len(path) - 1, 0),
            "cadence_available": bool(cadence_available),
            "return_since_inception": inception_return,
            "benchmark_id": benchmark_id or "",
            "benchmark_type": benchmark_label or "",
            **metrics,
        }
        records.append(record)
        if len(path) >= 2:
            drawdown_paths.append(pd.DataFrame({
                "date": path.index, "scheme_id": scheme_id, "drawdown": _drawdown(path).to_numpy()
            }))
    table = pd.DataFrame(records)
    if table.empty:
        return table, pd.DataFrame(columns=["date", "scheme_id", "drawdown"])
    rank_specs = {
        "return_rank": ("period_return", False),
        "sharpe_rank": ("sharpe_ratio", False),
        "ir_rank": ("information_ratio", False),
    }
    for rank, (metric, ascending) in rank_specs.items():
        table[rank] = table[metric].rank(method="min", ascending=ascending).astype("Int64")
    table["return_since_rank"] = table.return_since_inception.rank(
        method="min", ascending=False
    ).astype("Int64")
    table["peer_count"] = len(table)
    table["forward_ratio"] = np.nan
    table["expense_ratio"] = np.nan
    table["portfolio_turnover_rate"] = np.nan
    table = table.sort_values(["period_return", "scheme_name"], ascending=[False, True], na_position="last")
    paths = pd.concat(drawdown_paths, ignore_index=True) if drawdown_paths else pd.DataFrame(
        columns=["date", "scheme_id", "drawdown"]
    )
    return table.reset_index(drop=True), paths
