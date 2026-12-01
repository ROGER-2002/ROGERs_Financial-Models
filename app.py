from __future__ import annotations

import html
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from financial_analytics.benchmark_mapping import (
    load_benchmark_references,
    reference_for_category,
    reference_series_available,
)
from financial_analytics.fund_metrics import FREQUENCIES, calculate_fund_peer_metrics, peer_growth_paths
from financial_analytics.fund_priority import prioritize_shriram_schemes
from financial_analytics.peer_performance import load_peer_data
from financial_analytics.presentation import format_metric_value

st.set_page_config(page_title="Financial Analytics | Fund Research", page_icon="📈", layout="wide")
st.markdown(
    """
    <style>
      .block-container {max-width: 1680px; padding-top: 1.5rem; padding-bottom: 3rem;}
      .hero {padding: 1.35rem 1.55rem; border: 1px solid #dce8e8; border-radius: 18px;
        background: linear-gradient(115deg, #f0f8f7 0%, #ffffff 62%, #eef4f7 100%);
        margin-bottom: 1.25rem;}
      .hero-kicker {font-size:.72rem; letter-spacing:.12em; text-transform:uppercase;
        font-weight:750; color:#087f70; margin-bottom:.35rem;}
      .hero h1 {font-size: clamp(1.65rem, 3vw, 2.35rem); margin:.1rem 0 .35rem;
        color:#18313b; letter-spacing:-.035em;}
      .hero p {color:#607582; margin:0; font-size:.98rem;}
      div[data-testid="stMetric"] {background:#fff; border:1px solid #dce6e9;
        border-radius:13px; padding:14px 15px; box-shadow:0 5px 18px #1839450a;}
      div[data-testid="stMetric"] * {color:#111827 !important;}
      h2 {letter-spacing:-.02em;}
    </style>
    <section class="hero">
      <div class="hero-kicker">Financial Analytics · Mutual Fund Research</div>
      <h1>Performance, peers &amp; portfolio risk</h1>
      <p>Explore a fund alongside its category and plan peers, with transparent assumptions and interactive analysis.</p>
    </section>
    """,
    unsafe_allow_html=True,
)
st.caption("Research view · results depend on NAV coverage, selected period, and benchmark alignment.")

NAV_PATH = Path("OUTPUT/prepared/fund_nav_history.csv")
MASTER_PATH = Path("MASTER/FUND_PEER_MASTER.csv")
BENCHMARK_PATH = Path("OUTPUT/prepared/benchmark_history.csv")
BENCHMARK_REFERENCE_PATH = Path("configs/shriram_benchmark_reference.csv")


@st.cache_data(show_spinner="Loading local fund and benchmark data…")
def load_inputs(nav_path: str, master_path: str, benchmark_path: str, reference_path: str):
    funds = load_peer_data(Path(nav_path), Path(master_path))
    benchmarks = pd.read_csv(benchmark_path, parse_dates=["date"])
    references = load_benchmark_references(Path(reference_path))
    return funds, benchmarks, references


missing = [
    str(p)
    for p in (NAV_PATH, MASTER_PATH, BENCHMARK_PATH, BENCHMARK_REFERENCE_PATH)
    if not p.exists()
]
if missing:
    st.error("Required prepared files are missing: " + ", ".join(missing))
    st.code(
        "python -m financial_analytics.input_pipeline "
        "--input-dir INPUT --output-dir OUTPUT/prepared --log-dir logs"
    )
    st.stop()

try:
    data, benchmark_history, benchmark_references = load_inputs(
        str(NAV_PATH), str(MASTER_PATH), str(BENCHMARK_PATH), str(BENCHMARK_REFERENCE_PATH)
    )
except (OSError, ValueError, KeyError) as exc:
    st.error(f"Could not load local analytics data: {exc}")
    st.stop()

categories = sorted(data.category.dropna().unique().tolist())
with st.sidebar:
    st.header("Analysis settings")
    category = st.selectbox("Fund category", categories)
    category_reference = reference_for_category(benchmark_references, category)
    plan_options = sorted(data.loc[data.category.eq(category), "plan_type"].dropna().unique())
    plan = st.selectbox("Plan type", plan_options)
    subset = data.loc[data.category.eq(category) & data.plan_type.eq(plan)]
    max_date = subset.nav_date.max().date()
    min_date = subset.nav_date.min().date()
    default_start = pd.Timestamp("2025-08-29").date()
    if default_start < min_date or default_start >= max_date:
        default_start = max(min_date, (pd.Timestamp(max_date) - pd.DateOffset(years=1)).date())
    selected_dates = st.date_input(
        "Analysis date range",
        value=(default_start, max_date),
        min_value=min_date,
        max_value=max_date,
    )
    if isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 2:
        start_date, as_of = selected_dates
    elif isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 1:
        start_date, as_of = selected_dates[0], max_date
    else:
        start_date, as_of = selected_dates, max_date
    group_gaps = subset.groupby("scheme_id").nav_date.apply(
        lambda values: pd.to_datetime(values).drop_duplicates().sort_values().diff().dt.days.median()
    ).dropna()
    default_frequency = "Weekly" if not group_gaps.empty and group_gaps.median() <= 10 else "Monthly"
    frequency = st.segmented_control(
        "Observation frequency",
        options=["Weekly", "Monthly", "Quarterly", "Yearly"],
        default=default_frequency,
    )
    benchmark_ids = sorted(
        benchmark_history.loc[
            benchmark_history.is_valid.astype(str).str.casefold().isin({"true", "1", "yes"}),
            "benchmark_id",
        ].dropna().unique()
    )
    chosen_benchmark = st.selectbox("Benchmark (optional)", ["None"] + benchmark_ids)
    if category_reference is not None:
        reference_available = reference_series_available(category_reference, benchmark_history)
        reference_status = (
            "matching prepared series is available"
            if reference_available
            else "matching prepared series is not available yet"
        )
        st.caption(
            f"Latest reviewed Shriram reference: {category_reference['benchmark_id']} "
            f"({category_reference['series_type']}; confirmed {category_reference['confirmed_as_of']}). "
            f"{reference_status}. Historical effective date is unverified, so it is not auto-selected."
        )
        st.link_button(
            "Open official benchmark source",
            str(category_reference["source_url"]),
            icon=":material/open_in_new:",
            width="stretch",
        )
    else:
        st.caption("No verified Shriram benchmark reference is recorded for this category.")
    annual_rf_pct = st.number_input(
        "Annual risk-free rate (%)", min_value=0.0, max_value=30.0, value=7.2, step=0.25
    )
    st.caption("Direct and Regular plans stay in separate peer groups. Weekly statistics require frequent NAV observations.")

