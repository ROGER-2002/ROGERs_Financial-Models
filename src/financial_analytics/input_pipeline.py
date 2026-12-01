"""Prepare canonical local NAV and benchmark CSVs from approved Excel inputs.

The original workbooks are read-only inputs. This first-stage pipeline deliberately
leaves wide stock history and portfolio holdings for a later, source-specific pass.
"""

from __future__ import annotations

import argparse
import logging
import re
from datetime import date, datetime
from logging.handlers import RotatingFileHandler
from numbers import Real
from pathlib import Path
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)

NAV_COLUMNS = {
    "Scheme Code": "scheme_code",
    "Scheme Name": "scheme_name",
    "SD_Scheme ISIN": "scheme_isin",
    "SD_Category": "category",
    "NAV_NAV Date": "nav_date",
    "NAV_Adjusted NAV": "nav",
}

INDEX_BENCHMARK_IDS = {
    "LARGECAP 100": "NIFTY 100",
    "MIDCAP 150": "NIFTY MIDCAP 150",
    "NIFTY 500": "NIFTY 500",
    "SMALLCAP 100": "NIFTY SMALLCAP 100",
}

PRIORITY_CATEGORY_ALIASES = {
    "aggressive hybrid": "Aggressive Hybrid Fund",
    "flexi cap": "Flexi Cap Fund",
    "overnight": "Overnight Fund",
    "liquid_fund": "Liquid",
}

PRIORITY_BENCHMARKS = {
    "nifty liquid index a-i": ("NIFTY Liquid Index A-I", "TRI"),
    "nifty 1d rate index": ("NIFTY 1D Rate Index", "TRI"),
    "crisil liquid overnight index": ("CRISIL Liquid Overnight Index", "TRI"),
    "nifty money market index a-i": ("NIFTY Money Market Index A-I TRI", "TRI"),
    "crisil 1 yr t-bill index": ("Crisil 1 Yr T-Bill Index", "TRI"),
    "nifty 500 tri": ("NIFTY 500 TRI", "TRI"),
    "nifty 50 tri": ("NIFTY 50 TRI", "TRI"),
    "crisil hybrid 35+65 - aggressive index": (
        "CRISIL Hybrid 35+65-Aggressive Index",
        "TRI",
    ),
    "crisil hybrid 50+50 - moderate index": (
        "CRISIL Hybrid 50+50 Moderate Index",
        "TRI",
    ),
    "nifty50 tri (70%) + nifty sd debt (20%) + gold (8%) + silver (2%)": (
        "SHRIRAM MAA COMPOSITE 70-20-8-2",
        "TRI",
    ),
}

PRIORITY_BENCHMARK_COMPONENTS = {
    "nifty short duration debt index": "NIFTY Short Duration Debt Index",
    "gold": "Gold",
    "silver": "Silver",
}


def parse_excel_date(value: Any) -> Any:
    """Convert dates, Excel serials, and readable date strings to timestamps."""
    if value is None or pd.isna(value):
        return pd.NaT
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return pd.Timestamp(value).normalize()
    if isinstance(value, Real) and not isinstance(value, bool):
        if 0 <= float(value) < 100000:
            return (pd.Timestamp("1899-12-30") + pd.to_timedelta(value, unit="D")).normalize()
        return pd.NaT
    return pd.to_datetime(value, errors="coerce", dayfirst=True)


def _identifier(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, Real) and not isinstance(value, bool):
        if float(value).is_integer():
            return str(int(value))
    cleaned = str(value).strip()
    return cleaned or None


def _strings(series: pd.Series) -> pd.Series:
    return series.map(_identifier).astype("string")


def _mark_issues(
    frame: pd.DataFrame,
    rules: list[tuple[pd.Series, str]],
) -> pd.DataFrame:
    issues: list[list[str]] = [[] for _ in range(len(frame))]
    for mask, code in rules:
        flags = mask.fillna(False).tolist()
        for position, flagged in enumerate(flags):
            if flagged:
                issues[position].append(code)
    result = frame.copy()
    result["quality_issue_codes"] = [";".join(row) for row in issues]
    result["is_valid"] = result["quality_issue_codes"].eq("")
    return result


