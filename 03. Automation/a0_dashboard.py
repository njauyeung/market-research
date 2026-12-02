"""
a101_daily_dashboard.py

Produces a single-file, dark-themed, INTERACTIVE HTML snapshot of the same
metrics a100_streamlit.py's monitoring tabs show (Equities, GDP, Labor,
Housing, Liquidity, Interest Rates, Consumer) plus a same-day screener
highlights section — but as a static-file dashboard instead of a running app,
so it can be produced unattended on a schedule. Equities is rendered first
(2026-08-18) so it's the first thing seen on open.

Charts are Plotly (zoom/pan/hover, matching the old Streamlit app's chart
library) rendered dark via .claude/tools/chart_viz_plotly.py — see
viz_orchestrator.md's "Interactive HTML / Dashboard Output" section for why
this uses Plotly instead of the matplotlib-based chart_viz_utils.py used for
PDF/PPTX deliverables.

Reads whatever is already on disk (economic/price/alternative CSVs under
02. Inputs/, screener CSVs under 02. Outputs/A. Screeners/) — never fetches
new data itself. Run a0_data_update.py / a0_screener.py first if today's
data isn't there yet.

Each run writes a NEW dated file (never overwrites) — the dated filenames
ARE the version history:
    02. Outputs/D. Dashboard/{date}_daily_dashboard.html

(2026-08-02: dropped the second copy that used to mirror into
00. Market Context/00. Claude Research/0. Reports/ — that flat-index folder
was retired and its contents relocated to 02. Outputs/F. AI/. Dashboard
Reports are one of the exempted categories that keep living solely under
02. Outputs/, so there is no longer a Claude Research copy at all.)

Metrics are declared as explicit section-builder calls below (build_gdp_section,
build_labor_section, ...) — extend the dashboard by adding one kpi_tile(...)
call per new metric, not by restructuring the pipeline.

Usage:
    python a101_daily_dashboard.py [--date YYYY-MM-DD]

--date controls only the screener-highlights section and the output filename
(each series' KPI tile always uses its own latest available row, so daily,
weekly, monthly and quarterly series each show their true latest print
regardless of what --date is passed).
"""

import sys
import os
import json
import argparse
import logging
from pathlib import Path
from datetime import datetime

import pandas as pd
import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))        # a1_backtest_data.py lives here
sys.path.insert(0, str(BASE_DIR / ".claude" / "tools"))          # brand chart libs + screener processors

from a1_backtest_data import get_backtest_config, DataStorage    # noqa: E402
import chart_viz_plotly as cvp                                   # noqa: E402
import run_screener as rs                                        # noqa: E402  (reuses _SECTION_SPECS / _source_path)
import demographics_data as ddg                                  # noqa: E402  (age/education composition shares)

OUTPUT_DIR = BASE_DIR / "02. Outputs" / "D. Dashboard"
SCREENER_REPORTS_DIR = BASE_DIR / "02. Outputs" / "A. Screeners" / "00. Reports"
REGISTRY_PATH = BASE_DIR / "02. Inputs" / "0. Metadata" / "series_registry.json"

LOG_PATH = BASE_DIR / "02. Outputs" / "00. Logs" / "_task_dashboard.txt"
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
_MONTH_NAMES = {"F": "Jan", "G": "Feb", "H": "Mar", "J": "Apr", "K": "May", "M": "Jun",
                "N": "Jul", "Q": "Aug", "U": "Sep", "V": "Oct", "X": "Nov", "Z": "Dec"}

SECTION_ORDER = ["equities", "gdp", "labor", "housing", "liquidity", "interest-rates",
                 "consumer", "commodities", "screener-highlights"]
SECTION_TITLES = {
    # Kept short deliberately (2026-07-15) so the nav bar fits a phone-width
    # viewport without wrapping/scrolling — "Interest Rates" -> "IR" and
    # "Screener Highlights" -> "Screener" are the only two that needed
    # shortening; the rest were already compact.
    "gdp": "GDP", "labor": "Labor", "housing": "Housing", "liquidity": "Liquidity",
    "interest-rates": "IR", "consumer": "Consumer", "equities": "Equities",
    "commodities": "Commodities", "screener-highlights": "Screener",
}
SECTION_DESCRIPTIONS = {
    "gdp": "Growth composition, federal debt burden, and manufacturing activity.",
    "labor": "Employment levels, jobless claims, labor force participation, and job openings.",
    "housing": "Mortgage rates, construction activity, and commercial real estate credit quality.",
    "liquidity": "System-wide cash levels — reverse repo usage, money supply, and money-market fund assets.",
    "interest-rates": "Policy rate, credit spreads, and today's Treasury yield curve.",
    "consumer": "Sentiment, inflation trends, discretionary-vs-staples spending, and risk appetite.",
    "equities": "Benchmark index, volatility regime, and how sectors are moving together.",
    "commodities": "Precious/industrial metals, energy, and agriculture front-month futures, plus a dedicated Spreads category (WTI crack spread, Live Cattle–Lean Hogs) across front month and 5 months out.",
    "screener-highlights": "Full ranked table for each key screener — 52-week breakouts, ATR, and high IV range-bound.",
}

# Nav hover-dropdown contents — (label, anchor_id) per section. Sections with
# real sub-anchors (Commodities, Screener Highlights) deep-link to them;
# sections that are just a flat tile row list their series as a preview that
# links back to the section's own anchor. Keep in sync with the tiles/charts
# each build_*_section() function actually renders — no auto-derivation, this
# is intentionally a hand-maintained preview list (MVP now, revisit if it drifts).
SECTION_SUBSECTIONS = {
    "gdp": [("Manufacturing Orders", "gdp"), ("Debt-to-GDP Ratio", "gdp"),
            ("GDP Composition by Component (% of GDP)", "gdp")],
    "labor": [("Nonfarm Payrolls", "labor"), ("Initial Jobless Claims", "labor"),
              ("Continued Claims", "labor"), ("Labor Participation Rate", "labor"),
              ("Job Openings (JOLTS)", "labor"),
              ("Age Distribution (slider)", "labor"), ("Education Attainment (slider)", "labor")],
    "housing": [("30Y Fixed Mortgage Rate", "housing"), ("Housing Starts", "housing"),
                ("Building Permits", "housing"), ("CRE Delinquency Rate", "housing")],
    "liquidity": [("Reverse Repo (O/N)", "liquidity"), ("M2 Money Supply", "liquidity"),
                  ("Money Market Fund Assets", "liquidity")],
    "interest-rates": [("Fed Funds Rate", "interest-rates"), ("2s10s Spread", "interest-rates"),
                       ("3M10Y Spread", "interest-rates"), ("High-Yield OAS", "interest-rates"),
                       ("Investment-Grade OAS", "interest-rates"),
                       ("Treasury Yield Curve (slider)", "interest-rates")],
    "consumer": [("Consumer Sentiment (UMich)", "consumer"), ("CPI YoY", "consumer"),
                 ("PPI YoY", "consumer"), ("Fear & Greed Index", "consumer"),
                 ("Retail Sales YoY", "consumer"), ("Retail Sales ex Auto YoY", "consumer"),
                 ("Retail Credit YoY", "consumer"), ("Retail Credit Delinquency Rate", "consumer"),
                 ("XLY/XLP Ratio vs. SPY", "consumer"),
                 ("Retail Credit vs. Delinquency Rate", "consumer")],
    "equities": [("SPY / RSP / VIX / VVIX", "equities"), ("RSP/SPY Ratio (Equal vs. Cap Weight)", "equities"),
                 ("VIX vs. VVIX", "equities"),
                 ("SPY vs. VIX", "equities"), ("Sector Return Correlation", "equities")],
    "commodities": [
        ("Precious Metals", "commodities-precious-metals"),
        ("Industrial Metals", "commodities-industrial-metals"),
        ("Energy", "commodities-energy"),
        ("Agriculture", "commodities-agriculture"),
        ("Spreads", "commodities-spreads"),
    ],
    "screener-highlights": [
        ("52-Week High Breakouts", "screener-highlights-high-breakouts"),
        ("52-Week Low Breakouts", "screener-highlights-low-breakouts"),
        ("ATR Screener", "screener-highlights-atr"),
        ("High IV Range Bound", "screener-highlights-iv-atr"),
    ],
}


# ── Data access ───────────────────────────────────────────────────────────────

def load_series(storage: DataStorage, series_id: str):
    """Safe CSV load — returns None on missing/empty file instead of raising
    (not every series is guaranteed to be pulled yet)."""
    try:
        if storage.exists(series_id):
            df = storage.load_df(series_id)
            return df if df is not None and not df.empty else None
    except Exception:
        pass
    return None


def series_meta(mapping_df: pd.DataFrame, series_id: str, field: str, default=None):
    match = mapping_df.loc[mapping_df["series_id"] == series_id, field]
    return match.values[0] if len(match) else (default if default is not None else series_id)


# ── Formatting helpers ────────────────────────────────────────────────────────

def fmt_num(v, decimals=2, suffix=""):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return f"{v:,.{decimals}f}{suffix}"


# ── KPI tile builder ──────────────────────────────────────────────────────────