if pd.Timestamp(start_date) >= pd.Timestamp(as_of):
    st.warning("Choose a start date before the end date.")
    st.stop()
frequency = frequency or default_frequency
benchmark_id = None if chosen_benchmark == "None" else chosen_benchmark
metrics, drawdowns = calculate_fund_peer_metrics(
    data,
    benchmark_history,
    category,
    plan,
    as_of_date=pd.Timestamp(as_of),
    start_date=pd.Timestamp(start_date),
    frequency=frequency,
    benchmark_id=benchmark_id,
    annual_risk_free_rate=annual_rf_pct / 100,
)
if metrics.empty:
    st.warning("There is not enough NAV history in this peer group for the selected period.")
    st.stop()

# Surface every Shriram scheme first. Metrics and ranks remain scoped to the
# selected category and plan inside calculate_fund_peer_metrics.
metrics = prioritize_shriram_schemes(metrics)

labels = {
    f"{r.scheme_name} · {r.scheme_isin}": r.scheme_id for r in metrics.itertuples(index=False)
}
selected_label = st.selectbox("Focus fund", list(labels))
selected_id = labels[selected_label]
focus = metrics.loc[metrics.scheme_id.eq(selected_id)].iloc[0]
latest_date = pd.Timestamp(as_of).date().isoformat()

peer_options = [(label, scheme_id) for label, scheme_id in labels.items() if scheme_id != selected_id]
peer_labels = ["None"] + [label for label, _ in peer_options]
peer_label = st.sidebar.selectbox("Highlight a peer", peer_labels)
peer_id = next((scheme_id for label, scheme_id in peer_options if label == peer_label), None)

st.subheader(str(focus.scheme_name))
st.caption("Shriram schemes are surfaced as priority funds; all other schemes remain peers in the same category and plan.")
st.caption(
    f"{category} · {plan} · {pd.Timestamp(start_date):%d %b %Y} to {latest_date} · "
    f"{frequency.lower()} observations · {len(metrics)} schemes in peer group"
)
context = st.columns(3)
context[0].metric("Peer group", f"{len(metrics)} funds", help="Only the selected category and plan are included.")
context[1].metric("Frequency", frequency, help="Metrics and charts use the selected observation frequency.")
context[2].metric("Benchmark status", "Selected" if benchmark_id else "Not selected",
                  help=benchmark_id or "Benchmark-relative statistics need a selected index.")
if not metrics.cadence_available.any():
    st.warning(
        f"No {frequency.lower()} NAV cadence is available for this peer group in the selected date range. "
        "Choose a supported frequency or rebuild local prepared data after the daily Direct NAV matrix is ingested."
    )
elif not bool(focus.cadence_available):
    st.warning("This focus fund does not have enough observations at the selected frequency; its frequency-dependent measures are shown as N/A.")
st.caption(f"Risk-free assumption: {annual_rf_pct:.2f}% p.a. · Reported metrics use {frequency.lower()} observations.")
reference_available = reference_series_available(category_reference, benchmark_history)
reference_fund_is_shriram = bool(re.search(r"\bShriram\b", str(focus.scheme_name), flags=re.I))
reference_scope = (
        "benchmark disclosed for the selected Shriram scheme/category in the latest reviewed source"
    if reference_fund_is_shriram
        else "latest reviewed Shriram category reference; verify the selected peer's own scheme disclosure"
)
if category_reference is not None:
    if benchmark_id == category_reference["benchmark_id"]:
        selected_note = f"Selected benchmark matches the latest reviewed reference: {benchmark_id}. "
    elif benchmark_id:
        selected_note = (
            f"Selected benchmark is a manual override: {benchmark_id} ({focus.benchmark_type}). "
        )
    else:
        selected_note = "No benchmark selected. "
    st.info(
        f"{selected_note}{category_reference['benchmark_id']} is the {reference_scope}, "
        f"confirmed {category_reference['confirmed_as_of']}. "
        + ("Its matching prepared series is available. " if reference_available else
           "Its matching prepared series is not yet available. ")
        + "The historical effective date has not been verified; benchmark-relative metrics "
        "remain manual and should be reviewed before interpreting the selected period."
    )
elif benchmark_id:
    st.info(
        f"Selected benchmark: {benchmark_id} ({focus.benchmark_type}). Confirm that it "
        "matches the selected scheme's disclosed benchmark and return convention."
    )
else:
    st.info(
        "Select a benchmark to calculate Information Ratio, Tracking Error, Alpha/Beta, "
        "and drawdown versus benchmark."
    )
if annual_rf_pct == 0:
    st.caption(
        "Risk-free rate is currently 0% because no risk-free series was supplied. "
        "Sharpe, Sortino, and Alpha use this assumption."
    )

metric_specs = [
    ("Information Ratio", "information_ratio", ".2f", "Benchmark CAGR difference / annualized tracking error"),
    ("Sharpe Ratio", "sharpe_ratio", ".2f", f"Risk-free rate {annual_rf_pct:.2f}% p.a."),
    ("Sortino Ratio", "sortino_ratio", ".2f", "CAGR divided by zero-target downside deviation"),
    ("Tracking Error", "tracking_error", ".2%", f"Annualized {frequency.lower()} active-return volatility"),
    ("IR Rank", "ir_rank", "d", "Rank within category and plan"),
    ("Return Since", "period_return", ".2%", "End NAV / baseline NAV - 1"),
    ("Return Rank", "return_rank", "d", "Rank within category and plan"),
    ("Sharpe Rank", "sharpe_rank", "d", "Rank within category and plan"),
    ("Annualized Volatility", "annualized_volatility", ".2%", f"Annualized {frequency.lower()} return volatility"),
    ("Since Inception Return", "return_since_inception", ".2%", "Cumulative NAV change"),
    ("Since Inception Rank", "return_since_rank", "d", "Rank within category and plan"),
    ("Maximum Drawdown", "max_drawdown", ".2%", "Worst peak-to-trough decline since baseline"),
    ("Drawdown vs Benchmark", "drawdown_vs_benchmark", "+.2%", "Fund maximum drawdown minus benchmark maximum drawdown"),
    ("Alpha", "alpha", "+.2%", "Annualized Jensen regression intercept"),
    ("Beta", "beta", ".2f", "Sensitivity to selected benchmark"),
    ("Expense Ratio", "expense_ratio", ".2%", "Not present in supplied scheme-level data"),
    ("Portfolio Turnover Rate", "portfolio_turnover_rate", ".2%", "Official turnover inputs not supplied"),
    ("Forward Ratio", "forward_ratio", ".2f", "Definition and forward inputs needed"),
]