def canonicalize_nav_frame(
    frame: pd.DataFrame,
    *,
    plan_type: str,
    source_file: str,
    source_sheet: str,
) -> pd.DataFrame:
    """Map one supplied direct or regular NAV worksheet to the canonical schema."""
    missing = [column for column in NAV_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"Missing expected NAV columns: {', '.join(missing)}")

    data = frame.rename(columns=NAV_COLUMNS).copy()
    data["scheme_code"] = _strings(data["scheme_code"])
    data["scheme_isin"] = _strings(data["scheme_isin"])
    data["scheme_name"] = data["scheme_name"].astype("string").str.strip()
    data["category"] = data["category"].astype("string").str.strip()
    data["plan_type"] = plan_type
    data["scheme_id"] = data["scheme_isin"]
    fallback = data["scheme_code"].notna() & data["scheme_id"].isna()
    data.loc[fallback, "scheme_id"] = plan_type + ":" + data.loc[fallback, "scheme_code"]
    data["nav_date"] = data["nav_date"].map(parse_excel_date)
    data["nav"] = pd.to_numeric(data["nav"], errors="coerce")
    data["source_file"] = source_file
    data["source_sheet"] = source_sheet
    data["source_row"] = list(range(2, len(data) + 2))

    duplicate = data.duplicated(["scheme_id", "plan_type", "nav_date"], keep=False)
    rules = [
        (data["scheme_id"].isna(), "missing_scheme_identifier"),
        (data["nav_date"].isna(), "invalid_nav_date"),
        (data["nav"].isna(), "invalid_nav_value"),
        (data["nav"].notna() & data["nav"].le(0), "non_positive_nav"),
        (duplicate & data["scheme_id"].notna() & data["nav_date"].notna(), "duplicate_scheme_date"),
    ]
    data = _mark_issues(data, rules)
    columns = [
        "scheme_id",
        "scheme_code",
        "scheme_isin",
        "scheme_name",
        "category",
        "plan_type",
        "nav_date",
        "nav",
        "source_file",
        "source_sheet",
        "source_row",
        "quality_issue_codes",
        "is_valid",
    ]
    return data[columns]


def canonicalize_wide_nav_matrix(frame: pd.DataFrame, *, source_file: str, source_sheet: str) -> pd.DataFrame:
    """Convert the supplied wide Direct NAV peer matrix into canonical long rows."""
    required = {"ISIN", "Category", "Scheme Name"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"Wide NAV matrix is missing columns: {', '.join(sorted(missing))}")
    date_columns = [
        column for column in frame.columns
        if column not in required and not pd.isna(parse_excel_date(column))
    ]
    if not date_columns:
        raise ValueError("Wide NAV matrix has no date columns.")
    wide = frame.copy()
    wide["__matrix_row"] = range(2, len(wide) + 2)
    long = wide.melt(
        id_vars=["ISIN", "Category", "Scheme Name", "__matrix_row"],
        value_vars=date_columns,
        var_name="NAV_NAV Date",
        value_name="NAV_Adjusted NAV",
    )
    unavailable = long["NAV_Adjusted NAV"].astype("string").str.strip().str.casefold().isin(
        {"", "#n/a", "n/a", "na", "nan", "none"}
    )
    long = long.loc[~unavailable & long["NAV_Adjusted NAV"].notna()].copy()
    long["Scheme Code"] = pd.NA
    long["SD_Scheme ISIN"] = long["ISIN"]
    long["SD_Category"] = long["Category"]
    matrix_rows = long["__matrix_row"].to_numpy()
    canonical = canonicalize_nav_frame(
        long, plan_type="Direct", source_file=source_file, source_sheet=source_sheet
    )
    canonical["source_row"] = matrix_rows
    return canonical