def kpi_tile(label, series_id, df, col, *, decimals=1, suffix="", periods_back=1,
             favorable="up", chart_points=24, units_label=""):
    """
    One metric tile: latest value, change vs `periods_back` observations back
    (colored green/red per favorable direction; favorable=None stays neutral),
    an interactive Plotly sparkline colored by that same direction, and a
    series-id/units/as-of footer.
    """
    if df is None or col not in getattr(df, "columns", []):
        return f'''<div class="tile"><div class="tile-label">{label}</div>
                   <div class="tile-missing">No data on disk</div></div>'''

    s = df[col].dropna()
    if len(s) == 0:
        return f'''<div class="tile"><div class="tile-label">{label}</div>
                   <div class="tile-missing">No data on disk</div></div>'''

    latest = float(s.iloc[-1])
    prior = float(s.iloc[-1 - periods_back]) if len(s) > periods_back else None
    delta = (latest - prior) if prior is not None else None
    as_of = pd.Timestamp(s.index[-1]).strftime("%Y-%m-%d")

    cls = "neutral"
    if delta is not None:
        if favorable == "up":
            cls = "bullish" if delta > 0 else ("bearish" if delta < 0 else "neutral")
        elif favorable == "down":
            cls = "bullish" if delta < 0 else ("bearish" if delta > 0 else "neutral")
    trend_color = {"bullish": cvp.BULLISH, "bearish": cvp.BEARISH, "neutral": cvp.NEUTRAL}[cls]

    delta_html = ""
    if delta is not None:
        arrow = "▲" if delta > 0 else ("▼" if delta < 0 else "▬")
        delta_html = f'<span class="tile-delta {cls}">{arrow} {fmt_num(abs(delta), decimals, suffix)}</span>'

    chart_html = ""
    tail = s.tail(chart_points)
    if len(tail) >= 2:
        fig = cvp.sparkline(list(tail.index), tail.values.tolist(), label, color=trend_color, height=210)
        chart_html = f'<div class="tile-chart">{cvp.to_html_div(fig)}</div>'

    meta_bits = [series_id]
    if units_label:
        meta_bits.append(str(units_label))
    meta_bits.append(f"as of {as_of}")

    return f'''
    <div class="tile">
      <div class="tile-label">{label}</div>
      <div class="tile-value">{fmt_num(latest, decimals, suffix)}{delta_html}</div>
      {chart_html}
      <div class="tile-meta">{" · ".join(meta_bits)}</div>
    </div>'''


def subsection_html(title, tiles_html="", charts_html="", *, anchor_id=None):
    """A titled sub-block inside a section — used by Commodities to group
    tiles/charts by asset class (Precious Metals, Energy, Agriculture, ...)
    and by Screener Highlights to group each screener's full table, without
    splitting into separate top-level nav sections. Omits the tile-grid div
    entirely when there are no tiles (e.g. a table-only subsection). Pass
    anchor_id to make it a real jump target for the nav hover-dropdown."""
    tile_block = f'<div class="tile-grid">{tiles_html}</div>' if tiles_html else ""
    id_attr = f' id="{anchor_id}"' if anchor_id else ""
    return f'''
    <div class="subsection"{id_attr}>
      <h3>{title}</h3>
      {tile_block}
      {charts_html}
    </div>'''


def section_html(section_id, tiles_html="", charts_html=""):
    title = SECTION_TITLES[section_id]
    desc = SECTION_DESCRIPTIONS[section_id]
    tile_block = f'<div class="tile-grid">{tiles_html}</div>' if tiles_html else ""
    return f'''
    <section class="section" id="{section_id}">
      <h2>{title}</h2>
      <div class="section-desc">{desc}</div>
      {tile_block}
      {charts_html}
    </section>'''


def featured_chart_html(fig, note=""):
    return f'''
    <div class="featured-chart">
      {cvp.to_html_div(fig)}
      {f'<div class="chart-note">{note}</div>' if note else ""}
    </div>'''


def expander_html(summary, inner_html, *, open_default=False):
    """Native <details>/<summary> collapsible — the HTML equivalent of a
    Streamlit st.expander, no JS needed for expand/collapse."""
    open_attr = " open" if open_default else ""
    return f'''
    <details class="expander"{open_attr}>
      <summary>{summary}</summary>
      <div class="expander-body">{inner_html}</div>
    </details>'''


def data_table_html(columns, rows, *, max_rows=None):
    """rows: list of lists of already-formatted display strings, same order
    as columns. max_rows caps very long uncapped screener outputs (near-high/
    near-low breakouts have run 1,000+ rows) while keeping the sort intact."""
    shown = rows[:max_rows] if max_rows else rows
    note = (f'<div class="table-note">Showing top {max_rows:,} of {len(rows):,} qualifying rows.</div>'
            if max_rows and len(rows) > max_rows else "")
    thead = "".join(f"<th>{c}</th>" for c in columns)
    tbody = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in r) + "</tr>" for r in shown)
    return f'''
    <div class="table-wrap"><table class="data-table">
      <thead><tr>{thead}</tr></thead>
      <tbody>{tbody}</tbody>
    </table></div>
    {note}'''


def series_table_expander(summary_label, dates, columns: dict, *, decimals=2):
    """Collapsible full time-series table (most-recent-first) backing a chart
    — columns: {header_label: values_aligned_to_dates}."""
    headers = ["Date"] + list(columns.keys())
    n = len(dates)
    value_lists = list(columns.values())
    rows = [
        [pd.Timestamp(dates[i]).strftime("%Y-%m-%d")]
        + [fmt_num(vals[i], decimals) for vals in value_lists]
        for i in range(n - 1, -1, -1)
    ]
    table = data_table_html(headers, rows)
    return expander_html(f"{summary_label} — full time series ({n:,} rows)", table)


# ── Section builders ──────────────────────────────────────────────────────────

def build_gdp_section(economic_storage, mapping):
    amtmno = load_series(economic_storage, "AMTMNO")
    tile1 = kpi_tile(
        "Manufacturing Orders", "AMTMNO", amtmno, "AMTMNO",
        decimals=0, favorable="up", chart_points=24,
        units_label=series_meta(mapping, "AMTMNO", "units", ""),
    )

    debt = load_series(economic_storage, "GFDEBTN")
    gdp = load_series(economic_storage, "GDPC1")
    debt_df = None
    if debt is not None and gdp is not None:
        common = debt.index.intersection(gdp.index)
        if len(common):
            debt_df = pd.DataFrame(index=common)
            debt_df["Debt_to_GDP"] = debt.loc[common, "GFDEBTN"] / gdp.loc[common, "GDPC1"]
    tile2 = kpi_tile(
        "Debt-to-GDP Ratio", "GFDEBTN / GDPC1", debt_df, "Debt_to_GDP",
        decimals=3, favorable="down", chart_points=20,
    )

    # Featured chart — GDP composition by component over time, stacked area
    # (was a latest-quarter-only bar chart; user wants the full progression).
    # NOTE 2026-07-14: these 4 FRED series (BEA Table 1.1.10, "...RE1Q156NBEA")
    # are each component's SHARE OF GDP (%) — they sum to ~100 and stay
    # historically stable (Consumption ~68%, Investment ~18%, Government ~17%,
    # Net Exports ~-3%). The bar chart this replaced was mislabeled "GDP Growth
    # CONTRIBUTIONS" (pp) — that would be BEA Table 1.1.2 (a different, smaller,
    # signed, volatile series not currently pulled). Fixed the label to match
    # what this data actually is rather than carrying the mislabel forward;
    # true growth-contribution series would need separate onboarding.
    gdp_components = {
        "DPCERE1Q156NBEA": "Consumption",
        "A006RE1Q156NBEA": "Investment",
        "A822RE1Q156NBEA": "Government",
        "A019RE1Q156NBEA": "Net Exports",
    }
    comp_series = {}
    for sid, label in gdp_components.items():
        df = load_series(economic_storage, sid)
        if df is not None and sid in df.columns:
            s = df[sid].dropna()
            if len(s):
                comp_series[label] = s
    charts_html = ""
    if len(comp_series) >= 2:
        combined = pd.concat(comp_series, axis=1).dropna(how="all").tail(40)   # trailing 10Y, quarterly
        dates = [pd.Timestamp(d).strftime("%Y-%m") for d in combined.index]
        series_dict = {label: combined[label].fillna(0).values.tolist() for label in combined.columns}
        fig = cvp.stacked_area_chart(
            dates, series_dict,
            title="GDP Composition by Component — Share of GDP, Trailing 10 Years (%)",
            ylabel="Share of GDP (%)", height=380,
        )
        charts_html = featured_chart_html(fig)

    return section_html("gdp", tile1 + tile2, charts_html)


