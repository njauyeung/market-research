"""
demographics_data.py — shared data layer for the US Demographics section
(age distribution + education attainment), sourced from BLS CPS Population
Level series onboarded into the ETL pipeline by bootstrap_bls_demographics.py.

Single source of truth for the age/education share math (raw population
levels -> % shares) so the standalone build_demographics_dashboard.py report
and a0_dashboard.py's Labor section never drift from each other. Both read
the same CSVs under 02. Inputs/B. Economic Data/ via a DataStorage instance
passed in by the caller — this module has no I/O of its own beyond that.

Race & ethnicity (Census ACS, annual) was dropped 2026-07-20 at the user's
request — BLS has no general-population race series, so it never fit this
pipeline's "extend the API classes, never scrape" rule the way age/education
do; it now lives only in the prior report snapshot if still needed.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

AGE_SERIES = [
    ("LNU00000000", "16+ Total"),
    ("LNU00000012", "16-19"),
    ("LNU00000036", "20-24"),
    ("LNU00000089", "25-34"),
    ("LNU00000091", "35-44"),
    ("LNU00000093", "45-54"),
    ("LNU00000095", "55-64"),
    ("LNU00000097", "65+"),
]
EDU_SERIES = [
    ("LNU00027659", "< High School"),
    ("LNU00027660", "HS Diploma"),
    ("LNU00027662", "Some College / Assoc."),
    ("LNU00027689", "Bachelor's Degree and Higher"),
]

# BLS collapses bachelor's + graduate/professional into one bucket — there is
# no published BLS series that isolates graduate/professional the way Census
# ACS S1501 does. Kept as a citation note for callers building a sources list.
EDU_NOTE = ("BLS publishes 4 attainment buckets; unlike Census ACS S1501, "
            "\"Bachelor's Degree and Higher\" combines bachelor's + graduate/professional.")
AGE_NOTE = ("Denominator is the civilian noninstitutional population 16+ (excludes "
            "active-duty military, institutionalized population, and under-16) — not "
            "directly comparable to an all-ages Census total.")


def _load_series(storage, series_id: str) -> Optional[pd.Series]:
    try:
        if storage.exists(series_id):
            df = storage.load_df(series_id)
            if df is not None and not df.empty and series_id in df.columns:
                return df[series_id].dropna()
    except Exception:
        pass
    return None


def load_age_shares(storage) -> Optional[dict]:
    """Returns {"cohorts": [...], "shares": DataFrame (date index, cohort
    columns, % of pop 16+), "pop_total_millions": Series} or None if the
    total series or any cohort series isn't on disk yet."""
    total = _load_series(storage, AGE_SERIES[0][0])
    if total is None:
        return None
    cohorts = {}
    for sid, label in AGE_SERIES[1:]:
        s = _load_series(storage, sid)
        if s is not None:
            cohorts[label] = s
    if len(cohorts) < len(AGE_SERIES) - 1:
        return None
    combined = pd.concat(cohorts, axis=1).sort_index()
    combined = combined.join(total.rename("__TOTAL__"), how="inner").dropna()
    if combined.empty:
        return None
    labels = [l for _, l in AGE_SERIES[1:]]
    shares = combined[labels].div(combined["__TOTAL__"], axis=0) * 100
    return {
        "cohorts": labels,
        "shares": shares,
        "pop_total_millions": combined["__TOTAL__"] / 1000,
    }


def load_edu_shares(storage) -> Optional[dict]:
    """Returns {"levels": [...], "shares": DataFrame (date index, level
    columns, % of pop 25+), "pop_total_millions": Series} or None if any
    bucket series isn't on disk yet."""
    levels = {}
    for sid, label in EDU_SERIES:
        s = _load_series(storage, sid)
        if s is not None:
            levels[label] = s
    if len(levels) < len(EDU_SERIES):
        return None
    combined = pd.concat(levels, axis=1).sort_index().dropna()
    if combined.empty:
        return None
    labels = [l for _, l in EDU_SERIES]
    total = combined[labels].sum(axis=1)
    shares = combined[labels].div(total, axis=0) * 100
    return {
        "levels": labels,
        "shares": shares,
        "pop_total_millions": total / 1000,
    }


def monthly_snapshots(shares_df: pd.DataFrame, months_back: int = 36) -> pd.DataFrame:
    """Monthly snapshots over the trailing `months_back` months, plus the
    exact latest date force-included (so "today" is always the slider's
    default/last position, not a month-end approximation) — same pattern
    a0_dashboard.py uses for the Treasury yield curve / commodity forward
    curve sliders."""
    monthly = shares_df.resample("MS").last().dropna(how="all").tail(months_back)
    monthly = pd.concat([monthly, shares_df.iloc[[-1]]]).sort_index()
    return monthly[~monthly.index.duplicated(keep="last")]