def canonicalize_index_frame(
    frame: pd.DataFrame,
    *,
    benchmark_id: str,
    date_column: str,
    value_column: str,
    series_type: str,
    source_file: str,
    source_sheet: str,
) -> pd.DataFrame:
    """Map one index worksheet to a canonical benchmark time series."""
    missing = [column for column in (date_column, value_column) if column not in frame.columns]
    if missing:
        raise ValueError(f"Missing expected benchmark columns: {', '.join(missing)}")

    data = pd.DataFrame(index=frame.index)
    data["benchmark_id"] = benchmark_id
    data["series_type"] = series_type
    data["date"] = frame[date_column].map(parse_excel_date)
    data["close"] = pd.to_numeric(frame[value_column], errors="coerce")
    data["source_file"] = source_file
    data["source_sheet"] = source_sheet
    data["source_row"] = list(range(2, len(data) + 2))

    duplicate = data.duplicated(["benchmark_id", "date"], keep=False)
    rules = [
        (data["date"].isna(), "invalid_date"),
        (data["close"].isna(), "invalid_close"),
        (data["close"].notna() & data["close"].le(0), "non_positive_close"),
        (duplicate & data["date"].notna(), "duplicate_benchmark_date"),
    ]
    return _mark_issues(data, rules)


def _priority_category(value: Any, scheme_name: str) -> str:
    """Normalize labels in the combined scheme workbook to the peer master."""
    label = _identifier(value) or ""
    if not label and "money market" in scheme_name.casefold():
        label = "Money Market"
    if label.casefold() == "other_etfs fund":
        return "Other ETFs Fund"
    return PRIORITY_CATEGORY_ALIASES.get(label.casefold(), label)


def _snapshot_plan_lookup(path: Path) -> dict[str, dict[str, str]]:
    """Use the same workbook's one-day snapshot to identify plan and scheme code."""
    try:
        snapshot = pd.read_excel(path, sheet_name="One_day_NAV", engine="openpyxl")
    except (ValueError, OSError):
        return {}
    isin_column = "ISIN Div Payout/ISIN Growth"
    required = {isin_column, "Plan", "Scheme Code"}
    if not required.issubset(snapshot.columns):
        return {}
    snapshot = snapshot.loc[:, list(required)].copy()
    snapshot[isin_column] = snapshot[isin_column].map(_identifier)
    snapshot["Plan"] = snapshot["Plan"].astype("string").str.strip()
    snapshot = snapshot.dropna(subset=[isin_column, "Plan"])
    lookup: dict[str, dict[str, str]] = {}
    for isin, rows in snapshot.groupby(isin_column, sort=False):
        plans = rows["Plan"].dropna().unique()
        if len(plans) != 1:
            continue
        plan = str(plans[0]).casefold()
        if "direct" in plan:
            plan_type = "Direct"
        elif "regular" in plan:
            plan_type = "Regular"
        else:
            continue
        codes = rows["Scheme Code"].dropna().map(_identifier)
        lookup[str(isin)] = {
            "plan_type": plan_type,
            "scheme_code": codes.iloc[0] if not codes.empty else "",
        }
    return lookup


def _priority_scheme_name(label: str, plan_type: str) -> str:
    """Build stable display names consistent with the local peer master."""
    base = re.sub(r"\s*\([GD]\)\s*$", "", label, flags=re.IGNORECASE).strip()
    base = re.sub(r"\s*[-–]?\s*(?:direct|regular)(?:\s+plan)?\s*$", "", base, flags=re.IGNORECASE)
    if plan_type == "Direct":
        return f"{base}(G)-Direct Plan"
    return f"{base}-Reg(G)"