def build_demographics_block(economic_storage):
    """Age distribution + education attainment, native Plotly frame-slider
    charts (bar_chart_slider) — mirrors the Treasury yield curve / commodity
    forward curve sliders elsewhere on this dashboard rather than a hand-
    rolled HTML <input type=range>. Data: BLS CPS Population Level series,
    onboarded via .claude/tools/bootstrap_bls_demographics.py (2026-07-20);
    share math lives in demographics_data.py, shared with the standalone
    .claude/tools/build_demographics_dashboard.py report so the two never
    drift. Returns "" (contributes nothing) if the series aren't backfilled
    yet on disk — same fail-open pattern as every other featured chart here."""
    charts_html = ""

    age = ddg.load_age_shares(economic_storage)
    if age is not None:
        monthly = ddg.monthly_snapshots(age["shares"])
        dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in monthly.index]
        matrix = [monthly.loc[d, age["cohorts"]].tolist() for d in monthly.index]
        fig = cvp.bar_chart_slider(dates, age["cohorts"], matrix, orientation="h",
                                   title="Age Distribution (Pop. 16+)", value_range=[0, 28], height=380)
        charts_html += featured_chart_html(
            fig, note=(f"Source: BLS CPS Population Level series (LNU00000012–097), NSA. {ddg.AGE_NOTE} "
                       f"Slider steps through monthly snapshots over the trailing 3 years.")
        )

    edu = ddg.load_edu_shares(economic_storage)
    if edu is not None:
        monthly = ddg.monthly_snapshots(edu["shares"])
        dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in monthly.index]
        matrix = [monthly.loc[d, edu["levels"]].tolist() for d in monthly.index]
        fig = cvp.bar_chart_slider(dates, edu["levels"], matrix, orientation="v",
                                   title="Education Attainment (Pop. 25+)", ylabel="% of Pop. 25+",
                                   value_range=[0, 44], height=380)
        charts_html += featured_chart_html(
            fig, note=(f"Source: BLS CPS Population Level series (LNU00027659/660/662/689), NSA. {ddg.EDU_NOTE} "
                       f"Slider steps through monthly snapshots over the trailing 3 years.")
        )

    return charts_html


def build_labor_section(economic_storage, mapping):
    specs = [
        ("PAYEMS", "Nonfarm Payrolls", 0, "up", 24),
        ("ICSA", "Initial Jobless Claims", 0, "down", 26),
        ("CCSA", "Continued Claims", 0, "down", 26),
        ("CIVPART", "Labor Participation Rate", 1, "up", 24),
        ("JTSJOL", "Job Openings (JOLTS)", 0, "up", 24),
    ]
    tiles = ""
    for sid, label, decimals, favorable, points in specs:
        df = load_series(economic_storage, sid)
        tiles += kpi_tile(
            label, sid, df, sid, decimals=decimals, favorable=favorable,
            chart_points=points, units_label=series_meta(mapping, sid, "units", ""),
        )
    charts_html = build_demographics_block(economic_storage)
    return section_html("labor", tiles, charts_html)


def build_housing_section(economic_storage, mapping):
    specs = [
        ("MORTGAGE30US", "30Y Fixed Mortgage Rate", 2, "down", 24, "%"),
        ("HOUST", "Housing Starts", 0, "up", 24, ""),
        ("PERMIT", "Building Permits", 0, "up", 24, ""),
        ("DRCRELEXFACBS", "CRE Delinquency Rate", 2, "down", 20, "%"),
    ]
    tiles = ""
    for sid, label, decimals, favorable, points, suffix in specs:
        df = load_series(economic_storage, sid)
        tiles += kpi_tile(
            label, sid, df, sid, decimals=decimals, favorable=favorable,
            chart_points=points, suffix=suffix,
            units_label=series_meta(mapping, sid, "units", ""),
        )
    return section_html("housing", tiles)


def build_liquidity_section(economic_storage, mapping):
    specs = [
        ("RRPONTSYD", "Reverse Repo (O/N)", 0, None, 30, ""),
        ("M2SL", "M2 Money Supply", 0, "up", 24, ""),
        ("MMMFFAQ027S", "Money Market Fund Assets", 0, None, 24, ""),
    ]
    tiles = ""
    for sid, label, decimals, favorable, points, suffix in specs:
        df = load_series(economic_storage, sid)
        tiles += kpi_tile(
            label, sid, df, sid, decimals=decimals, favorable=favorable,
            chart_points=points, suffix=suffix,
            units_label=series_meta(mapping, sid, "units", ""),
        )
    return section_html("liquidity", tiles)


def build_rates_section(economic_storage, mapping):
    specs = [
        ("DFF", "Fed Funds Rate", 2, None, 30, "%"),
        ("T10Y2Y", "2s10s Spread", 2, "up", 60, "pp"),
        ("T10Y3M", "3M10Y Spread", 2, "up", 60, "pp"),
        ("BAMLH0A0HYM2", "High-Yield OAS", 2, "down", 30, "%"),
        ("BAMLC0A0CM", "Investment-Grade OAS", 2, "down", 30, "%"),
    ]
    tiles = ""
    for sid, label, decimals, favorable, points, suffix in specs:
        df = load_series(economic_storage, sid)
        tiles += kpi_tile(
            label, sid, df, sid, decimals=decimals, favorable=favorable,
            chart_points=points, suffix=suffix,
            units_label=series_meta(mapping, sid, "units", ""),
        )

    # Featured chart — Treasury yield curve with a date slider (was a single
    # latest-only snapshot; user wants to scrub across history to see how the
    # curve's shape evolved, e.g. through a hiking/cutting cycle)
    maturities = [
        ("DGS1MO", "1M"), ("DGS3MO", "3M"), ("DGS6MO", "6M"), ("DGS1", "1Y"),
        ("DGS2", "2Y"), ("DGS3", "3Y"), ("DGS7", "7Y"), ("DGS10", "10Y"),
        ("DGS20", "20Y"), ("DGS30", "30Y"),
    ]
    mat_series = {}
    for sid, label in maturities:
        df = load_series(economic_storage, sid)
        if df is not None and sid in df.columns:
            s = df[sid].dropna()
            if len(s):
                mat_series[label] = s
    charts_html = ""
    if len(mat_series) >= 3:
        combined = pd.concat(mat_series, axis=1).sort_index()
        # Monthly snapshots over the trailing 3 years, plus force-include the
        # very latest actual date so "today" is always the default slider position
        monthly = combined.resample("MS").last().dropna(how="all").tail(36)
        monthly = pd.concat([monthly, combined.iloc[[-1]]]).sort_index()
        monthly = monthly[~monthly.index.duplicated(keep="last")]
        dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in monthly.index]
        matrix = [monthly.loc[d].tolist() for d in monthly.index]
        fig = cvp.line_chart_slider(dates, list(combined.columns), matrix,
                                    title="Treasury Yield Curve", ylabel="Yield %", height=460)
        charts_html = featured_chart_html(
            fig, note="Slider steps through monthly snapshots over the trailing 3 years (latest date is exact, not month-end)."
        )

    return section_html("interest-rates", tiles, charts_html)