st.subheader("Fund scorecard")
st.caption("Peer averages are equal-weighted across eligible schemes. Rank 1 is best; unavailable inputs remain N/A.")
rank_fields = {"information_ratio": "ir_rank", "sharpe_ratio": "sharpe_rank", "period_return": "return_rank"}
for offset in range(0, len(metric_specs), 4):
    cards = st.columns(4)
    for card, (label, key, fmt, description) in zip(cards, metric_specs[offset : offset + 4], strict=False):
        raw = focus.get(key, np.nan)
        val = format_metric_value(raw, fmt)
        card.metric(label, val, help=description, border=True)
        if key in metrics:
            average = metrics[key].mean()
            if pd.notna(average):
                card.caption(f"Peer average · {format_metric_value(average, fmt)}")
        rank_key = rank_fields.get(key)
        if rank_key and pd.notna(focus.get(rank_key, np.nan)):
            card.caption(f"Rank {int(focus[rank_key])} / {int(metrics[key].notna().sum())}")
with st.expander("Why some metrics show N/A", expanded=False):
    st.markdown(
        """
        - **Forward Ratio:** not a standardized mutual-fund performance measure. Please specify
          the exact formula or intended metric (for example forward P/E); forecast estimates
          are not supplied.
        - **Expense Ratio:** scheme-level expense-ratio history is absent from the supplied files.
        - **Portfolio Turnover Rate:** holdings snapshots alone are insufficient to calculate
          the official ratio; purchases/sales and period average net assets are needed.
        - **Benchmark metrics:** require a manually selected index because the master has no
          fund-to-benchmark mapping.
        - **Ranks:** calculated only within the selected category and plan peer group; lower is
          better.
        """
    )


def short_fund_name(name: str, max_length: int = 38) -> str:
    """Shorten repeated plan suffixes for chart labels; retain full name in hover/table."""
    label = re.sub(
        r"\s*\(?G\)?\s*-?\s*(Direct|Regular)\s*Plan\s*$", "", str(name), flags=re.I
    ).strip()
    return label if len(label) <= max_length else label[: max_length - 1].rstrip() + "…"


def peer_bar(metric: str, title: str, *, percent: bool = False, ascending: bool = True) -> go.Figure:
    chart_data = metrics.copy()
    chart_data["chart_label"] = chart_data["scheme_name"].map(short_fund_name)
    duplicate_labels = chart_data["chart_label"].duplicated(keep=False)
    chart_data.loc[duplicate_labels, "chart_label"] = chart_data.loc[duplicate_labels].apply(
        lambda row: f"{row.chart_label} · {str(row.scheme_isin)[-4:]}", axis=1
    )
    is_shriram = chart_data.scheme_name.astype(str).str.contains(
        r"\bShriram\b", case=False, regex=True
    )
    chart_data["Fund"] = np.select(
        [chart_data.scheme_id.eq(selected_id), is_shriram],
        ["Focus fund", "Shriram priority"],
        default="Peer funds",
    )
    chart_data = chart_data.dropna(subset=[metric]).sort_values(metric, ascending=ascending)
    fig = px.bar(
        chart_data,
        x=metric,
        y="chart_label",
        color="Fund",
        orientation="h",
        hover_name="scheme_name",
        hover_data={
            "scheme_isin": True,
            metric: ":.2%" if percent else ":.2f",
            "chart_label": False,
        },
        color_discrete_map={"Focus fund": "#087f70", "Shriram priority": "#d38a3d", "Peer funds": "#a1b9c5"},
        title=title,
        labels={metric: "Return" if metric == "period_return" else title, "chart_label": "Fund"},
    )
    fig.update_layout(
        height=max(390, 34 * max(len(chart_data), 1)),
        margin={"l": 245, "r": 28, "t": 65, "b": 55},
        yaxis={"categoryorder": "array", "categoryarray": chart_data.chart_label.tolist()},
        xaxis_tickformat=".0%" if percent else ".2f",
        legend_title_text="",
        font={"family": "Segoe UI, Arial, sans-serif", "size": 12},
    )
    fig.update_traces(marker_line_width=0)
    return fig


formula_text = {
    "information_ratio": "IR = (fund CAGR − benchmark CAGR) ÷ annualized tracking error.",
    "sharpe_ratio": f"Sharpe = (fund CAGR − {annual_rf_pct:.2f}% risk-free rate) ÷ annualized volatility.",
    "sortino_ratio": "Sortino = fund CAGR ÷ annualized downside deviation; target return = 0%.",
    "tracking_error": f"Tracking error = sample SD of {frequency.lower()} active returns × √{FREQUENCIES[frequency][1]}.",
    "period_return": "Return since baseline = ending NAV ÷ baseline NAV − 1.",
    "annualized_volatility": f"Volatility = sample SD of {frequency.lower()} fund returns × √{FREQUENCIES[frequency][1]}.",
    "max_drawdown": "Drawdown = NAV ÷ running peak since baseline − 1; maximum is the lowest drawdown.",
    "drawdown_vs_benchmark": "Fund maximum drawdown − benchmark maximum drawdown over aligned observations.",
    "return_rank": "Rank schemes by return since baseline within the same category and plan; 1 is best.",
    "sharpe_rank": "Rank schemes by Sharpe ratio within the same category and plan; 1 is best.",
}
st.subheader("Peer metric comparisons")
metric_order = st.selectbox("Peer chart order", ["Best first", "Lowest value first"], index=0)
metric_pairs = [
    (("information_ratio", "Information ratio", False), ("sharpe_ratio", "Sharpe ratio", False)),
    (("sortino_ratio", "Sortino ratio", False), ("tracking_error", "Tracking error", True)),
    (("period_return", f"Return since {pd.Timestamp(start_date):%d %b %Y}", True),
     ("annualized_volatility", "Annualized volatility", True)),
    (("max_drawdown", "Maximum drawdown", True),
     ("drawdown_vs_benchmark", "Drawdown vs benchmark", True)),
    (("return_rank", "Return rank (1 is best)", False),
     ("sharpe_rank", "Sharpe rank (1 is best)", False)),
]
for pair in metric_pairs:
    columns = st.columns(2, gap="large")
    for column, (key, title, is_percent) in zip(columns, pair, strict=False):
        with column:
            with st.container(border=True):
                lower_is_better = key in {"tracking_error", "annualized_volatility", "return_rank", "sharpe_rank"}
                ascending = (metric_order == "Best first") == lower_is_better
                chart = peer_bar(key, title, percent=is_percent, ascending=ascending)
                st.plotly_chart(chart, width="stretch", alt=f"{title} comparison for the selected fund and peers.")
                st.caption(f"Formula · {formula_text.get(key, title)}")