def read_nav_benchmark_workbook(
    path: Path,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.Timestamp]:
    """Read the wide priority NAV/index sheet without changing its source workbook."""
    raw = pd.read_excel(path, sheet_name="NAV", header=None, engine="openpyxl")
    if raw.shape[0] < 4 or str(raw.iat[0, 0]).strip().casefold() != "date":
        raise ValueError("NAV sheet does not have the expected three metadata rows and date column.")

    metadata_rows = {
        str(raw.iat[row, 0]).strip().casefold(): row
        for row in range(min(4, len(raw)))
        if pd.notna(raw.iat[row, 0])
        and str(raw.iat[row, 0]).strip().casefold() in {"date", "isin", "type"}
    }
    if not {"date", "isin", "type"}.issubset(metadata_rows):
        raise ValueError("NAV sheet must identify its date, ISIN, and type rows.")
    names = raw.iloc[metadata_rows["date"]].tolist()
    identifiers = raw.iloc[metadata_rows["isin"]].tolist()
    categories = raw.iloc[metadata_rows["type"]].tolist()
    data_start = max(metadata_rows.values()) + 1
    records = raw.iloc[data_start:].copy()
    dates = records.iloc[:, 0].map(parse_excel_date)
    snapshot = _snapshot_plan_lookup(path)
    nav_parts: list[pd.DataFrame] = []
    benchmark_parts: list[pd.DataFrame] = []

    for column in range(1, raw.shape[1]):
        label = _identifier(names[column])
        identifier = _identifier(identifiers[column])
        if not label or not identifier:
            continue
        values = pd.to_numeric(records.iloc[:, column], errors="coerce")
        available = dates.notna() & values.notna() & values.gt(0)
        if not available.any():
            continue

        if re.fullmatch(r"INF[A-Z0-9]+", identifier.upper()):
            metadata = snapshot.get(identifier, {})
            suffix = re.search(r"\(([GD])\)\s*$", label, flags=re.IGNORECASE)
            plan_type = metadata.get("plan_type")
            if plan_type is None and suffix:
                # This source labels its two plans with (D) for Direct and (G) for Regular.
                plan_type = "Direct" if suffix.group(1).upper() == "D" else "Regular"
            if plan_type is None:
                raise ValueError(f"Could not determine Direct/Regular plan for scheme ID {identifier}.")
            category = _priority_category(categories[column], label)
            nav_frame = pd.DataFrame(
                {
                    "Scheme Code": metadata.get("scheme_code", ""),
                    "Scheme Name": _priority_scheme_name(label, plan_type),
                    "SD_Scheme ISIN": identifier,
                    "SD_Category": category,
                    "NAV_NAV Date": dates.loc[available],
                    "NAV_Adjusted NAV": values.loc[available],
                }
            )
            canonical = canonicalize_nav_frame(
                nav_frame,
                plan_type=plan_type,
                source_file=path.name,
                source_sheet="NAV",
            )
            canonical["source_row"] = records.index[available].to_numpy() + 1
            nav_parts.append(canonical)
            continue

        label_key = label.casefold().strip()
        has_benchmark_prefix = label_key.startswith(("benchmark:", "additional benchmark:"))
        clean_label = re.sub(
            r"^(?:additional\s+)?benchmark:\s*", "", label, flags=re.IGNORECASE
        ).strip()
        benchmark_key = re.sub(r"\s+", " ", clean_label.casefold())
        spec = PRIORITY_BENCHMARKS.get(benchmark_key)
        component_id = PRIORITY_BENCHMARK_COMPONENTS.get(benchmark_key)
        if spec is None and not (clean_label.casefold() == "nifty 50 tri" and not has_benchmark_prefix):
            if component_id is None:
                continue
        benchmark_id, series_type = (
            spec
            or ((component_id, "COMPONENT") if component_id else ("NIFTY 50 TRI", "TRI"))
        )
        benchmark_frame = pd.DataFrame(
            {
                "date": dates.loc[available],
                "close": values.loc[available],
            }
        )
        canonical_benchmark = canonicalize_index_frame(
            benchmark_frame,
            benchmark_id=benchmark_id,
            date_column="date",
            value_column="close",
            series_type=series_type,
            source_file=path.name,
            source_sheet="NAV",
        )
        canonical_benchmark["source_row"] = records.index[available].to_numpy() + 1
        benchmark_parts.append(canonical_benchmark)

    if not nav_parts:
        raise ValueError("NAV sheet contains no identified scheme NAV series.")
    if not benchmark_parts:
        raise ValueError("NAV sheet contains no supported benchmark series.")
    nav = pd.concat(nav_parts, ignore_index=True)
    benchmarks = pd.concat(benchmark_parts, ignore_index=True)
    as_of = pd.Timestamp(nav["nav_date"].max())
    return nav, benchmarks, as_of