def build_consumer_section(economic_storage, symbol_storage, alternative_storage, mapping):
    tiles = ""
    umcsent = load_series(economic_storage, "UMCSENT")
    tiles += kpi_tile("Consumer Sentiment (UMich)", "UMCSENT", umcsent, "UMCSENT",
                      decimals=1, favorable="up", chart_points=24)

    for sid, label in [("CPIAUCSL", "CPI YoY"), ("PPIACO", "PPI YoY")]:
        df = load_series(economic_storage, sid)
        yoy_df = None
        if df is not None and sid in df.columns:
            yoy = df[sid].dropna().pct_change(12).dropna() * 100
            if len(yoy):
                yoy_df = yoy.to_frame(name="YoY")
        tiles += kpi_tile(label, sid, yoy_df, "YoY", decimals=1, suffix="%",
                          favorable="down", chart_points=24)

    fg = load_series(alternative_storage, "fg_index")
    if fg is not None and "FG Value" in fg.columns:
        tiles += kpi_tile("Fear & Greed Index", "fg_index", fg, "FG Value",
                          decimals=0, favorable="up", chart_points=45)

    # Retail monitoring block — headline retail sales, ex-auto (strips out the
    # most volatile/big-ticket component so the underlying spending trend is
    # cleaner), revolving (credit-card) consumer credit as a "retail credit"
    # proxy, and the credit-card delinquency rate as the read on how much of
    # that credit is going bad. Sales + credit shown YoY (levels aren't
    # meaningful on their own); delinquency shown as its own reported rate.
    for sid, label in [("RSAFS", "Retail Sales YoY"), ("RSFSXMV", "Retail Sales ex Auto YoY")]:
        df = load_series(economic_storage, sid)
        yoy_df = None
        if df is not None and sid in df.columns:
            yoy = df[sid].dropna().pct_change(12).dropna() * 100
            if len(yoy):
                yoy_df = yoy.to_frame(name="YoY")
        tiles += kpi_tile(label, sid, yoy_df, "YoY", decimals=1, suffix="%",
                          favorable="up", chart_points=24)

    revolsl = load_series(economic_storage, "REVOLSL")
    revolsl_yoy_df = None
    if revolsl is not None and "REVOLSL" in revolsl.columns:
        yoy = revolsl["REVOLSL"].dropna().pct_change(12).dropna() * 100
        if len(yoy):
            revolsl_yoy_df = yoy.to_frame(name="YoY")
    tiles += kpi_tile("Retail Credit YoY", "REVOLSL", revolsl_yoy_df, "YoY", decimals=1,
                      suffix="%", favorable=None, chart_points=24)

    drcclacbs = load_series(economic_storage, "DRCCLACBS")
    tiles += kpi_tile("Retail Credit Delinquency Rate", "DRCCLACBS", drcclacbs, "DRCCLACBS",
                      decimals=2, suffix="%", favorable="down", chart_points=20,
                      units_label=series_meta(mapping, "DRCCLACBS", "units", ""))

    # Featured chart — XLY/XLP ratio vs SPY, both indexed to 100 (single axis —
    # never a dual-axis chart for two differently-scaled series)
    charts_html = ""
    xly, xlp, spy = (load_series(symbol_storage, t) for t in ("XLY", "XLP", "SPY"))
    if xly is not None and xlp is not None and spy is not None:
        common = xly.index.intersection(xlp.index).intersection(spy.index).sort_values()
        common = common[-120:]
        if len(common) >= 2:
            ratio = (xly.loc[common, "close"] / xlp.loc[common, "close"])
            ratio_idx = ratio / ratio.iloc[0] * 100
            spy_idx = spy.loc[common, "close"] / spy.loc[common, "close"].iloc[0] * 100
            fig = cvp.line_chart(
                list(common), {
                    "XLY/XLP Ratio (indexed)": ratio_idx.values.tolist(),
                    "SPY (indexed)": spy_idx.values.tolist(),
                },
                title="Consumer Discretionary vs. Staples, and SPY — Indexed to 100",
                ylabel="Index (start = 100)", height=380,
            )
            charts_html = featured_chart_html(fig) + series_table_expander(
                "XLY/XLP vs. SPY", list(common), {
                    "XLY Close": xly.loc[common, "close"].values.tolist(),
                    "XLP Close": xlp.loc[common, "close"].values.tolist(),
                    "XLY/XLP Ratio": ratio.values.tolist(),
                    "SPY Close": spy.loc[common, "close"].values.tolist(),
                }, decimals=3,
            )

    # Featured chart — retail (revolving) credit outstanding vs. its
    # delinquency rate, dual axis. Credit is monthly, delinquency is
    # quarterly — reindex delinquency forward onto the monthly index so both
    # lines plot on the same date axis without inventing new data points.
    if revolsl is not None and "REVOLSL" in revolsl.columns and drcclacbs is not None \
            and "DRCCLACBS" in drcclacbs.columns:
        credit_s = revolsl["REVOLSL"].dropna().tail(96)
        delinq_s = drcclacbs["DRCCLACBS"].dropna()
        delinq_on_credit_dates = delinq_s.reindex(credit_s.index, method="ffill").dropna()
        common = credit_s.index.intersection(delinq_on_credit_dates.index)
        if len(common) >= 8:
            fig = cvp.dual_axis_line_chart(
                list(common), "Retail Credit Outstanding", credit_s.loc[common].values.tolist(),
                "Delinquency Rate", delinq_on_credit_dates.loc[common].values.tolist(),
                title="Retail (Revolving) Credit Outstanding vs. Delinquency Rate",
                primary_ylabel="$ Millions", secondary_ylabel="Delinquency Rate (%)", height=380,
            )
            charts_html += featured_chart_html(
                fig, note=("REVOLSL (revolving consumer credit, monthly) vs. DRCCLACBS (credit-card "
                          "delinquency rate, quarterly — held flat between quarterly prints so both "
                          "series share one date axis). Credit growing while delinquencies stay flat or "
                          "fall is a healthy consumer; credit growing alongside rising delinquencies "
                          "signals the consumer is leaning on credit to sustain spending.")
            ) + series_table_expander(
                "Retail Credit vs. Delinquency Rate", list(common), {
                    "Retail Credit Outstanding ($M)": credit_s.loc[common].values.tolist(),
                    "Delinquency Rate (%)": delinq_on_credit_dates.loc[common].values.tolist(),
                }, decimals=2,
            )

    return section_html("consumer", tiles, charts_html)


def build_equities_section(symbol_storage):
    tiles = ""
    for ticker, label in [("SPY", "S&P 500 (SPY)"), ("RSP", "Equal-Weight S&P 500 (RSP)"),
                          ("^VIX", "VIX"), ("^VVIX", "VVIX")]:
        df = load_series(symbol_storage, ticker)
        tiles += kpi_tile(label, ticker, df, "close", decimals=2, favorable="up",
                          chart_points=90)

    charts_html = ""
    spy = load_series(symbol_storage, "SPY")

    # Featured chart — RSP/SPY ratio vs SPY, both indexed to 100 (same pattern
    # as the Consumer section's XLY/XLP ratio) — a market-breadth read: a
    # rising ratio means the equal-weight index is keeping pace with or
    # beating the cap-weighted index, i.e. gains are broad-based across
    # constituents rather than concentrated in a handful of mega-caps; a
    # falling ratio means cap-weighted mega-cap names are carrying the index
    # while the average stock lags.
    rsp = load_series(symbol_storage, "RSP")
    if rsp is not None and spy is not None:
        common = rsp.index.intersection(spy.index).sort_values()[-120:]
        if len(common) >= 2:
            ratio = rsp.loc[common, "close"] / spy.loc[common, "close"]
            ratio_idx = ratio / ratio.iloc[0] * 100
            spy_idx = spy.loc[common, "close"] / spy.loc[common, "close"].iloc[0] * 100
            fig = cvp.line_chart(
                list(common), {
                    "RSP/SPY Ratio (indexed)": ratio_idx.values.tolist(),
                    "SPY (indexed)": spy_idx.values.tolist(),
                },
                title="Equal-Weight vs. Cap-Weight S&P 500 (RSP/SPY), and SPY — Indexed to 100",
                ylabel="Index (start = 100)", height=380,
            )
            charts_html += featured_chart_html(
                fig, note=("Market-breadth proxy: RSP is the equal-weight S&P 500, SPY is cap-weight. "
                          "Ratio rising = breadth improving (gains spread across constituents, not just "
                          "mega-caps); ratio falling = leadership narrowing to the largest names.")
            ) + series_table_expander(
                "RSP/SPY Ratio", list(common), {
                    "RSP Close": rsp.loc[common, "close"].values.tolist(),
                    "SPY Close": spy.loc[common, "close"].values.tolist(),
                    "RSP/SPY Ratio": ratio.values.tolist(),
                }, decimals=4,
            )

    # Featured chart — VIX vs VVIX (volatility of volatility), dual axis,
    # trailing 120 sessions — how much the vol-of-vol regime is confirming
    # or diverging from the VIX level itself
    vix, vvix = load_series(symbol_storage, "^VIX"), load_series(symbol_storage, "^VVIX")
    if vix is not None and vvix is not None:
        common = vix.index.intersection(vvix.index).sort_values()[-120:]
        if len(common) >= 2:
            fig = cvp.dual_axis_line_chart(
                list(common), "VIX", vix.loc[common, "close"].values.tolist(),
                "VVIX", vvix.loc[common, "close"].values.tolist(),
                title="Volatility Index (VIX) vs. Volatility of VIX (VVIX)",
                primary_ylabel="VIX", secondary_ylabel="VVIX", height=380,
            )
            charts_html += featured_chart_html(fig) + series_table_expander(
                "VIX vs. VVIX", list(common), {
                    "VIX Close": vix.loc[common, "close"].values.tolist(),
                    "VVIX Close": vvix.loc[common, "close"].values.tolist(),
                },
            )

    # Featured chart — SPY vs VIX, dual axis, trailing 120 sessions — the
    # classic equity-level-vs-fear-gauge inverse relationship
    if spy is not None and vix is not None:
        common = spy.index.intersection(vix.index).sort_values()[-120:]
        if len(common) >= 2:
            fig = cvp.dual_axis_line_chart(
                list(common), "SPY", spy.loc[common, "close"].values.tolist(),
                "VIX", vix.loc[common, "close"].values.tolist(),
                title="SPY vs. VIX", primary_ylabel="SPY ($)", secondary_ylabel="VIX", height=380,
            )
            charts_html += featured_chart_html(fig) + series_table_expander(
                "SPY vs. VIX", list(common), {
                    "SPY Close": spy.loc[common, "close"].values.tolist(),
                    "VIX Close": vix.loc[common, "close"].values.tolist(),
                },
            )

    # Featured chart — trailing 63-session sector return correlation
    tickers = ["SPY", "BND", "TLT", "XLE", "XLRE", "XLU", "XLK", "XLV",
               "XLB", "XLI", "XLC", "XLY", "XLP", "XLF"]
    returns = {}
    for t in tickers:
        df = load_series(symbol_storage, t)
        if df is not None and "close" in df.columns:
            r = df["close"].pct_change().dropna().tail(63)
            if len(r) > 10:
                returns[t] = r
    if len(returns) >= 4:
        combined = pd.concat(returns, axis=1, sort=False).dropna(how="all")
        corr = combined.corr().round(2)
        fig = cvp.heatmap(list(corr.columns), list(corr.columns), corr.values.tolist(),
                          title="Sector Return Correlation — Trailing 63 Sessions", height=560)
        charts_html += featured_chart_html(fig)

    return section_html("equities", tiles, charts_html)