with st.container(border=True):
    st.subheader("Risk and return map")
    risk_data = metrics.dropna(subset=["annualized_volatility", "annualized_return"]).copy()
    risk_data["Coverage group"] = np.select(
        [risk_data.scheme_id.eq(selected_id), risk_data.scheme_name.astype(str).str.contains(r"\bShriram\b", case=False, regex=True)],
        ["Focus fund", "Shriram priority"], default="Peer funds",
    )
    risk_scatter = px.scatter(
        risk_data,
        x="annualized_volatility",
        y="annualized_return",
        color="Coverage group",
        size="observations",
        hover_name="scheme_name",
        hover_data=["sharpe_ratio", "sortino_ratio", "max_drawdown"],
        color_discrete_map={"Focus fund": "#087f70", "Shriram priority": "#d38a3d", "Peer funds": "#aab7c4"},
        title="Annualized return versus annualized volatility",
    )
    risk_scatter.update_layout(height=480, xaxis_tickformat=".0%", yaxis_tickformat=".0%", legend_title_text="")
    st.plotly_chart(risk_scatter, width="stretch", alt="Peer funds compared by annualized return and annualized volatility.")
    st.caption(f"Annualized return = (ending NAV ÷ baseline NAV)^(365.25 ÷ elapsed days) − 1. Volatility = sample SD of {frequency.lower()} returns × √{FREQUENCIES[frequency][1]}.")
st.subheader("Scheme performance")
st.caption("Follow the selected fund against its peers; use the highlighted peer slicer and log-scale toggle to inspect the range.")
frequency_rule, periods_per_year, cadence_limit = FREQUENCIES[frequency]
log_scale = st.toggle("Use logarithmic growth scale", value=True)
growth_paths = peer_growth_paths(
    data, category, plan, start_date=start_date, end_date=as_of, frequency=frequency
)
if not growth_paths.empty:
    selected_path = growth_paths.loc[growth_paths.scheme_id.eq(selected_id)]
    if not selected_path.empty:
        growth_fig = go.Figure()
        for scheme_id, path_rows in growth_paths.groupby("scheme_id", sort=False):
            if scheme_id == selected_id or scheme_id == peer_id:
                continue
            scheme_name = str(path_rows.scheme_name.iloc[0])
            is_shriram = bool(re.search(r"\bShriram\b", scheme_name, flags=re.I))
            trace_name = "Shriram priority" if is_shriram else "Peer funds"
            growth_fig.add_trace(go.Scatter(
                x=path_rows.date, y=path_rows.growth_index, mode="lines",
                name=trace_name, legendgroup=trace_name,
                showlegend=not any(trace.name == trace_name for trace in growth_fig.data),
                line={
                    "color": "rgba(211,138,61,0.78)" if is_shriram else "rgba(149,169,183,0.30)",
                    "width": 1.8 if is_shriram else 1,
                },
                hovertemplate=f"%{{x|%d %b %Y}}<br>{trace_name}: %{{y:.2f}}<extra></extra>",
            ))
        average_path = growth_paths.groupby("date", as_index=False).growth_index.mean()
        growth_fig.add_trace(go.Scatter(
            x=average_path.date, y=average_path.growth_index, mode="lines",
            name="Category average", line={"color": "#3987b7", "width": 2.5},
            hovertemplate="%{x|%d %b %Y}<br>Category average: %{y:.2f}<extra></extra>",
        ))
        if peer_id:
            peer_path = growth_paths.loc[growth_paths.scheme_id.eq(peer_id)]
            if not peer_path.empty:
                growth_fig.add_trace(go.Scatter(
                    x=peer_path.date, y=peer_path.growth_index, mode="lines+markers",
                    name="Highlighted peer", line={"color": "#d38a3d", "width": 2.5},
                    hovertemplate="%{x|%d %b %Y}<br>Peer: %{y:.2f}<extra></extra>",
                ))
        growth_fig.add_trace(go.Scatter(
            x=selected_path.date, y=selected_path.growth_index, mode="lines+markers",
            name=str(focus.scheme_name), line={"color": "#087f70", "width": 3},
            hovertemplate="%{x|%d %b %Y}<br>Selected fund: %{y:.2f}<extra></extra>",
        ))
        growth_fig.add_hline(y=100, line_dash="dash", line_color="#9aaab2", opacity=0.8)
        growth_fig.update_layout(
            height=540, hovermode="x unified",
            yaxis={"title": "Growth index (baseline = 100)", "type": "log" if log_scale else "linear"},
            xaxis_title="Date", legend_title_text="",
            title=f"Growth of 100 · {frequency.lower()} observations",
            margin={"l": 70, "r": 35, "t": 70, "b": 55},
        )
        st.plotly_chart(growth_fig, width="stretch", alt="Growth of 100 for the selected fund, category average, highlighted peer, and peer schemes.")
        st.caption("Formula · Growth index = 100 × NAV ÷ NAV at the selected baseline. Category average is equal-weighted across schemes with data at each date.")
    else:
        st.warning(f"The selected fund has insufficient {frequency.lower()} observations for a growth path.")
else:
    st.warning(f"No peer growth paths are available at {frequency.lower()} frequency. Choose another frequency or refresh the prepared local data.")