def _without_preferred_keys(
    existing: pd.DataFrame, preferred: pd.DataFrame, keys: list[str]
) -> pd.DataFrame:
    """Drop older-source rows where a preferred source has the same business key."""
    if existing.empty or preferred.empty:
        return existing
    preferred_keys = preferred[keys].drop_duplicates().assign(__preferred=True)
    merged = existing.merge(preferred_keys, on=keys, how="left")
    return merged.loc[merged["__preferred"].isna()].drop(columns="__preferred")


def _date_span(frame: pd.DataFrame, column: str) -> str:
    values = frame[column].dropna()
    if values.empty:
        return "unavailable"
    return f"{values.min():%Y-%m-%d} to {values.max():%Y-%m-%d}"


def _profile_line(label: str, frame: pd.DataFrame, date_column: str) -> str:
    valid_count = int(frame["is_valid"].sum())
    invalid_count = len(frame) - valid_count
    return (
        f"| {label} | {len(frame):,} | {valid_count:,} | {invalid_count:,} | "
        f"{_date_span(frame, date_column)} |"
    )


def build_local_outputs(input_dir: Path, output_dir: Path) -> dict[str, Path]:
    """Read supported NAV/index workbooks and write local CSV and Markdown outputs."""
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    nav_tables: list[pd.DataFrame] = []
    benchmark_tables: list[pd.DataFrame] = []
    priority_nav_tables: list[pd.DataFrame] = []
    priority_benchmark_tables: list[pd.DataFrame] = []
    source_notes: list[str] = []
    nav_dirs = [
        input_dir / "FUNDS",
        input_dir / "FINAL DATA",
        input_dir / "CONSERVATIVE & ALL DEBT FUNDS NAV",
    ]
    priority_folder = input_dir / "FUNDS" / "NAV & BENCHMARK"
    nav_files = sorted(
        {
            path
            for folder in nav_dirs
            if folder.exists()
            for path in folder.rglob("*.xlsx")
            if priority_folder not in path.parents
        }
    )
    for path in nav_files:
        logger.info("Reading NAV workbook: %s", path)
        try:
            workbook = pd.ExcelFile(path, engine="openpyxl")
        except Exception as exc:
            logger.exception("Could not open NAV workbook %s", path)
            source_notes.append(f"- Skipped {path.name}: could not open workbook ({exc}).")
            continue

        for sheet_name in workbook.sheet_names:
            filename = path.stem.upper()
            sheet_label = sheet_name.strip().upper()
            if "DIRECT" in filename:
                plan_type = "Direct"
            elif "REGULAR" in filename:
                plan_type = "Regular"
            elif sheet_label == "DIRECT":
                plan_type = "Direct"
            elif sheet_label == "REGULAR":
                plan_type = "Regular"
            else:
                logger.warning(
                    "Skipping sheet without a plan label: %s / %s", path.name, sheet_name
                )
                source_notes.append(
                    f"- Skipped {path.name} / {sheet_name}: plan type not identified."
                )
                continue

            try:
                raw = pd.read_excel(workbook, sheet_name=sheet_name)
                if "PEERS_DIRECT_NAV_MERGED" in filename:
                    canonical = canonicalize_wide_nav_matrix(
                        raw, source_file=path.name, source_sheet=sheet_name
                    )
                else:
                    canonical = canonicalize_nav_frame(
                        raw,
                        plan_type=plan_type,
                        source_file=path.name,
                        source_sheet=sheet_name,
                    )
                nav_tables.append(canonical)
                logger.info("Read %s / %s: %s rows", path.name, sheet_name, len(canonical))
                source_notes.append(
                    f"- Read {path.name} / {sheet_name}: {len(canonical):,} source rows."
                )
            except Exception as exc:
                logger.exception("Could not read NAV sheet %s / %s", path.name, sheet_name)
                source_notes.append(
                    f"- Skipped {path.name} / {sheet_name}: {type(exc).__name__}: {exc}."
                )
        workbook.close()

    if priority_folder.exists():
        candidates: list[tuple[pd.Timestamp, int, pd.DataFrame, pd.DataFrame, Path]] = []
        for path in sorted(priority_folder.glob("*.xlsx")):
            try:
                priority_nav, priority_benchmarks, as_of = read_nav_benchmark_workbook(path)
                candidates.append(
                    (as_of, path.stat().st_mtime_ns, priority_nav, priority_benchmarks, path)
                )
            except Exception as exc:
                logger.exception("Could not read priority NAV/benchmark workbook %s", path)
                source_notes.append(
                    f"- Skipped a NAV & benchmark workbook: {type(exc).__name__}: {exc}."
                )
        if candidates:
            as_of, _, priority_nav, priority_benchmarks, path = max(
                candidates, key=lambda item: (item[0], item[1])
            )
            priority_nav_tables.append(priority_nav)
            priority_benchmark_tables.append(priority_benchmarks)
            logger.info(
                "Selected latest NAV/benchmark source as of %s: %s",
                as_of.date(),
                path.name,
            )
            source_notes.append(
                "- Selected the NAV & benchmark workbook with the latest valid NAV date "
                f"({as_of:%Y-%m-%d}); its Shriram NAV and supported benchmark rows take "
                "precedence for matching schemes and dates."
            )

    index_path = next(
        (
            path
            for path in (input_dir / "INDEXES" / "INDEX DATA.xlsx", input_dir / "INDEX DATA.xlsx")
            if path.exists()
        ),
        input_dir / "INDEXES" / "INDEX DATA.xlsx",
    )
    if index_path.exists():
        try:
            workbook = pd.ExcelFile(index_path, engine="openpyxl")
            for sheet_name in workbook.sheet_names:
                raw = pd.read_excel(workbook, sheet_name=sheet_name)
                benchmark_tables.append(
                    canonicalize_index_frame(
                        raw,
                        benchmark_id=INDEX_BENCHMARK_IDS.get(
                            sheet_name.strip().upper(), sheet_name
                        ),
                        date_column="time",
                        value_column="close",
                        series_type="PRI",
                        source_file=index_path.name,
                        source_sheet=sheet_name,
                    )
                )
            workbook.close()
            logger.info("Read %s: %s index sheets", index_path.name, len(workbook.sheet_names))
            source_notes.append(
                f"- Read {index_path.name}: {len(workbook.sheet_names)} index sheets."
            )
        except Exception as exc:
            logger.exception("Could not read index workbook %s", index_path)
            source_notes.append(
                f"- Index workbook could not be fully read: {type(exc).__name__}: {exc}."
            )

    tri_paths = sorted(
        {
            path
            for folder in (input_dir / "INDEXES", input_dir)
            if folder.exists()
            for path in folder.glob("*.xlsx")
            if "TRI" in path.stem.upper()
        }
    )
    for tri_path in tri_paths:
        try:
            workbook = pd.ExcelFile(tri_path, engine="openpyxl")
            for sheet_name in workbook.sheet_names:
                raw = pd.read_excel(workbook, sheet_name=sheet_name)
                name_column = next(
                    (column for column in ("IndexName", "Index Name") if column in raw.columns),
                    None,
                )
                value_column = next(
                    (
                        column
                        for column in ("Total Returns Index", "Close Price")
                        if column in raw.columns
                    ),
                    None,
                )
                if "Date" not in raw.columns or value_column is None:
                    raise ValueError(
                        "TRI sheet must contain Date and either Total Returns Index or Close Price."
                    )
                source_name = (
                    str(raw[name_column].dropna().iloc[0]).strip()
                    if name_column and raw[name_column].notna().any()
                    else tri_path.stem
                )
                benchmark_id = (
                    source_name if source_name.upper().endswith("TRI") else f"{source_name} TRI"
                )
                benchmark_tables.append(
                    canonicalize_index_frame(
                        raw,
                        benchmark_id=benchmark_id,
                        date_column="Date",
                        value_column=value_column,
                        series_type="TRI",
                        source_file=tri_path.name,
                        source_sheet=sheet_name,
                    )
                )
            workbook.close()
            source_notes.append(
                f"- Read {tri_path.name}: {len(workbook.sheet_names)} TRI benchmark sheet(s)."
            )
        except Exception as exc:
            logger.exception("Could not read TRI workbook %s", tri_path)
            source_notes.append(
                f"- TRI workbook could not be fully read: {type(exc).__name__}: {exc}."
            )

    if not nav_tables:
        nav_sources = ", ".join(str(folder) for folder in nav_dirs)
        raise RuntimeError(f"No supported NAV worksheets were found under {nav_sources}.")
    if not benchmark_tables:
        raise RuntimeError("No supported benchmark worksheets were found in INPUT.")

    nav = pd.concat(nav_tables, ignore_index=True)
    benchmark = pd.concat(benchmark_tables, ignore_index=True)
    if priority_nav_tables:
        priority_nav = pd.concat(priority_nav_tables, ignore_index=True)
        preferred_scheme_keys = ["scheme_id", "plan_type"]
        scheme_keys = priority_nav[preferred_scheme_keys].drop_duplicates()
        nav = nav.merge(scheme_keys.assign(__priority_scheme=True), on=preferred_scheme_keys, how="left")
        nav = nav.loc[nav["__priority_scheme"].isna()].drop(columns="__priority_scheme")
        nav = pd.concat([nav, priority_nav], ignore_index=True)
    if priority_benchmark_tables:
        priority_benchmarks = pd.concat(priority_benchmark_tables, ignore_index=True)
        benchmark_keys = ["benchmark_id", "date"]
        benchmark = _without_preferred_keys(benchmark, priority_benchmarks, benchmark_keys)
        benchmark = pd.concat([benchmark, priority_benchmarks], ignore_index=True)
    # Prefer daily Direct matrix rows where they overlap monthly workbook observations.
    keys = ["scheme_id", "plan_type", "nav_date"]
    nav["__daily_matrix"] = nav["source_file"].astype(str).str.contains(
        "PEERS_DIRECT_NAV_MERGED", case=False, regex=False
    )
    nav["__has_daily_matrix"] = nav.groupby(keys)["__daily_matrix"].transform("any")
    nav = nav.loc[~nav["__has_daily_matrix"] | nav["__daily_matrix"]].copy()
    nav = nav.drop(columns=["__daily_matrix", "__has_daily_matrix"])
    duplicate_keys = nav.duplicated(keys, keep=False) & nav["scheme_id"].notna() & nav["nav_date"].notna()
    for index in nav.index[duplicate_keys]:
        current = nav.at[index, "quality_issue_codes"]
        codes = current.split(";") if current else []
        if "duplicate_scheme_date" not in codes:
            codes.append("duplicate_scheme_date")
        nav.at[index, "quality_issue_codes"] = ";".join(codes)
        nav.at[index, "is_valid"] = False
    nav["nav_date"] = pd.to_datetime(nav["nav_date"])
    benchmark["date"] = pd.to_datetime(benchmark["date"])

    nav_output = output_dir / "fund_nav_history.csv"
    benchmark_output = output_dir / "benchmark_history.csv"
    report_output = output_dir / "data_quality_report.md"
    nav.to_csv(nav_output, index=False, date_format="%Y-%m-%d", encoding="utf-8")
    benchmark.to_csv(benchmark_output, index=False, date_format="%Y-%m-%d", encoding="utf-8")

    nav_valid = int(nav["is_valid"].sum())
    benchmark_valid = int(benchmark["is_valid"].sum())
    report = [
        "# Local input preparation report",
        "",
        "Generated from local INPUT workbooks. Original source files were read only.",
        "Only supported long NAV sheets and index-close sheets were standardized in this pass.",
        "",
        "## Summary",
        "",
        f"- NAV rows: {len(nav):,}; valid: {nav_valid:,}; flagged: {len(nav) - nav_valid:,}.",
        f"- Fund schemes: {nav['scheme_id'].nunique(dropna=True):,}.",
        f"- NAV date coverage: {_date_span(nav, 'nav_date')}.",
        f"- Benchmark rows: {len(benchmark):,}; valid: {benchmark_valid:,}; "
        f"flagged: {len(benchmark) - benchmark_valid:,}.",
        f"- Benchmark series: {benchmark['benchmark_id'].nunique(dropna=True):,}.",
        f"- Benchmark date coverage: {_date_span(benchmark, 'date')}.",
        "",
        "## Source profiles",
        "",
        "| Dataset/source | Rows | Valid | Flagged | Date range |",
        "|---|---:|---:|---:|---|",
    ]
    for name, group in nav.groupby("source_file", dropna=False):
        report.append(_profile_line(f"NAV: {name}", group, "nav_date"))
    for name, group in benchmark.groupby("benchmark_id", dropna=False):
        label = f"Benchmark: {name} ({group['series_type'].iloc[0]})"
        report.append(_profile_line(label, group, "date"))
    report.extend(["", "## Input handling notes", ""])
    report.extend(source_notes)
    report.extend(
        [
            "",
            "## Deferred sources",
            "",
            "- Stock prices are prepared separately by stock_price_pipeline.py as compressed "
            "Parquet with per-symbol coverage; #N/A cells remain missing.",
            "- The two monthly portfolio-holdings workbooks need a separate holdings key "
            "and unit review.",
            "- The newest valid NAV & benchmark workbook takes precedence for its "
            "Shriram scheme series and supported benchmark series; existing peer NAV "
            "history and earlier non-overlapping benchmark observations remain available.",
            "- The four INDEX DATA series are Price Return Indices (PRIs). MIDCAP 150 is "
            "the Nifty Midcap 150 benchmark (150 constituents). The separate Nifty "
            "LargeMidcap 250 TRI series combines Nifty 100 and Nifty Midcap 150 "
            "constituents (250 total, weighted 50% each); it remains a TRI series.",
            "- Daily TRI workbooks in INPUT/INDEXES are standardized separately from the "
            "PRI series. Keep each benchmark ID and return-series type distinct.",
            "",
            "Flagged rows remain in the CSV with quality_issue_codes and is_valid columns. "
            "Do not use flagged rows in model calculations until reviewed.",
        ]
    )
    report_output.write_text("\n".join(report) + "\n", encoding="utf-8")
    return {
        "fund_nav_history": nav_output,
        "benchmark_history": benchmark_output,
        "data_quality_report": report_output,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("INPUT"))
    parser.add_argument("--output-dir", type=Path, default=Path("OUTPUT/prepared"))
    parser.add_argument("--log-dir", type=Path, default=Path("logs"))
    args = parser.parse_args()
    args.log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(
                args.log_dir / "financial_analytics.log",
                maxBytes=5_000_000,
                backupCount=3,
                encoding="utf-8",
            ),
        ],
        force=True,
    )
    logger.info("Starting local input preparation")
    try:
        outputs = build_local_outputs(args.input_dir, args.output_dir)
        for label, path in outputs.items():
            logger.info("Created %s at %s", label, path)
            print(f"{label}: {path}")
    except Exception:
        logger.exception("Input preparation failed")
        raise


if __name__ == "__main__":
    main()