def _collect_curve_rows(symbol_storage, futures_root):
    """Every dated contract tracked for futures_root (seeded by
    .claude/tools/futures_roll_window.py, tagged in the registry with
    futures_root=<root>), sorted chronologically (index 0 = current front
    month). Returns a list of dicts: label, series_id, series (close, dated
    index). Empty list if fewer than 2 contracts are tracked yet."""
    try:
        reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    contracts = [v for v in reg.values() if isinstance(v, dict) and v.get("futures_root") == futures_root]
    if len(contracts) < 2:
        return []

    rows = []
    for meta in contracts:
        sid = meta["series_id"]
        df = load_series(symbol_storage, sid)
        if df is None or "close" not in df.columns:
            continue
        s = df["close"].dropna()
        if s.empty:
            continue
        code, yy = sid[len(futures_root)], sid[len(futures_root) + 1:len(futures_root) + 3]
        rows.append({
            "sort_key": (2000 + int(yy), list(_MONTH_NAMES).index(code)),
            "label": f"{_MONTH_NAMES.get(code, code)} '{yy}",
            "series_id": sid,
            "series": s,
        })
    rows.sort(key=lambda r: r["sort_key"])
    return rows if len(rows) >= 2 else []


ROLLING_BAND_WINDOW = 50   # trading days — Bollinger-style rolling mean/std for front-month charts
# Caps how much history each rolling-band chart PLOTS (not how much is pulled/
# stored) — some continuous tickers (coffee/cocoa/cotton) carry 6,600+ rows
# back to 2000, and 7 traces (price + 6 band lines) x that many points was the
# single largest contributor to the 2026-07-14 dashboard hitting 17.7MB. 3
# trading years keeps the rolling-regime picture (the whole point of a 50D
# window is "recent normal," not multi-decade history) while cutting the
# worst-case chart's point count by ~9x. The KPI tile / other uses of the full
# series are untouched — this only trims what THIS chart type displays.
ROLLING_BAND_DISPLAY_DAYS = 756


def commodity_curve_block(symbol_storage, futures_root, chart_label, ylabel):
    """Two charts for a dated-contract-tracked commodity: (1) a forward-curve
    SLIDER — the same tracked 6-contract strip's shape at monthly checkpoints
    over history, not just today's snapshot, so contango/backwardation
    forming or unwinding is visible directly; (2) the current front-month
    contract's own price history with a ROLLING (Bollinger-style) mean/1-2-3σ
    band over its full available lookback. Returns "" if fewer than 2 dated
    contracts are tracked (call commodity_band_chart_continuous instead for
    commodities without dated-contract coverage — see that function)."""
    rows = _collect_curve_rows(symbol_storage, futures_root)
    if not rows:
        return ""
    exchange = rows[0]["series_id"].split(".")[-1]
    labels = [r["label"] for r in rows]

    # Forward curve — SLIDER across history, UNION of each contract's own
    # dates (not intersection): some months in the strip only started trading
    # weeks ago (e.g. a newly-listed far month), so requiring every contract
    # to have data on every date would collapse the slider to almost nothing
    # for those commodities. A contract with no price yet on an early date is
    # a real gap (that month didn't exist/trade yet), not missing data — the
    # line simply starts partway through as more months come online.
    combined = pd.concat({r["label"]: r["series"] for r in rows}, axis=1).sort_index()
    monthly = combined.resample("MS").last().dropna(how="all").tail(36)
    monthly = pd.concat([monthly, combined.iloc[[-1]]]).sort_index()
    monthly = monthly[~monthly.index.duplicated(keep="last")]
    dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in monthly.index]
    matrix = [[None if pd.isna(v) else float(v) for v in monthly.loc[d, labels]] for d in monthly.index]
    as_of_str = dates[-1]

    fig_curve = cvp.line_chart_slider(dates, labels, matrix,
                                      title=f"{chart_label} Forward Curve", ylabel=ylabel, height=400)
    table = data_table_html(["Contract", "Latest Close", "As Of"], [
        [r["label"], fmt_num(float(r["series"].iloc[-1]), 2),
         pd.Timestamp(r["series"].index[-1]).strftime("%Y-%m-%d")]
        for r in rows
    ])
    curve_html = featured_chart_html(
        fig_curve, note=(f"Dated {exchange} contracts, {len(rows)}-month strip, sliding through monthly "
                         f"checkpoints (plus the exact latest date) — distinct from the front-month "
                         f"continuous ticker used elsewhere on this dashboard. Earlier slider positions "
                         f"may show fewer months if a far-dated contract hadn't started trading yet; "
                         f"shape shows contango (upward) vs. backwardation (downward) directly.")
    ) + expander_html(f"{chart_label} forward curve — contract table (latest, {as_of_str})", table)

    # Front-month contract, own full history, ROLLING mean/1-2-3σ bands
    front = rows[0]
    band_html = _front_month_band_chart(chart_label, front["label"], front["series_id"],
                                        front["series"], ylabel)

    return curve_html + band_html


def _front_month_band_chart(chart_label, contract_label, series_id, s, ylabel):
    full_span = (pd.Timestamp(s.index[0]), pd.Timestamp(s.index[-1]), len(s))
    s = s.tail(ROLLING_BAND_DISPLAY_DAYS)
    fig = cvp.line_chart_with_rolling_bands(
        list(s.index), s.values.tolist(), f"{chart_label} Front Month",
        window=ROLLING_BAND_WINDOW,
        title=f"{chart_label} Front Month ({contract_label}, {series_id}) — {ROLLING_BAND_WINDOW}D Rolling Bands",
        ylabel=ylabel, height=420,
    )
    trimmed_note = (f" (trimmed for chart size from {full_span[2]:,} available days back to "
                    f"{full_span[0].strftime('%Y-%m-%d')})" if full_span[2] > len(s) else "")
    return featured_chart_html(
        fig, note=(f"{ROLLING_BAND_WINDOW}-trading-day rolling mean and std-dev bands (Bollinger-style — "
                  f"both drift with the data) over the trailing {len(s):,} trading days "
                  f"({pd.Timestamp(s.index[0]).strftime('%Y-%m-%d')} – "
                  f"{pd.Timestamp(s.index[-1]).strftime('%Y-%m-%d')}){trimmed_note}. This is the specific "
                  f"contract's own trading history, not a spliced continuous series — it will only cover "
                  f"the period since that contract was listed/tracked, and the identity behind \"front "
                  f"month\" changes as contracts roll.")
    )


def commodity_band_chart_continuous(symbol_storage, ticker, chart_label, ylabel):
    """Same rolling-band treatment as commodity_curve_block's front-month
    chart, but on the CONTINUOUS auto-rolling ticker (e.g. KC=F) — for
    commodities where Yahoo does not serve individual dated contracts (coffee,
    cocoa, cotton, lumber; confirmed unreachable 2026-07-14, see
    futures_roll_window.py's docstring). No curve chart is possible without
    dated contracts."""
    df = load_series(symbol_storage, ticker)
    if df is None or "close" not in df.columns:
        return ""
    s = df["close"].dropna()
    if len(s) < 30:
        return ""
    full_span = (pd.Timestamp(s.index[0]), pd.Timestamp(s.index[-1]), len(s))
    s = s.tail(ROLLING_BAND_DISPLAY_DAYS)
    fig = cvp.line_chart_with_rolling_bands(
        list(s.index), s.values.tolist(), f"{chart_label} (Continuous Front Month)",
        window=ROLLING_BAND_WINDOW,
        title=f"{chart_label} — Continuous Front Month ({ticker}), {ROLLING_BAND_WINDOW}D Rolling Bands",
        ylabel=ylabel, height=420,
    )
    trimmed_note = (f" (trimmed for chart size from {full_span[2]:,} available days back to "
                    f"{full_span[0].strftime('%Y-%m-%d')})" if full_span[2] > len(s) else "")
    return featured_chart_html(
        fig, note=(f"{ROLLING_BAND_WINDOW}-trading-day rolling mean and std-dev bands (Bollinger-style) "
                  f"over the trailing {len(s):,} trading days ({pd.Timestamp(s.index[0]).strftime('%Y-%m-%d')} "
                  f"– {pd.Timestamp(s.index[-1]).strftime('%Y-%m-%d')}){trimmed_note}. Yahoo does not serve "
                  f"individual dated contracts for this commodity, so no forward curve chart is possible "
                  f"here — this is the auto-rolling continuous front-month series instead.")
    )


def _common_month_rows(*row_lists):
    """Pairs N commodities' dated-contract rows (from _collect_curve_rows) by
    matching CALENDAR-MONTH label, not list position — needed whenever the
    legs' listed contract months don't line up 1:1 (e.g. Live Cattle trades
    even months only while Lean Hogs also lists July). Position-based zip()
    would silently pair non-corresponding delivery months. Returns a
    chronologically-ordered list of tuples, one row per input list, restricted
    to labels present in EVERY input."""
    if not all(row_lists):
        return []
    label_sets = [set(r["label"] for r in rows) for rows in row_lists]
    common_labels = set.intersection(*label_sets)
    by_label = [{r["label"]: r for r in rows} for rows in row_lists]
    ordered_labels = [r["label"] for r in row_lists[0] if r["label"] in common_labels]
    return [tuple(bl[label] for bl in by_label) for label in ordered_labels]