focus_dd = drawdowns.loc[drawdowns.scheme_id.eq(selected_id)]
if not focus_dd.empty:
    dd_fig = px.area(
        focus_dd, x="date", y="drawdown", title="Selected fund drawdown",
        labels={"date": "Date", "drawdown": "Drawdown"},
    )
    dd_fig.update_traces(line_color="#c44e52", fillcolor="rgba(196,78,82,0.22)")
    dd_fig.update_layout(height=390, yaxis_tickformat=".0%")
    st.plotly_chart(dd_fig, width="stretch", alt="Selected fund drawdown from its running peak.")
    st.caption("Formula · Drawdown = NAV ÷ running peak since the selected baseline − 1.")

if benchmark_id:
    st.subheader("Benchmark-relative view")
    bm_rows = benchmark_history.loc[
        benchmark_history.benchmark_id.eq(benchmark_id)
        & benchmark_history.is_valid.astype(str).str.casefold().isin({"true", "1", "yes"})
    ].copy()
    bm_rows["date"] = pd.to_datetime(bm_rows["date"], errors="coerce")
    bm_rows["close"] = pd.to_numeric(bm_rows["close"], errors="coerce")
    bm_rows = bm_rows.dropna(subset=["date", "close"]).sort_values("date")
    benchmark_series = bm_rows.set_index("date")["close"].resample(frequency_rule).last().dropna()
    fund_series = subset.loc[subset.scheme_id.eq(selected_id)].set_index("nav_date")["nav"]
    fund_series = pd.to_numeric(fund_series, errors="coerce").resample(frequency_rule).last().dropna()
    common = pd.concat([fund_series.rename("Fund"), benchmark_series.rename("Benchmark")], axis=1).dropna()
    common = common.loc[(common.index >= pd.Timestamp(start_date) - pd.Timedelta(days=cadence_limit))
                        & (common.index <= pd.Timestamp(as_of))]
    if len(common) > 1:
        wealth = common / common.iloc[0] * 100
        paths_fig = px.line(
            wealth.reset_index(names="date"), x="date", y=["Fund", "Benchmark"],
            title=f"Growth of 100 · {focus.scheme_name} versus {benchmark_id}",
            color_discrete_map={"Fund": "#087f70", "Benchmark": "#d38a3d"},
            labels={"value": "Growth index", "variable": "Series"},
        )
        paths_fig.update_layout(height=450, hovermode="x unified")
        st.plotly_chart(paths_fig, width="stretch", alt="Selected fund and benchmark growth on the same selected frequency.")
        st.caption("Formula · Growth of 100 = 100 × NAV or benchmark level ÷ its baseline value.")
        common_dd = pd.DataFrame({
            "Fund": common.Fund / common.Fund.cummax() - 1.0,
            "Benchmark": common.Benchmark / common.Benchmark.cummax() - 1.0,
        }).reset_index(names="date")
        dd_compare = px.line(
            common_dd, x="date", y=["Fund", "Benchmark"],
            title="Drawdown versus benchmark",
            color_discrete_map={"Fund": "#087f70", "Benchmark": "#d38a3d"},
            labels={"value": "Drawdown", "variable": "Series"},
        )
        dd_compare.update_layout(height=430, yaxis_tickformat=".0%", hovermode="x unified")
        st.plotly_chart(dd_compare, width="stretch", alt="Fund and benchmark drawdown paths on aligned observations.")
        st.caption("Formula · Each series drawdown = value ÷ its running peak since the aligned baseline − 1.")
    else:
        st.info(f"Not enough overlapping {frequency.lower()} observations for the benchmark comparison.")

st.subheader("Peer metric heatmap")
st.caption("Compare funds across return and risk measures. Blank cells mean the required inputs or history are unavailable.")
heat_cols = [
    ("period_return", "Period Return"),
    ("sharpe_ratio", "Sharpe"),
    ("sortino_ratio", "Sortino"),
    ("information_ratio", "Info Ratio"),
    ("max_drawdown", "Max Drawdown"),
]
heat = metrics.set_index("scheme_name")[[k for k, _ in heat_cols]].copy()
heat.columns = [label for _, label in heat_cols]
heat = heat.rename(index=lambda name: f"★ {name}" if name == focus.scheme_name else name)
if heat.notna().any().any():
    heat_fig = px.imshow(
        heat,
        aspect="auto",
        color_continuous_scale="RdYlGn",
        color_continuous_midpoint=0,
        title="Metric values by fund (blank where unavailable)",
    )
    heat_fig.update_layout(height=max(380, len(heat) * 24))
    st.plotly_chart(
        heat_fig,
        width="stretch",
        alt="Heatmap comparing return and risk metrics across peer funds.",
    )
else:
    st.info("Heatmap unavailable for this peer group and benchmark selection.")
st.caption("Heatmap cells show the raw selected-period metric values; blank cells indicate unavailable inputs or insufficient frequency coverage.")

st.subheader("Peer metrics table")
st.caption(f"Scheme-level results for the selected {frequency.lower()} window. N/A means required source inputs or observation coverage are unavailable.")
display_cols = [
    "scheme_name", "priority_group", "period_return", "annualized_return", "return_rank",
    "return_since_inception", "return_since_rank", "sharpe_ratio", "sharpe_rank",
    "sortino_ratio", "information_ratio", "ir_rank", "tracking_error",
    "annualized_volatility", "alpha", "beta", "max_drawdown",
    "drawdown_vs_benchmark", "expense_ratio", "portfolio_turnover_rate",
    "forward_ratio", "observations",
]
display_labels = {
    "scheme_name": "Fund", "priority_group": "Coverage group", "period_return": "Return Since",
    "annualized_return": "CAGR", "return_rank": "Return Rank",
    "return_since_inception": "Since Inception Return",
    "return_since_rank": "Since Inception Rank", "sharpe_ratio": "Sharpe Ratio",
    "sharpe_rank": "Sharpe Rank", "sortino_ratio": "Sortino Ratio",
    "information_ratio": "Information Ratio", "ir_rank": "IR Rank",
    "tracking_error": "Tracking Error", "annualized_volatility": "Annualized Volatility",
    "alpha": "Alpha", "beta": "Beta", "max_drawdown": "Maximum Drawdown",
    "drawdown_vs_benchmark": "Drawdown vs Benchmark", "expense_ratio": "Expense Ratio",
    "portfolio_turnover_rate": "Portfolio Turnover Rate",
    "forward_ratio": "Forward Ratio", "observations": "Period observations",
}
table_source = metrics.copy()
table_source["priority_group"] = np.where(
    table_source.scheme_name.astype(str).str.contains(r"\bShriram\b", case=False, regex=True),
    "Shriram priority", "Peer",
)
display_table = table_source[display_cols].rename(columns=display_labels)
st.dataframe(
    display_table.style.format({
        "Return Since": "{:.2%}", "CAGR": "{:.2%}",
        "Since Inception Return": "{:.2%}", "Sharpe Ratio": "{:.2f}",
        "Sortino Ratio": "{:.2f}", "Information Ratio": "{:.2f}",
        "Tracking Error": "{:.2%}", "Annualized Volatility": "{:.2%}",
        "Alpha": "{:.2%}", "Beta": "{:.2f}", "Maximum Drawdown": "{:.2%}",
        "Drawdown vs Benchmark": "{:+.2%}", "Expense Ratio": "{:.2%}",
        "Portfolio Turnover Rate": "{:.2%}", "Forward Ratio": "{:.2f}",
        "Return Rank": "{:.0f}", "Since Inception Rank": "{:.0f}",
        "Sharpe Rank": "{:.0f}", "IR Rank": "{:.0f}",
        "Period observations": "{:.0f}",
    }, na_rep="N/A"),
    hide_index=True, width="stretch", alt="Fund peer metrics with return, risk, coverage and rank values.",
)
st.download_button(
    "Download peer metrics CSV",
    metrics.to_csv(index=False).encode("utf-8"),
    file_name=f"{re.sub(r'[^a-z0-9]+', '-', category.lower()).strip('-')}-{plan.lower()}-{frequency.lower()}-metrics.csv",
    mime="text/csv",
)