def _crack_spread_month_block(cl_row, rb_row, ho_row, *, include_table=False):
    """Returns (tile_html, chart_html) for one crack-spread month — a
    kpi_tile (latest value + delta vs. prior session + sparkline, same
    pattern as every commodity price tile) paired with the full band chart.
    No standalone tile-only or chart-only "basic" version — every spread
    variant gets both, front month and months-out alike."""
    common = (cl_row["series"].index.intersection(rb_row["series"].index)
             .intersection(ho_row["series"].index).sort_values())
    if len(common) < 30:
        return "", ""
    cl_s, rb_s, ho_s = cl_row["series"].loc[common], rb_row["series"].loc[common], ho_row["series"].loc[common]
    crack = (2 * 42 * rb_s + 1 * 42 * ho_s) / 3 - cl_s
    mean, std = float(crack.mean()), float(crack.std())
    month = cl_row["label"]

    tile = kpi_tile(
        f"Crack Spread — {month}", f"{cl_row['series_id']}/{rb_row['series_id']}/{ho_row['series_id']}",
        crack.to_frame("crack"), "crack", decimals=2, favorable=None,
        chart_points=60, units_label="$/bbl equiv.",
    )
    fig = cvp.line_chart_with_bands(
        list(common), crack.values.tolist(), f"Crack Spread ({month})", mean=mean, std=std,
        title=f"WTI 3-2-1 Crack Spread — {month} Contracts", ylabel="$/bbl equivalent", height=380,
    )
    chart_html = featured_chart_html(
        fig, note=(f"Formula: (2 barrels RBOB gasoline × 42 gal/bbl × {rb_row['series_id']} price + "
                  f"1 barrel heating oil × 42 gal/bbl × {ho_row['series_id']} price) ÷ 3 barrels "
                  f"− {cl_row['series_id']} (WTI, $/bbl). The 3-2-1 ratio approximates a refinery "
                  f"processing 3 barrels of crude into 2 of gasoline + 1 of heating oil/diesel; the ×42 "
                  f"converts each $/gal product leg to $/bbl-equivalent (1 bbl = 42 gal). "
                  f"Mean ${mean:,.2f}/bbl, σ ${std:,.2f}/bbl over {len(common):,} trading days "
                  f"({common[0].date()} – {common[-1].date()}).")
    )
    if include_table:
        chart_html += series_table_expander(
            f"WTI 3-2-1 Crack Spread ({month})", list(common), {
                f"CL Close ($/bbl, {cl_row['series_id']})": cl_s.values.tolist(),
                f"RB Close ($/gal, {rb_row['series_id']})": rb_s.values.tolist(),
                f"HO Close ($/gal, {ho_row['series_id']})": ho_s.values.tolist(),
                "Crack Spread ($/bbl eq.)": crack.values.tolist(),
            }, decimals=3,
        )
    return tile, chart_html


def _le_he_spread_month_block(le_row, he_row, *, include_table=False):
    """Returns (tile_html, chart_html) for one LE-HE spread month — same
    tile+chart pairing as _crack_spread_month_block, see that docstring."""
    common = le_row["series"].index.intersection(he_row["series"].index).sort_values()
    if len(common) < 30:
        return "", ""
    le_s, he_s = le_row["series"].loc[common], he_row["series"].loc[common]
    spread = le_s - he_s
    mean, std = float(spread.mean()), float(spread.std())
    month = le_row["label"]

    tile = kpi_tile(
        f"LE–HE Spread — {month}", f"{le_row['series_id']}/{he_row['series_id']}",
        spread.to_frame("spread"), "spread", decimals=2, favorable=None,
        chart_points=60, units_label="¢/lb",
    )
    fig = cvp.line_chart_with_bands(
        list(common), spread.values.tolist(), f"LE–HE Spread ({month})", mean=mean, std=std,
        title=f"Live Cattle (LE) – Lean Hogs (HE) Spread — {month} Contracts", ylabel="Spread (¢/lb)", height=380,
    )
    chart_html = featured_chart_html(
        fig, note=(f"{le_row['series_id']} − {he_row['series_id']}. Mean {mean:,.2f}¢/lb, σ {std:,.2f}¢/lb "
                  f"over {len(common):,} trading days ({common[0].date()} – {common[-1].date()}).")
    )
    if include_table:
        chart_html += series_table_expander(
            f"LE–HE Spread ({month})", list(common), {
                f"LE Close (¢/lb, {le_row['series_id']})": le_s.values.tolist(),
                f"HE Close (¢/lb, {he_row['series_id']})": he_s.values.tolist(),
                "Spread (¢/lb)": spread.values.tolist(),
            },
        )
    return tile, chart_html


def build_spreads_subsection(symbol_storage):
    """Cross-commodity spreads, broken out as their own category (was
    previously the first thing shown at the top of Commodities, which buried
    the per-commodity price data below it — moved here per user request).
    Every spread variant (front month AND each months-out contract) gets its
    own kpi_tile (latest value + delta vs. prior session + sparkline, same
    "at a glance" pattern as the commodity price tiles) alongside its full
    band chart — no bare tile-only or chart-only version of either. Front
    month uses the CONTINUOUS ticker (LE=F/HE=F/CL=F/RB=F/HO=F) for maximum
    history depth (back to 2000-2001) plus the full time-series table; months
    -out use the dated contracts (futures_roll_window.py), calendar-month-
    matched across legs (not position-matched — see _common_month_rows), no
    full-history table (chart-size budget), flat (not rolling) mean/1-2-3σ
    bands throughout, matching the front-month convention."""
    tiles = ""
    charts_html = ""

    # ── WTI 3-2-1 Crack Spread — front month (continuous, full history) ────
    cl, rb, ho = (load_series(symbol_storage, t) for t in ("CL=F", "RB=F", "HO=F"))
    if cl is not None and rb is not None and ho is not None:
        common = cl.index.intersection(rb.index).intersection(ho.index).sort_values()
        if len(common) >= 30:
            crack = (2 * 42 * rb.loc[common, "close"] + 42 * ho.loc[common, "close"]) / 3 \
                    - cl.loc[common, "close"]
            mean, std = float(crack.mean()), float(crack.std())
            tiles += kpi_tile(
                "Crack Spread — Front Month", "CL=F / RB=F / HO=F",
                crack.to_frame("crack"), "crack", decimals=2, favorable=None,
                chart_points=60, units_label="$/bbl equiv.",
            )
            fig = cvp.line_chart_with_bands(
                list(common), crack.values.tolist(), "3-2-1 Crack Spread", mean=mean, std=std,
                title="WTI 3-2-1 Crack Spread (2×42×RBOB + 1×42×Heating Oil, ÷3, − WTI) — Front Month, Full History",
                ylabel="$/bbl equivalent", height=380,
            )
            charts_html += featured_chart_html(
                fig, note=(f"Formula: (2 barrels RBOB gasoline × 42 gal/bbl × RB=F price + 1 barrel heating "
                          f"oil × 42 gal/bbl × HO=F price) ÷ 3 barrels − CL=F (WTI, $/bbl) — the standard "
                          f"3-2-1 refinery ratio (3 crude in, 2 gasoline + 1 heating oil out). "
                          f"Mean ${mean:,.2f}/bbl, σ ${std:,.2f}/bbl over "
                          f"{len(common):,} trading days ({common[0].date()} – {common[-1].date()}).")
            ) + series_table_expander(
                "WTI 3-2-1 Crack Spread", list(common), {
                    "CL Close ($/bbl)": cl.loc[common, "close"].values.tolist(),
                    "RB Close ($/gal)": rb.loc[common, "close"].values.tolist(),
                    "HO Close ($/gal)": ho.loc[common, "close"].values.tolist(),
                    "Crack Spread ($/bbl eq.)": crack.values.tolist(),
                }, decimals=3,
            )

    # ── WTI 3-2-1 Crack Spread — 5 additional months out (dated contracts) ──
    cl_rows = _collect_curve_rows(symbol_storage, "CL")
    rb_rows = _collect_curve_rows(symbol_storage, "RB")
    ho_rows = _collect_curve_rows(symbol_storage, "HO")
    groups = _common_month_rows(cl_rows, rb_rows, ho_rows)
    for cl_row, rb_row, ho_row in groups[1:6]:   # [0] is the front month, already shown above via continuous
        tile, chart = _crack_spread_month_block(cl_row, rb_row, ho_row)
        tiles += tile
        charts_html += chart
    if len(groups) < 6:
        charts_html += (f'<div class="chart-note">Only {len(groups)} calendar-matched WTI/RBOB/Heating '
                        f'Oil contract months are currently tracked (all three roll monthly, so this '
                        f'usually reaches 6 — fewer only if a leg was seeded more recently).</div>')

    # ── Live Cattle – Lean Hogs Spread — front month (continuous, full history) ─
    le, he = load_series(symbol_storage, "LE=F"), load_series(symbol_storage, "HE=F")
    if le is not None and he is not None:
        common = le.index.intersection(he.index).sort_values()
        if len(common) >= 30:
            spread = le.loc[common, "close"] - he.loc[common, "close"]
            mean, std = float(spread.mean()), float(spread.std())
            tiles += kpi_tile(
                "LE–HE Spread — Front Month", "LE=F - HE=F",
                spread.to_frame("spread"), "spread", decimals=2, favorable=None,
                chart_points=60, units_label="¢/lb",
            )
            fig = cvp.line_chart_with_bands(
                list(common), spread.values.tolist(), "LE–HE Spread", mean=mean, std=std,
                title="Live Cattle (LE) – Lean Hogs (HE) Spread — Front Month, Full History",
                ylabel="Spread (¢/lb)", height=380,
            )
            charts_html += featured_chart_html(
                fig, note=(f"Mean {mean:,.2f}¢/lb, σ {std:,.2f}¢/lb over "
                          f"{len(common):,} trading days ({common[0].date()} – {common[-1].date()}).")
            ) + series_table_expander(
                "LE–HE Spread", list(common), {
                    "LE Close (¢/lb)": le.loc[common, "close"].values.tolist(),
                    "HE Close (¢/lb)": he.loc[common, "close"].values.tolist(),
                    "Spread (¢/lb)": spread.values.tolist(),
                },
            )

    # ── Live Cattle – Lean Hogs Spread — additional months out (dated contracts) ─
    # LE trades even months only (Feb/Apr/Jun/Aug/Oct/Dec); HE also lists July —
    # the two cycles don't align 1:1, so this reaches at most 5-6 pairs, not
    # always a clean 6 — calendar-matched, see _common_month_rows.
    le_rows = _collect_curve_rows(symbol_storage, "LE")
    he_rows = _collect_curve_rows(symbol_storage, "HE")
    le_he_groups = _common_month_rows(le_rows, he_rows)
    for le_row, he_row in le_he_groups[1:6]:
        tile, chart = _le_he_spread_month_block(le_row, he_row)
        tiles += tile
        charts_html += chart
    if le_he_groups and len(le_he_groups) < 6:
        charts_html += (f'<div class="chart-note">Only {len(le_he_groups)} calendar-matched Live Cattle / '
                        f'Lean Hogs contract months right now — the two products\' listed cycles don\'t '
                        f'fully align (Lean Hogs also lists a July contract Live Cattle doesn\'t have), so '
                        f'this won\'t always reach a full 6.</div>')

    return subsection_html("Spreads", tiles, charts_html, anchor_id="commodities-spreads")