with st.expander("Definitions and interpretation"):
    st.markdown(f"""
    - **Period return:** ending NAV ÷ baseline NAV − 1.
    - **CAGR:** (ending value ÷ starting value)^(365.25 ÷ elapsed calendar days) − 1.
    - **Annualized volatility:** sample standard deviation of {frequency.lower()} returns × √{FREQUENCIES[frequency][1]}.
    - **Tracking error:** sample standard deviation of aligned active returns × √{FREQUENCIES[frequency][1]}.
    - **Information Ratio:** (aligned fund CAGR − aligned benchmark CAGR) ÷ annualized tracking error.
    - **Downside deviation:** √({FREQUENCIES[frequency][1]} × mean(min(period return, 0)^2)); target return is 0%.
    - **Sortino:** fund CAGR ÷ downside deviation. **Sharpe:** (fund CAGR − {annual_rf_pct:.2f}% risk-free rate) ÷ annualized volatility.
    - **Drawdown:** periodic NAV ÷ running peak since the selected baseline − 1.
    - Ratios and ranks use the same category and plan peer group. The report shows one chosen frequency at a time.
    - Expense ratio and official turnover rate need scheme-level inputs. The supplied sources do not provide them.
    """)

formula_by_metric = {
    "period_return": "Return since baseline = ending NAV ÷ baseline NAV − 1.",
    "annualized_return": "CAGR = (ending value ÷ starting value)^(365.25 ÷ elapsed calendar days) − 1.",
    "information_ratio": "IR = (aligned fund CAGR − aligned benchmark CAGR) ÷ annualized tracking error.",
    "sharpe_ratio": f"Sharpe = (fund CAGR − {annual_rf_pct:.2f}% risk-free rate) ÷ annualized volatility.",
    "sortino_ratio": "Sortino = fund CAGR ÷ annualized downside deviation; target return = 0%.",
    "tracking_error": f"Tracking error = sample SD of aligned {frequency.lower()} excess returns × √{FREQUENCIES[frequency][1]}.",
    "annualized_volatility": f"Volatility = sample SD of {frequency.lower()} fund returns × √{FREQUENCIES[frequency][1]}.",
    "max_drawdown": "Drawdown = periodic NAV ÷ running peak since baseline − 1; maximum is the lowest drawdown.",
    "drawdown_vs_benchmark": "Fund maximum drawdown − benchmark maximum drawdown on aligned observations.",
    "alpha": "Annualized Jensen regression intercept using aligned periodic returns and the selected risk-free rate.",
    "beta": "Covariance(fund returns, benchmark returns) ÷ variance(benchmark returns).",
    "return_rank": "Rank by return since baseline within category and plan; 1 is best.",
    "sharpe_rank": "Rank by Sharpe ratio within category and plan; 1 is best.",
    "ir_rank": "Rank by Information Ratio within category and plan; 1 is best.",
    "return_since_inception": "Latest available NAV ÷ first available NAV − 1.",
    "expense_ratio": "Not available: scheme-level expense data is not present in the supplied inputs.",
    "portfolio_turnover_rate": "Not available: official turnover inputs are not present in the supplied inputs.",
    "forward_ratio": "Not calculated: a definition and forward estimates are required.",
}
report_metric_labels = {
    "scheme_name": "Fund", "priority_group": "Coverage group", "period_return": "Return Since", "annualized_return": "CAGR",
    "return_rank": "Return Rank", "return_since_inception": "Since Inception Return",
    "return_since_rank": "Since Inception Rank", "sharpe_ratio": "Sharpe Ratio",
    "sharpe_rank": "Sharpe Rank", "sortino_ratio": "Sortino Ratio",
    "information_ratio": "Information Ratio", "ir_rank": "IR Rank",
    "tracking_error": "Tracking Error", "annualized_volatility": "Annualized Volatility",
    "alpha": "Alpha", "beta": "Beta", "max_drawdown": "Maximum Drawdown",
    "drawdown_vs_benchmark": "Drawdown vs Benchmark", "expense_ratio": "Expense Ratio",
    "portfolio_turnover_rate": "Portfolio Turnover Rate", "forward_ratio": "Forward Ratio",
    "observations": "Period observations",
}
report_table = table_source[display_cols].rename(columns=report_metric_labels).copy()
report_table["Fund"] = report_table["Fund"].map(html.escape)
percent_columns = [
    "Return Since", "CAGR", "Since Inception Return", "Tracking Error",
    "Annualized Volatility", "Alpha", "Maximum Drawdown", "Drawdown vs Benchmark",
    "Expense Ratio", "Portfolio Turnover Rate",
]
for column in percent_columns:
    report_table[column] = report_table[column].map(lambda value: f"{value:.2%}" if pd.notna(value) else "N/A")
for column in ["Sharpe Ratio", "Sortino Ratio", "Information Ratio", "Beta", "Forward Ratio"]:
    report_table[column] = report_table[column].map(lambda value: f"{value:.2f}" if pd.notna(value) else "N/A")
for column in ["Return Rank", "Since Inception Rank", "Sharpe Rank", "IR Rank", "Period observations"]:
    report_table[column] = report_table[column].map(lambda value: str(int(value)) if pd.notna(value) else "N/A")
table_html = report_table.to_html(index=False, escape=False, border=0, na_rep="N/A", classes="peer-table")

def metric_display(key: str, format_spec: str) -> str:
    value = focus.get(key, np.nan)
    return format_metric_value(value, format_spec)

card_reasons = {
    "Information Ratio": "Needs a selected benchmark and overlapping observations.",
    "IR Rank": "Needs valid Information Ratios for the peer group.",
    "Tracking Error": "Needs aligned fund and benchmark observations.",
    "Drawdown vs Benchmark": "Needs a selected benchmark and overlapping history.",
    "Alpha": "Needs a selected benchmark and sufficient aligned returns.",
    "Beta": "Needs a selected benchmark with varying returns.",
    "Expense Ratio": "Scheme-level expense-ratio data was not supplied.",
    "Portfolio Turnover Rate": "Official turnover inputs were not supplied.",
    "Forward Ratio": "A definition and forward estimates are needed.",
    "Sharpe Ratio": "Needs sufficient observations and non-zero volatility.",
    "Sortino Ratio": "Needs negative-return observations to estimate downside deviation.",
    "Return Rank": "Insufficient observations for the selected frequency and range.",
    "Sharpe Rank": "Insufficient valid Sharpe values in this peer group.",
    "Return Since": "Insufficient data near the selected baseline or end date.",
    "Since Inception Return": "Needs at least two valid NAV observations.",
    "Since Inception Rank": "Needs at least two valid NAV observations.",
    "Maximum Drawdown": "Insufficient observations for the selected frequency and range.",
}
metric_card_html = []
html_metric_order = [
    "Information Ratio", "Sharpe Ratio", "Sortino Ratio", "Tracking Error",
    "IR Rank", "Return Since", "Return Rank", "Sharpe Rank",
    "Annualized Volatility", "Maximum Drawdown", "Drawdown vs Benchmark",
    "Since Inception Return", "Since Inception Rank", "Alpha", "Beta",
    "Expense Ratio", "Portfolio Turnover Rate", "Forward Ratio",
]
specs_by_label = {label: (key, format_spec, description) for label, key, format_spec, description in metric_specs}
for label in html_metric_order:
    key, format_spec, description = specs_by_label[label]
    value = metric_display(key, format_spec)
    reason = card_reasons.get(label, description) if value == "N/A" else description
    metric_card_html.append(
        f"<article class='metric'><span>{html.escape(label)}</span>"
        f"<strong>{html.escape(value)}</strong><small>{html.escape(reason)}</small></article>"
    )

report_charts = []
chart_specs = [
    ("period_return", "Return since baseline", True),
    ("information_ratio", "Information Ratio", False),
    ("sharpe_ratio", "Sharpe Ratio", False),
    ("sortino_ratio", "Sortino Ratio", False),
    ("tracking_error", "Tracking Error", True),
    ("annualized_volatility", "Annualized Volatility", True),
    ("max_drawdown", "Maximum Drawdown", True),
    ("drawdown_vs_benchmark", "Drawdown vs Benchmark", True),
    ("return_rank", "Return Rank (1 is best)", False),
    ("sharpe_rank", "Sharpe Rank (1 is best)", False),
    ("ir_rank", "IR Rank (1 is best)", False),
    ("return_since_inception", "Since Inception Return", True),
    ("alpha", "Alpha", True), ("beta", "Beta", False),
    ("expense_ratio", "Expense Ratio", True),
    ("portfolio_turnover_rate", "Portfolio Turnover Rate", True),
    ("forward_ratio", "Forward Ratio", False),
]
include_plotly = True
for metric_key, metric_title, is_percent in chart_specs:
    if metrics[metric_key].notna().any():
        lower_is_better = metric_key in {"tracking_error", "annualized_volatility", "return_rank", "sharpe_rank", "ir_rank"}
        ascending = (metric_order == "Best first") == lower_is_better
        chart = peer_bar(metric_key, metric_title, percent=is_percent, ascending=ascending)
        chart_html = chart.to_html(full_html=False, include_plotlyjs=include_plotly, config={"responsive": True, "displaylogo": False})
        include_plotly = False
        report_charts.append(
            f"<section class='chart-section'><h2>{html.escape(metric_title)}</h2>"
            f"<p class='chart-meta'>{frequency} · {html.escape(str(start_date))} to {html.escape(latest_date)} · {int(metrics[metric_key].notna().sum())} eligible schemes</p>"
            f"<div class='chart-body'>{chart_html}</div>"
            f"<p class='formula'>Formula · {html.escape(formula_by_metric.get(metric_key, metric_title))}</p></section>"
        )

if not growth_paths.empty:
    report_growth = go.Figure()
    for scheme_id, path_rows in growth_paths.groupby("scheme_id", sort=False):
        if scheme_id in {selected_id, peer_id}:
            continue
        scheme_name = str(path_rows.scheme_name.iloc[0])
        is_shriram = bool(re.search(r"\bShriram\b", scheme_name, flags=re.I))
        trace_name = "Shriram priority" if is_shriram else "Peer funds"
        report_growth.add_trace(go.Scatter(
            x=path_rows.date, y=path_rows.growth_index, mode="lines", name=trace_name,
            legendgroup=trace_name, showlegend=not any(trace.name == trace_name for trace in report_growth.data),
            line={
                "color": "rgba(211,138,61,0.78)" if is_shriram else "rgba(149,169,183,0.30)",
                "width": 1.8 if is_shriram else 1,
            },
        ))
    avg_growth = growth_paths.groupby("date", as_index=False).growth_index.mean()
    report_growth.add_trace(go.Scatter(x=avg_growth.date, y=avg_growth.growth_index, mode="lines", name="Category average", line={"color": "#3987b7", "width": 2.5}))
    if peer_id:
        report_peer = growth_paths.loc[growth_paths.scheme_id.eq(peer_id)]
        if not report_peer.empty:
            report_growth.add_trace(go.Scatter(x=report_peer.date, y=report_peer.growth_index, mode="lines", name="Highlighted peer", line={"color": "#d38a3d", "width": 2.5}))
    report_selected = growth_paths.loc[growth_paths.scheme_id.eq(selected_id)]
    if not report_selected.empty:
        report_growth.add_trace(go.Scatter(x=report_selected.date, y=report_selected.growth_index, mode="lines", name=str(focus.scheme_name), line={"color": "#087f70", "width": 3}))
    report_growth.add_hline(y=100, line_dash="dash", line_color="#9aaab2")
    report_growth.update_layout(height=500, hovermode="x unified", yaxis={"title": "Growth index (baseline = 100)", "type": "log" if log_scale else "linear"}, title="Scheme performance · peer range and category average", legend_title_text="")
    growth_html = report_growth.to_html(full_html=False, include_plotlyjs=include_plotly, config={"responsive": True, "displaylogo": False})
    include_plotly = False
    report_charts.append(
        "<section class='chart-section chart-wide'><h2>Scheme performance</h2>"
        f"<p class='chart-meta'>Growth of 100 · {frequency} observations · selected fund, category average and peers</p>"
        f"{growth_html}<p class='formula'>Formula · Growth index = 100 × NAV ÷ NAV at the selected baseline. Category average is equal-weighted across schemes available at each date.</p></section>"
    )