def build_commodities_section(symbol_storage):
    """Precious/industrial metals, energy, and agriculture — front-month
    price + curve/band charts per commodity — plus a Spreads subsection
    (built separately by build_spreads_subsection) for the cross-commodity
    LE-HE and WTI crack spreads."""
    tiles = ""
    charts_html = ""

    # ── Precious Metals ──────────────────────────────────────────────────
    # (root, continuous ticker, label, decimals, unit, dated-contract futures_root/None)
    precious = [("GC=F", "Gold", 1, "$/oz", "GC"), ("SI=F", "Silver", 2, "$/oz", "SI"),
                ("PL=F", "Platinum", 1, "$/oz", "PL"), ("PA=F", "Palladium", 1, "$/oz", "PA")]
    pm_tiles = "".join(
        kpi_tile(label, t, load_series(symbol_storage, t), "close", decimals=d,
                 favorable="up", chart_points=90, units_label=f"{u}, front month")
        for t, label, d, u, root in precious
    )
    pm_charts = "".join(commodity_curve_block(symbol_storage, root, label, u)
                        for t, label, d, u, root in precious)
    charts_html += subsection_html("Precious Metals", pm_tiles, pm_charts,
                                   anchor_id="commodities-precious-metals")

    # ── Industrial Metals ────────────────────────────────────────────────
    industrial = [("HG=F", "Copper", 3, "$/lb", "HG"), ("ALI=F", "Aluminum", 1, "$/tonne", "ALI")]
    im_tiles = "".join(
        kpi_tile(label, t, load_series(symbol_storage, t), "close", decimals=d,
                 favorable="up", chart_points=90, units_label=f"{u}, front month")
        for t, label, d, u, root in industrial
    )
    im_charts = "".join(commodity_curve_block(symbol_storage, root, label, u)
                        for t, label, d, u, root in industrial)
    charts_html += subsection_html("Industrial Metals", im_tiles, im_charts,
                                   anchor_id="commodities-industrial-metals")

    # ── Energy ────────────────────────────────────────────────────────────
    # Diesel has no separate NYMEX contract — HO=F (ULSD/heating oil) IS the
    # standard proxy for diesel, so it is not duplicated as its own tile.
    # (root, continuous ticker, label, decimals, unit, dated-contract futures_root/None)
    # Diesel has no separate NYMEX contract — HO=F (ULSD/heating oil) IS the
    # standard proxy for diesel, so it is not duplicated as its own tile.
    energy = [("CL=F", "WTI Crude", 2, "$/bbl", "CL"), ("BZ=F", "Brent Crude", 2, "$/bbl", "BZ"),
              ("RB=F", "RBOB Gasoline", 3, "$/gal", None), ("HO=F", "Heating Oil / Diesel", 3, "$/gal", None),
              ("NG=F", "Natural Gas", 3, "$/MMBtu", "NG")]
    en_tiles = "".join(
        kpi_tile(label, t, load_series(symbol_storage, t), "close", decimals=d,
                 favorable="up", chart_points=90, units_label=f"{u}, front month")
        for t, label, d, u, root in energy
    )
    en_charts = "".join(
        commodity_curve_block(symbol_storage, root, label, u) if root
        else commodity_band_chart_continuous(symbol_storage, t, label, u)
        for t, label, d, u, root in energy
    )
    charts_html += subsection_html("Energy", en_tiles, en_charts, anchor_id="commodities-energy")

    # ── Agriculture ───────────────────────────────────────────────────────
    # Yahoo does not serve dated contracts for CT/KC/CC/LBR (verified
    # 2026-07-14 — see futures_roll_window.py's docstring), so those four use
    # the continuous-ticker band chart instead of the curve/spread/band trio.
    livestock = [("LE=F", "Live Cattle", 2, "¢/lb", "LE"), ("HE=F", "Lean Hogs", 2, "¢/lb", "HE"),
                 ("GF=F", "Feeder Cattle", 2, "¢/lb", "GF")]
    softs = [("OJ=F", "Orange Juice", 2, "¢/lb", "OJ"), ("CT=F", "Cotton", 2, "¢/lb", None),
             ("KC=F", "Coffee", 2, "¢/lb", None), ("CC=F", "Cocoa", 0, "$/tonne", None),
             ("LBR=F", "Lumber", 1, "$/mbf", None)]
    ag_tiles = "".join(
        kpi_tile(label, t, load_series(symbol_storage, t), "close", decimals=d,
                 favorable="up", chart_points=90, units_label=f"{u}, front month")
        for t, label, d, u, root in livestock + softs
    )
    ag_charts = "".join(
        commodity_curve_block(symbol_storage, root, label, u) if root
        else commodity_band_chart_continuous(symbol_storage, t, label, u)
        for t, label, d, u, root in livestock + softs
    )
    charts_html += subsection_html("Agriculture", ag_tiles, ag_charts, anchor_id="commodities-agriculture")

    charts_html += build_spreads_subsection(symbol_storage)

    return section_html("commodities", tiles, charts_html)


def build_screener_highlights(data_date: str):
    """Full ranked table per key screener group, shown directly under its own
    subsection header — a bare ticker+count tile wasn't informative enough on
    its own, so the table IS the content now, not something tucked behind a
    tile. Reuses run_screener.py's _SECTION_SPECS/_rows_to_table so columns
    and sort order stay in sync with the actual split PDFs."""
    highlight_keys = ["high_breakouts", "low_breakouts", "atr", "iv_atr"]
    MAX_TABLE_ROWS = 100
    blocks_html = ""
    any_data = False
    for key in highlight_keys:
        spec = rs._SECTION_SPECS.get(key)
        if spec is None:
            # rs._SECTION_SPECS is maintained independently in run_screener.py —
            # a key removed/renamed there (has happened twice: _GROUPS on
            # 2026-07-16, these keys on 2026-07-17) shouldn't take down the
            # whole dashboard build. Skip and keep going.
            logging.warning(f"Dashboard: screener key '{key}' not in rs._SECTION_SPECS, skipping")
            continue
        path = rs._source_path(data_date, key)
        if not os.path.exists(path):
            continue
        try:
            rows = spec["processor"](path, **spec["kwargs"])
        except Exception:
            continue
        if not rows:
            continue
        sorted_rows = sorted(rows, key=spec["key_top5"], reverse=True)
        any_data = True
        table = data_table_html(spec["cols"], rs._rows_to_table(sorted_rows, spec["keys"]),
                                max_rows=MAX_TABLE_ROWS)
        blocks_html += subsection_html(f'{spec["label"].title()} ({len(rows):,} names)', "", table,
                                       anchor_id=f"screener-highlights-{key.replace('_', '-')}")

    if not any_data:
        return section_html(
            "screener-highlights",
            f'<div class="tile"><div class="tile-missing">No screener CSVs found for {data_date}</div></div>'
        )

    combined_pdf = SCREENER_REPORTS_DIR / f"{data_date}_screener_report.pdf"
    note = ""
    if combined_pdf.exists():
        note = f'<div class="chart-note">Full screener report for {data_date}: {combined_pdf.name}</div>'

    return section_html("screener-highlights", "", blocks_html + note)


# ── Page assembly ──────────────────────────────────────────────────────────────