if benchmark_id:
    report_bench = benchmark_history.loc[
        benchmark_history.benchmark_id.eq(benchmark_id)
        & benchmark_history.is_valid.astype(str).str.casefold().isin({"true", "1", "yes"})
    ].copy()
    report_bench["date"] = pd.to_datetime(report_bench.date, errors="coerce")
    report_bench["close"] = pd.to_numeric(report_bench.close, errors="coerce")
    report_bench = report_bench.dropna(subset=["date", "close"]).sort_values("date")
    report_bench_series = report_bench.set_index("date").close.resample(frequency_rule).last().dropna()
    report_fund_series = subset.loc[subset.scheme_id.eq(selected_id)].set_index("nav_date").nav.resample(frequency_rule).last().dropna()
    report_paths = pd.concat([report_fund_series.rename("Fund"), report_bench_series.rename("Benchmark")], axis=1).dropna()
    report_paths = report_paths.loc[(report_paths.index >= pd.Timestamp(start_date) - pd.Timedelta(days=cadence_limit)) & (report_paths.index <= pd.Timestamp(as_of))]
    if len(report_paths) > 1:
        report_dd = pd.DataFrame({
            "Fund": report_paths.Fund / report_paths.Fund.cummax() - 1.0,
            "Benchmark": report_paths.Benchmark / report_paths.Benchmark.cummax() - 1.0,
        }).reset_index(names="date")
        report_dd_fig = px.line(report_dd, x="date", y=["Fund", "Benchmark"], title="Drawdown versus benchmark", color_discrete_map={"Fund": "#087f70", "Benchmark": "#d38a3d"}, labels={"value": "Drawdown", "variable": "Series"})
        report_dd_fig.update_layout(height=420, yaxis_tickformat=".0%", hovermode="x unified")
        dd_html = report_dd_fig.to_html(full_html=False, include_plotlyjs=include_plotly, config={"responsive": True, "displaylogo": False})
        include_plotly = False
        report_charts.append(
            "<section class='chart-section chart-wide'><h2>Drawdown versus benchmark</h2>"
            f"<p class='chart-meta'>{html.escape(benchmark_id)} · aligned {frequency.lower()} observations</p>{dd_html}"
            f"<p class='formula'>Formula · Each drawdown = periodic value ÷ running peak since the selected baseline − 1.</p></section>"
        )

benchmark_kind = str(focus.benchmark_type).upper() if benchmark_id else ""
if benchmark_id:
    benchmark_note = (
        f"Selected benchmark: {html.escape(benchmark_id)} ({html.escape(benchmark_kind)}). "
        + ("PRI excludes dividends." if benchmark_kind == "PRI" else
           "TRI includes reinvested income as defined by the source." if benchmark_kind == "TRI" else
           "Check the benchmark return convention before interpretation.")
    )
else:
    benchmark_note = "Benchmark-relative measures are unavailable until a benchmark is selected."
if category_reference is not None:
    benchmark_note += (
        f" Latest reviewed Shriram category reference: {html.escape(category_reference['benchmark_id'])} "
        f"({html.escape(category_reference['series_type'])}, confirmed "
        f"{html.escape(category_reference['confirmed_as_of'])}); historical effective date "
        "is unverified. Treat as a reference until scheme history is checked."
    )
    benchmark_note += (
        " Source: <a href='"
        + html.escape(str(category_reference["source_url"]), quote=True)
        + "' target='_blank' rel='noopener noreferrer'>official Shriram factsheet</a>."
    )
top_cards = "".join(metric_card_html)
charts_html = "".join(report_charts)
report = Path("templates/fund_peer_report.html").read_text(encoding="utf-8")
report_values = {
    "__PAGE_TITLE__": f"{html.escape(str(focus.scheme_name))} · Fund Peer Comparison",
    "__CATEGORY__": html.escape(category), "__FOCUS_FUND__": html.escape(str(focus.scheme_name)),
    "__PLAN__": html.escape(plan), "__AS_OF__": html.escape(latest_date),
    "__DATE_RANGE__": html.escape(f"{pd.Timestamp(start_date):%d %b %Y} to {pd.Timestamp(as_of):%d %b %Y}"),
    "__FREQUENCY__": html.escape(frequency), "__RISK_FREE__": html.escape(f"{annual_rf_pct:.2f}% p.a."),
    "__PERIOD__": "", "__PEER_COUNT__": str(len(metrics)),
    "__BENCHMARK__": html.escape(benchmark_id or "No benchmark selected"),
    "__BENCHMARK_NOTE__": benchmark_note, "__METRIC_CARDS__": top_cards,
    "__CHART_SECTIONS__": charts_html, "__METRICS_TABLE__": table_html,
}
for placeholder, value in report_values.items():
    report = report.replace(placeholder, value)
st.download_button(
    f"Download {frequency.lower()} interactive HTML report",
    report.encode("utf-8"),
    file_name=f"{re.sub(r'[^a-z0-9]+', '-', category.lower()).strip('-')}-{plan.lower()}-{frequency.lower()}-peer-report.html",
    mime="text/html",
)