PAGE_CSS = f'''
  * {{ box-sizing: border-box; }}
  html {{ scroll-behavior: smooth; }}
  body {{
    font-family: {cvp.FONT_FAMILY};
    background: {cvp.DARK_BG};
    color: {cvp.DARK_FONT};
    margin: 0; padding: 0 0 48px 0;
  }}
  header {{
    padding: 26px 40px 20px 40px;
    border-bottom: 1px solid {cvp.DARK_LINE};
  }}
  header h1 {{ margin: 0 0 4px 0; font-size: 26px; font-weight: bold; }}
  header .sub {{ color: {cvp.DARK_MUTED}; font-size: 13px; }}
  nav.toc {{
    position: sticky; top: 0; z-index: 100;
    padding: 12px 40px; background: {cvp.DARK_CARD_BG};
    font-size: 13px; border-bottom: 1px solid {cvp.DARK_LINE};
  }}
  nav.toc .nav-item {{
    position: relative; display: inline-block; margin-right: 20px;
    padding-bottom: 14px; margin-bottom: -14px;
  }}
  nav.toc .nav-item > a {{
    color: {cvp.DARK_FONT}; text-decoration: none;
    font-weight: bold; opacity: 0.75;
  }}
  nav.toc .nav-item > a:hover {{ opacity: 1; color: {cvp.CATEGORICAL[0]}; }}
  nav.toc .dropdown {{
    display: none; position: absolute; top: 100%; left: -14px; min-width: 250px;
    background: {cvp.DARK_CARD_BG}; border: 1px solid {cvp.DARK_LINE}; border-radius: 8px;
    padding: 8px 0; margin-top: 0; box-shadow: 0 10px 28px rgba(0,0,0,0.45);
  }}
  nav.toc .nav-item:hover .dropdown {{ display: block; }}
  nav.toc .dropdown a {{
    display: block; padding: 8px 18px; font-size: 12px; font-weight: normal;
    color: {cvp.DARK_MUTED}; text-decoration: none; white-space: nowrap;
  }}
  nav.toc .dropdown a:hover {{ color: {cvp.DARK_FONT}; background: rgba(255,255,255,0.05); }}
  .section {{ padding: 26px 40px; max-width: 1560px; scroll-margin-top: 56px; }}
  .section h2 {{
    font-size: 19px; color: {cvp.DARK_FONT}; border-bottom: 2px solid {cvp.CATEGORICAL[0]};
    padding-bottom: 6px; margin-bottom: 4px; display: inline-block;
  }}
  .section-desc {{ font-size: 12.5px; color: {cvp.DARK_MUTED}; margin-bottom: 16px; max-width: 900px; }}
  .tile-grid {{
    display: grid; grid-template-columns: repeat(3, 1fr);
    gap: 16px;
  }}
  @media (max-width: 900px) {{ .tile-grid {{ grid-template-columns: repeat(2, 1fr); }} }}
  @media (max-width: 600px) {{ .tile-grid {{ grid-template-columns: 1fr; }} }}
  .tile {{
    background: {cvp.DARK_CARD_BG}; border: 1px solid {cvp.DARK_LINE}; border-radius: 8px;
    padding: 16px 18px 10px 18px;
  }}
  .tile-label {{ font-size: 13px; font-weight: bold; color: {cvp.DARK_FONT}; margin-bottom: 6px; }}
  .tile-value {{ font-size: 26px; font-weight: bold; color: {cvp.DARK_FONT}; }}
  .tile-delta {{ font-size: 12px; font-weight: bold; margin-left: 8px; }}
  .tile-delta.bullish {{ color: {cvp.BULLISH}; }}
  .tile-delta.bearish {{ color: {cvp.BEARISH}; }}
  .tile-delta.neutral {{ color: {cvp.NEUTRAL}; }}
  .tile-chart {{ margin-top: 2px; }}
  .tile-meta {{ font-size: 10px; color: {cvp.DARK_MUTED}; margin-top: 4px; padding-bottom: 6px; }}
  .tile-missing {{ font-size: 12px; color: {cvp.DARK_MUTED}; font-style: italic; }}
  .featured-chart {{
    margin-top: 18px; background: {cvp.DARK_CARD_BG}; border: 1px solid {cvp.DARK_LINE};
    border-radius: 8px; padding: 8px 12px;
  }}
  .subsection {{ margin-top: 24px; padding-top: 16px; border-top: 1px solid {cvp.DARK_LINE}; }}
  .subsection h3 {{ font-size: 14px; color: {cvp.DARK_FONT}; margin: 0 0 10px 0; }}
  .chart-note {{ font-size: 11px; color: {cvp.DARK_MUTED}; margin: 6px 4px 2px 4px; }}
  .expander {{
    margin-top: 10px; background: {cvp.DARK_CARD_BG}; border: 1px solid {cvp.DARK_LINE};
    border-radius: 8px; padding: 2px 14px;
  }}
  .expander summary {{
    cursor: pointer; padding: 10px 2px; font-size: 12.5px; font-weight: bold;
    color: {cvp.DARK_FONT}; list-style: none;
  }}
  .expander summary::-webkit-details-marker {{ display: none; }}
  .expander summary::before {{ content: "▸  "; color: {cvp.CATEGORICAL[0]}; }}
  .expander[open] summary::before {{ content: "▾  "; }}
  .expander-body {{ padding: 2px 2px 14px 2px; }}
  .table-wrap {{
    overflow: auto; max-height: 480px; border: 1px solid {cvp.DARK_LINE}; border-radius: 6px;
  }}
  .data-table {{ border-collapse: collapse; width: 100%; font-size: 11.5px; }}
  .data-table th {{
    position: sticky; top: 0; background: {cvp.DARK_CARD_BG}; color: {cvp.DARK_FONT};
    text-align: center; font-weight: bold; padding: 7px 10px;
    border-bottom: 2px solid {cvp.CATEGORICAL[0]};
  }}
  .data-table td {{
    padding: 5px 10px; text-align: right; color: {cvp.DARK_MUTED};
    border-bottom: 1px solid {cvp.DARK_LINE}; white-space: nowrap;
  }}
  .data-table td:first-child {{ text-align: left; color: {cvp.DARK_FONT}; }}
  .data-table tr:hover td {{ background: rgba(255,255,255,0.04); }}
  .table-note {{ font-size: 10.5px; color: {cvp.DARK_MUTED}; margin: 6px 4px 0 4px; }}
  footer {{ padding: 20px 40px; font-size: 11px; color: {cvp.DARK_MUTED}; }}
'''


def build_dashboard(data_date: str) -> str:
    config = get_backtest_config()
    economic_storage = DataStorage(base_path=config["economic_save_file_path"])
    symbol_storage = DataStorage(base_path=config["symbol_save_file_path"])
    alternative_storage = DataStorage(base_path=config["alternative_save_file_path"])
    mapping = config["economic_mapping"]

    sections = [
        build_equities_section(symbol_storage),
        build_gdp_section(economic_storage, mapping),
        build_labor_section(economic_storage, mapping),
        build_housing_section(economic_storage, mapping),
        build_liquidity_section(economic_storage, mapping),
        build_rates_section(economic_storage, mapping),
        build_consumer_section(economic_storage, symbol_storage, alternative_storage, mapping),
        build_commodities_section(symbol_storage),
        build_screener_highlights(data_date),
    ]

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    def nav_item(sid):
        subs = SECTION_SUBSECTIONS.get(sid, [])
        dropdown = ""
        if subs:
            links = "".join(f'<a href="#{anchor}">{label}</a>' for label, anchor in subs)
            dropdown = f'<div class="dropdown">{links}</div>'
        return f'<div class="nav-item"><a href="#{sid}">{SECTION_TITLES[sid]}</a>{dropdown}</div>'

    toc = "".join(nav_item(sid) for sid in SECTION_ORDER)

    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Daily Research Dashboard — {data_date}</title>
{cvp.get_plotly_js_inline()}
<style>{PAGE_CSS}</style>
</head>
<body>
<header>
  <h1>Daily Research Dashboard</h1>
  <div class="sub">Data as of {data_date} · Generated {generated_at}</div>
</header>
<nav class="toc">{toc}</nav>
{"".join(sections)}
<footer>
  Source: local economic/price/alternative data pulled via a0_data_update.py and
  screener CSVs via a0_screener.py. Charts are interactive (scroll/drag to zoom,
  hover for exact values, double-click to reset). Generated by
  03. Automation/a101_daily_dashboard.py — extend by adding kpi_tile() calls in
  the relevant build_*_section() function.
</footer>
</body>
</html>'''


# ── CLI entry point ────────────────────────────────────────────────────────────

def main():
    logging.info("Dashboard: Started")
    try:
        parser = argparse.ArgumentParser(description="Generate the daily research dashboard HTML.")
        parser.add_argument("--date", default=None, help="Data date YYYY-MM-DD (default: SPY's latest bar date).")
        args = parser.parse_args()

        data_date = args.date
        if data_date is None:
            config = get_backtest_config()
            symbol_storage = DataStorage(base_path=config["symbol_save_file_path"])
            spy = load_series(symbol_storage, "SPY")
            data_date = (pd.Timestamp(spy.index[-1]).strftime("%Y-%m-%d")
                         if spy is not None else datetime.now().strftime("%Y-%m-%d"))

        html = build_dashboard(data_date)

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        output_path = OUTPUT_DIR / f"{data_date}_daily_dashboard.html"
        output_path.write_text(html, encoding="utf-8")

        logging.info(f"Dashboard: written -> {output_path}")
        print(f"Dashboard written: {output_path}")
    except Exception:
        logging.exception("Dashboard: Failed")
        raise
    finally:
        logging.info("Dashboard: Complete")


if __name__ == "__main__":
    main()
