"""
run_screener.py
Parametrized screener report runner — generates branded PDFs from the daily
screener CSVs produced by a6_research_screeners.py (via a0_screener.py).

Covers every screener the daily pipeline actually produces, MINUS Top
Gainers/Losers, and with MA50+MA200 merged (2026-07-16, see below). High
Implied Volatility (iv_high) was removed 2026-07-16 rework #3, then
RE-ADDED 2026-07-23 at an 80% threshold (see rework note below):
    52W High / Low Breakouts (+ Near)         01. Momentum/
    ATR Screener                              03. ATR/
    Crossed Above/Below BOTH MA50 & MA200     04. MA50/ + 05. MA200/ (merged)
    High IV Range Bound (IV/ATR)              07. IV ATR/
    High Implied Volatility (>80%, no range)  08. IV High/

2026-07-23 rework #6 — two changes, both upstream in a6_research_screeners.py
(not this file, but affecting what these sections show):
  - ATM IV for both iv_atr and iv_high is now the MEDIAN of per-expiration ATM
    IV across all future expirations within ~6 months, not just the single
    nearest expiration (previous behavior was blind to the rest of the term
    structure). A data-quality gate was also added upstream: an expiration
    whose ATM contracts show no live bid/ask/open_interest (an intermittent
    Yahoo/yfinance degraded-snapshot issue) is excluded from the median rather
    than polluting it with a placeholder IV value.
  - iv_high re-added to this report at iv_threshold=0.80 (was 1.00, and was
    excluded from the report entirely since rework #3) — a pure high-IV screen
    alongside the existing 100%-threshold range-bound iv_atr screen.

2026-07-16 rework #2 (universe/depth changes from user review of the first
rework's sample):
  - Top Gainers / Top Losers sections REMOVED (user judged them redundant
    with the breakout screeners).
  - Crossed Above MA50 and Crossed Above MA200 MERGED into one "crossed
    above both" screener (intersection by ticker — only names confirming the
    signal on BOTH timeframes the same day); same merge for the two "below"
    screeners. See process_ma_both() in generate_screener_report.py.
  - Universal floor extended from price-only to price + volume: a ticker
    must have closed above $10 every session in its trailing 30 sessions AND
    its latest session's share volume must be >= 1,000,000 shares (see
    _passes_liquidity_floors below — both checks share one bars-CSV read per
    ticker).
  - ETF exclusion: every screener is stocks/futures only now, no ETFs (see
    _is_etf, using company_reference.py's cached quote_type).
  - Write-ups are detailed again (reversing the first rework's light-touch
    flavor/link columns, which the user explicitly said to ignore) — every
    one of a section's (up to 10) rows gets a full write-up (company,
    catalyst, deeper-dive paragraph, a Bullish/Bearish/Fade/Watch&Hold/Follow
    recommendation) on a dedicated write-ups page, not in the table itself.
    The table itself now shows ONLY the raw screener columns (no Company/
    Sector/Theme) plus a "Details" column that jumps to that ticker's
    write-up via an internal PDF link.
  - Every section forces a page break between its table and its write-ups
    page — write-ups commonly run 1.5-2 pages on their own (10 detailed
    entries don't fit on one), so 2.5-3 pages/section in practice; the
    table page carries that section's Sources/footnotes so citations always
    live on a fixed page regardless of how many write-up pages follow.

2026-07-18 rework #4 (token-cost reduction — morning run was burning most of
the day's usage on research alone) — SUPERSEDED same day by rework #5 below,
kept here for history: REPORT_ROW_CAP (both table AND write-ups) was
initially dropped from 10 to 5 across the board. User reviewed the sample,
liked the lighter top-5 write-up load, but asked to see the table's usual
top-10 back — hence rework #5's split into two separate caps.

2026-07-18 rework #5 (same day, user follow-up on rework #4's sample) — the
CURRENT behavior:
  - REPORT_ROW_CAP restored to 10 (table rows/section, back to original) —
    criteria text and all "capped to the top N" doc references still derive
    from this constant, so they read "10" again automatically.
  - New WRITEUP_ROW_CAP = 5 — of a section's (up to 10) table rows, only the
    first 5 by rank are REQUIRED to get a full researched write-up (roughly
    the same ~50% research-volume cut rework #4 was going for, without
    shrinking the table). Rows ranked 6-10 still render in the table; their
    write-up slot shows generate_screener_report.py's new
    WRITEUP_OUTSIDE_CAP note (not the WRITEUP_MISSING failure marker) UNLESS
    that ticker already has real research because it separately ranked in
    another section's top 5 (Step 4a's cross-reference dedup still applies —
    see _build_writeups).
  - Page-budget note: only 5 of a section's up to-10 write-up slots are
    full-length now (the other 0-5 are a single short line), so page count
    per section should land at or below the original pre-rework-#4 figure —
    not yet reverified against a real run under this exact split.
  - Key Themes block REMOVED (2026-07-16 rework #1's addition — explicitly
    superseded by this rework's per-ticker detail requirement).
  - Nav bar: generate_report() in generate_screener_report.py builds one
    clickable nav tab per section automatically, using each spec's short
    nav_label (e.g. "52W HB") rather than the full section label — nothing
    to do here.

2026-07-16 rework #3 (from user review of rework #2's sample):
  - High Implied Volatility (iv_high) screener REMOVED — only High IV
    Range Bound (iv_atr) remains.
  - Volume floor corrected from a $1M DOLLAR-volume check to a plain
    1,000,000-SHARE floor on the latest session (see _passes_liquidity_floors).
  - Header bar fixed to a uniform dark color (was per-section) and the
    nav-highlight one-page-lag bug fixed — see generate_screener_report.py.

Company name / sector / quote_type are attached automatically via
company_reference.py (cached yfinance lookup) — needed internally for the
ETF filter and the write-up's company name field, even though Sector/Theme
are no longer rendered as table columns.

Usage (CLI):
    python run_screener.py --date 2026-07-11

Usage (import):
    from run_screener import run_screener_reports

    path = run_screener_reports(
        data_date="2026-07-11",
        writeups={"AXTI": {
            "catalyst": "China export-control news drove the surge [1].",
            "deep_dive": "Longer synthesis of what's actually going on...",
            "recommendation": "Follow the Trend",
        }},
        footnotes={"iv_atr": ["Reuters, 2026-07-11."]},
    )
    # path == ".../2026-07-11_screener_report.pdf"
"""

import os
import shutil
import argparse
import pandas as pd
from xml.sax.saxutils import escape as _xml_escape

from generate_screener_report import (
    generate_report, _merge_company_info,
    process_momentum, process_atr, process_ma_both, process_iv_atr, process_iv_high,
)

# ── Path Resolution ───────────────────────────────────────────────────────────
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCREENERS_DIR = os.path.join(BASE_DIR, "02. Outputs", "A. Screeners")
# 2026-08-02: Screener Reports are an exempted category (MAPPING.md §6) that
# stays under 02. Outputs/ rather than routing to F. AI — this is now the
# sole save location, no separate Claude Research staging copy anymore (the
# old 0. Reports/ flat-index folder was retired and its contents merged into
# 02. Outputs/F. AI/).
DEFAULT_OUTPUT_DIR = os.path.join(
    BASE_DIR, "02. Outputs", "A. Screeners", "00. Reports"
)
DEFAULT_SCREENERS_COPY_DIR = None
BARS_DIR = os.path.join(BASE_DIR, "02. Inputs", "A. Bars", "18. 1-Day Bars")

# ── Universal liquidity floors ───────────────────────────────────────────────
# 2026-07-16: every screener shares these on top of its own existing same-day
# filters. Both checks are derived from the SAME daily-bars CSV read (one file
# read per ticker, cached) — momentum/breakout screener CSVs carry no raw
# share-volume column (only VolRatio, a ratio not an absolute), so bars data
# is the only source with both price and volume for every screener type.
#
# 2026-07-16 correction: the volume floor was initially built as a $1M
# DOLLAR-volume check (price x volume) from an ambiguous verbal spec
# ("greater than one million dollars"); user clarified afterward it should
# be a raw 1,000,000-SHARE floor on the latest session's volume, matching
# the convention used elsewhere in this pipeline (e.g. the old gainers/
# losers screener's own "volume >= 1,000,000 shares" filter). Fixed to a
# plain share-count check.

PRICE_FLOOR = 10.0
PRICE_FLOOR_LOOKBACK = 30
VOLUME_FLOOR = 1_000_000

# 2026-07-16 addition: delisting/going-private filter. Root-caused from the
# first real (non-placeholder) run of this pipeline — 7 of 51 tickers that
# day (ALEX, TPH, WSR, HOUS, PLYM, SPR, HYAC) had already delisted/gone
# private/SPAC-converted weeks-to-months earlier, but each still surfaced in
# a breakout screen because its bars CSV stopped updating on its actual
# delisting date and its frozen last price happened to sit at/near its
# "52-week high" forever after. Verified empirically: every one of those 7
# tickers' last bar-file row date matched its real delisting date exactly
# (e.g. WSR delisted 2026-07-14, last bar row 2026-07-13; HOUS merger closed
# 2026-01-09, last bar row 2026-01-08). A ticker whose last bar row is more
# than DELISTED_STALENESS_DAYS behind `data_date` is treated as delisted and
# excluded. Known limitation: a delisting within the last few trading days
# (this bit WSR, only 3 calendar days stale at detection time) may not yet
# be far enough behind the threshold to catch on day 1-2 — it self-corrects
# within the DELISTED_STALENESS_DAYS window as the file falls further behind
# without a tighter threshold risking false positives against ordinary 1-2
# day data-pipeline lag (a real, recurring failure mode — see the
# 2026-07-15 "suspiciously stale" fix in a1_backtest_data.py).
DELISTED_STALENESS_DAYS = 10

_LIQUIDITY_CACHE: dict = {}


def _passes_liquidity_floors(ticker: str, data_date: str) -> bool:
    cache_key = (ticker, data_date)
    if cache_key in _LIQUIDITY_CACHE:
        return _LIQUIDITY_CACHE[cache_key]
    path = os.path.join(BARS_DIR, f"{ticker}.csv")
    ok = False
    try:
        df = pd.read_csv(path, usecols=["date", "close", "volume"])
        last_date = pd.Timestamp(df["date"].iloc[-1])
        ref_date = pd.Timestamp(data_date)
        if (ref_date - last_date).days <= DELISTED_STALENESS_DAYS:
            tail = df.tail(PRICE_FLOOR_LOOKBACK)
            if len(tail) >= PRICE_FLOOR_LOOKBACK and tail["close"].min() > PRICE_FLOOR:
                if tail.iloc[-1]["volume"] >= VOLUME_FLOOR:
                    ok = True
    except (FileNotFoundError, ValueError, KeyError, IndexError):
        ok = False
    _LIQUIDITY_CACHE[cache_key] = ok
    return ok


def _is_etf(row: dict) -> bool:
    """Stocks/futures only (2026-07-16 user request) — excludes ETFs via
    company_reference.py's cached quote_type (yfinance quoteType: EQUITY,
    ETF, MUTUALFUND, FUTURE, ...). Only ETF is excluded; FUTURE is explicitly
    allowed per the request ("stocks or futures only")."""
    return str(row.get("quote_type", "")).strip().upper() == "ETF"


# screener key -> (subfolder, filename template). Simple single-file screeners.
_SOURCE_FILES = {
    "high_breakouts": ("01. Momentum", "{date}_momentum_screener_high_breakouts.csv"),
    "low_breakouts": ("01. Momentum", "{date}_momentum_screener_low_breakouts.csv"),
    "near_high_breakouts": ("01. Momentum", "{date}_momentum_screener_near_high_breakouts.csv"),
    "near_low_breakouts": ("01. Momentum", "{date}_momentum_screener_near_low_breakouts.csv"),
    "atr": ("03. ATR", "{date}_atr_screener.csv"),
    "iv_atr": ("07. IV ATR", "{date}_iv_atr_screener.csv"),
    "iv_high": ("08. IV High", "{date}_iv_high_screener.csv"),
}

# Merged MA50+MA200 screener keys need TWO source files (2026-07-16 merge) —
# handled separately from the single-file lookup above.
_MERGED_MA_SOURCES = {
    "crossed_above_both_ma": (
        ("04. MA50", "{date}_ma50_screener_crossed_above_ma50.csv"),
        ("05. MA200", "{date}_ma200_screener_crossed_above_ma200.csv"),
    ),
    "crossed_below_both_ma": (
        ("04. MA50", "{date}_ma50_screener_crossed_below_ma50.csv"),
        ("05. MA200", "{date}_ma200_screener_crossed_below_ma200.csv"),
    ),
}


def _source_path(data_date: str, key: str) -> str:
    subfolder, template = _SOURCE_FILES[key]
    return os.path.join(SCREENERS_DIR, subfolder, template.format(date=data_date))


# ── Helpers ───────────────────────────────────────────────────────────────────

def _format_volume(v) -> str:
    """Abbreviate large share counts (708649 -> '709K', 29090420 -> '29.1M') so
    the Volume column never needs more than ~5-6 characters."""
    v = int(v)
    sign = "-" if v < 0 else ""
    v = abs(v)
    if v >= 1_000_000:
        return f"{sign}{v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"{sign}{v / 1_000:.0f}K"
    return f"{sign}{v}"


def _format_cell(v, key=None):
    if key == "detail_ref":
        # Internal PDF link to this row's write-up on the section's write-ups
        # page (2026-07-16) — always present (every table row gets a
        # write-up entry, even if it's the placeholder marker), so there's no
        # "missing" state to render here, unlike an external citation link.
        return f'<link href="#{_xml_escape(str(v))}"><u>Details</u></link>'
    if key == "volume" and isinstance(v, (int, float)) and v == v:  # v == v: not NaN
        return _format_volume(v)
    if key == "iv_pct" and isinstance(v, (int, float)) and v == v:
        # High-IV names can run into the hundreds/low-thousands of percent
        # (going-concern micro-caps) — 1 decimal under 1000%, whole numbers
        # above, so the column never needs more than ~6 characters.
        return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.1f}"
    if isinstance(v, float):
        return "N/A" if v != v else str(round(v, 2))  # v != v is the NaN check
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return "—"
    return str(v)


def _rows_to_table(rows: list, col_keys: list) -> list:
    """Convert row dicts to list-of-lists for build_screener_table()."""
    return [
        [_format_cell(r.get(k, ""), key=k) for k in col_keys]
        for r in rows
    ]


def _detail_col_idx(keys: list) -> int:
    return keys.index("detail_ref")


# ── Column schemas ────────────────────────────────────────────────────────────
# 2026-07-16: Company/Sector/Theme dropped from every table per user request
# ("just have the details from the CSVs just as is... we'll parse it through
# the write-up down below") — only Ticker + the screener's own raw metric
# columns + a trailing internal-link "Details" column remain. Company/sector
# are still attached to each row dict (via _merge_company_info) for the ETF
# filter and the write-up's company-name field; they're just not rendered.
#
# Widths are relative, not absolute — build_screener_table() auto-scales the
# whole row to CONTENT_W regardless of the raw sum, so these just need
# sensible proportions, not exact pixel math.

_TICKER_COL, _TICKER_KEY, _TICKER_W = "Ticker", "ticker", 45
_DETAIL_COL, _DETAIL_KEY, _DETAIL_W = "Details", "detail_ref", 55

MOM_COLS = [_TICKER_COL, "Price", "52W Hi", "52W Lo", "VolRatio", "RS", "Dist%", _DETAIL_COL]
MOM_KEYS = [_TICKER_KEY, "price", "high_52w", "low_52w", "volume_ratio", "rs", "distance", _DETAIL_KEY]
MOM_WIDTHS = [_TICKER_W, 55, 55, 55, 55, 45, 45, _DETAIL_W]

ATR_COLS = [_TICKER_COL, "Price", "ATR $", "ATR %", "Rng %", "Volume", "VolRatio", _DETAIL_COL]
ATR_KEYS = [_TICKER_KEY, "price", "atr", "atr_pct", "day_range_pct", "volume", "volume_ratio", _DETAIL_KEY]
ATR_WIDTHS = [_TICKER_W, 50, 45, 45, 45, 55, 50, _DETAIL_W]

# Merged MA50+MA200 screener — both timeframes' MA/distance shown side by side
# (2026-07-16 merge; see process_ma_both).
MA_BOTH_COLS = [_TICKER_COL, "Price", "MA50", "Dist50%", "MA200", "Dist200%", "Volume", "VolRatio", _DETAIL_COL]
MA_BOTH_KEYS = [_TICKER_KEY, "price", "ma_50", "distance_pct_50", "ma_200", "distance_pct_200",
                "volume", "volume_ratio", _DETAIL_KEY]
MA_BOTH_WIDTHS = [_TICKER_W, 45, 45, 45, 45, 45, 50, 45, _DETAIL_W]

# No "Range-Bound" column — process_iv_atr() filters to range_bound_3x ==
# True only, so the column would read "True" on every row.
IV_ATR_COLS = [_TICKER_COL, "Price", "IV %", "ATR15d", "Rng/ATR", "Volume", _DETAIL_COL]
IV_ATR_KEYS = [_TICKER_KEY, "price", "iv_pct", "atr_15d", "range_atr_ratio", "volume", _DETAIL_KEY]
IV_ATR_WIDTHS = [_TICKER_W, 50, 40, 50, 50, 55, _DETAIL_W]

# 2026-07-23: pure high-IV screen, no range-bound condition — median ATM IV
# across future expirations (see a6_research_screeners.py), threshold 80%.
IV_HIGH_COLS = [_TICKER_COL, "Price", "IV %", "DaysExp", "Volume", _DETAIL_COL]
IV_HIGH_KEYS = [_TICKER_KEY, "price", "iv_pct", "days_to_expiry", "volume", _DETAIL_KEY]
IV_HIGH_WIDTHS = [_TICKER_W, 50, 40, 45, 55, _DETAIL_W]

def _section(label, title, subtitle, criteria, cols, keys, widths, rows,
             writeups_list, data_date, source_file, nav_label=None):
    return {
        "section_label": label,
        "nav_label": nav_label or label,
        "title": title,
        "subtitle": subtitle,
        "criteria": criteria,
        "columns": cols,
        "col_widths": widths,
        "table_rows": _rows_to_table(rows, keys),
        "link_col_idx": _detail_col_idx(keys),
        "writeups": writeups_list,
        "date": data_date,
        "source_file": source_file,
    }


# 2026-07-16: shared suffix appended to every screener's criteria text — the
# universal floors + ETF exclusion apply on top of each screener's own
# pre-existing same-day filters.
_FLOOR_NOTE = (
    f" Must have closed above ${PRICE_FLOOR:.0f} every session in the trailing "
    f"{PRICE_FLOOR_LOOKBACK} sessions, latest-session volume >= "
    f"{VOLUME_FLOOR:,} shares, not an ETF, and not delisted/gone private "
    f"(bars data must be current within {DELISTED_STALENESS_DAYS} days)."
)


def _momentum_rank_key(r):
    """Breakout-screener ranking: 'highest volume confirmation with the
    strongest relative strength' — volume_ratio primary, RS (NaN-safe)
    secondary, both descending."""
    vr = r.get("volume_ratio", 0) or 0
    rs = r.get("rs", float("-inf"))
    rs = rs if rs == rs else float("-inf")  # NaN check
    return (vr, rs)


def _ma_both_rank_key(r, sign=1):
    """Merged MA50+MA200 ranking: average of the two timeframes' %
    divergence from the MA (sign flips for the 'below' direction, where both
    distance_pct values are negative and 'most negative' should rank first)."""
    d50 = r.get("distance_pct_50", 0) or 0
    d200 = r.get("distance_pct_200", 0) or 0
    return sign * (d50 + d200) / 2.0


# ── Section registry ─────────────────────────────────────────────────────────
# One entry per screener key. Top Gainers/Losers removed and MA50/MA200
# merged (2026-07-16 — see module docstring).

# 2026-07-18: defined here (not after _SECTION_SPECS) so the criteria text
# below can interpolate it directly — single source of truth for the cap,
# was previously a literal "10" duplicated across every criteria string.
#
# 2026-07-18 follow-up (same day): user reviewed the top-5 cut and asked to
# split it — keep the TABLE at 10 rows/section (REPORT_ROW_CAP, unchanged
# from original), but only the top WRITEUP_ROW_CAP (5) of those get a full
# researched write-up. Rows ranked 6-10 still render in the table; their
# write-up slot shows a plain "not in today's top 5" note (see
# generate_screener_report.py's WRITEUP_OUTSIDE_CAP_NOTE) instead of the
# WRITEUP_MISSING failure marker — UNLESS that ticker already has a real
# write-up because it separately ranked in another section's top 5 (Step 4a's
# cross-reference reuse still applies; _build_writeups below doesn't discard
# research that already exists just because this section ranked it 6-10).
REPORT_ROW_CAP = 10
WRITEUP_ROW_CAP = 5

_SECTION_SPECS = {
    "high_breakouts": dict(
        label="52-WEEK HIGH BREAKOUTS", title="52-Week High Breakouts",
        subtitle="Confirmed breakouts through the 52-week high as at {date}",
        criteria="Within 0.5% of the trailing-252-session high AND same-day volume > 1.2x the "
                 "50-day average. Ranked by volume ratio then relative strength descending; "
                 f"capped to the top {REPORT_ROW_CAP}." + _FLOOR_NOTE,
        cols=MOM_COLS, keys=MOM_KEYS, widths=MOM_WIDTHS, processor=process_momentum,
        key_top5=_momentum_rank_key, kwargs=dict(breakout_type="high"), merged=False,
        nav_label="52W HB"),
    "low_breakouts": dict(
        label="52-WEEK LOW BREAKOUTS", title="52-Week Low Breakouts",
        subtitle="Confirmed breakdowns through the 52-week low as at {date}",
        criteria="Within 0.5% of the trailing-252-session low AND same-day volume > 1.2x the "
                 "50-day average. Ranked by volume ratio then relative strength descending; "
                 f"capped to the top {REPORT_ROW_CAP}." + _FLOOR_NOTE,
        cols=MOM_COLS, keys=MOM_KEYS, widths=MOM_WIDTHS, processor=process_momentum,
        key_top5=_momentum_rank_key, kwargs=dict(breakout_type="low"), merged=False,
        nav_label="52W LB"),
    "near_high_breakouts": dict(
        label="52-WEEK NEAR HIGH BREAKOUTS", title="Near 52-Week High Breakouts",
        subtitle="Within 5% of the 52-week high (not yet a confirmed breakout) as at {date}",
        criteria="Within 5% of the trailing-252-session high, excluding names that already "
                 "qualify as a confirmed breakout. Ranked by volume ratio then relative strength "
                 f"descending; capped to the top {REPORT_ROW_CAP}." + _FLOOR_NOTE,
        cols=MOM_COLS, keys=MOM_KEYS, widths=MOM_WIDTHS, processor=process_momentum,
        key_top5=_momentum_rank_key, kwargs=dict(breakout_type="near_high"), merged=False,
        nav_label="52W NHB"),
    "near_low_breakouts": dict(
        label="52-WEEK NEAR LOW BREAKOUTS", title="Near 52-Week Low Breakouts",
        subtitle="Within 5% of the 52-week low (not yet a confirmed breakdown) as at {date}",
        criteria="Within 5% of the trailing-252-session low, excluding names that already "
                 "qualify as a confirmed breakdown. Ranked by volume ratio then relative strength "
                 f"descending; capped to the top {REPORT_ROW_CAP}." + _FLOOR_NOTE,
        cols=MOM_COLS, keys=MOM_KEYS, widths=MOM_WIDTHS, processor=process_momentum,
        key_top5=_momentum_rank_key, kwargs=dict(breakout_type="near_low"), merged=False,
        nav_label="52W NLB"),
    "atr": dict(
        label="ATR SCREENER", title="ATR Screener",
        subtitle="Highest 14-day Average True Range relative to price as at {date}",
        criteria="Price ≥ $1, current volume ≥ 500,000. ATR = 14-day Wilder true-range "
                 f"rolling average. Ranked by ATR% (ATR / price) descending; capped to the top {REPORT_ROW_CAP}."
                 + _FLOOR_NOTE,
        cols=ATR_COLS, keys=ATR_KEYS, widths=ATR_WIDTHS, processor=process_atr,
        key_top5=lambda r: r.get("atr", 0), kwargs={}, merged=False,
        nav_label="ATR"),
    "crossed_above_both_ma": dict(
        label="CROSSED ABOVE MA50 & MA200", title="Crossed Above 50-Day & 200-Day MA",
        subtitle="Crossed above BOTH the 50-day and 200-day moving average within the last "
                 "5 sessions as at {date}",
        criteria="Price ≥ $1, current volume ≥ 500,000, crossed from below to above BOTH the "
                 "50-day and 200-day SMA within 5 sessions (2026-07-16 merge of the previously-"
                 "separate MA50/MA200 sections — intersection only). Ranked by average % "
                 f"divergence above the two MAs descending; capped to the top {REPORT_ROW_CAP}." + _FLOOR_NOTE,
        cols=MA_BOTH_COLS, keys=MA_BOTH_KEYS, widths=MA_BOTH_WIDTHS, processor=process_ma_both,
        key_top5=lambda r: _ma_both_rank_key(r, sign=1), kwargs=dict(direction="above"), merged=True,
        nav_label="MA50/200+"),
    "crossed_below_both_ma": dict(
        label="CROSSED BELOW MA50 & MA200", title="Crossed Below 50-Day & 200-Day MA",
        subtitle="Crossed below BOTH the 50-day and 200-day moving average within the last "
                 "5 sessions as at {date}",
        criteria="Price ≥ $1, current volume ≥ 500,000, crossed from above to below BOTH the "
                 "50-day and 200-day SMA within 5 sessions (2026-07-16 merge — intersection "
                 "only). Ranked by average % divergence below the two MAs descending; capped "
                 f"to the top {REPORT_ROW_CAP}." + _FLOOR_NOTE,
        cols=MA_BOTH_COLS, keys=MA_BOTH_KEYS, widths=MA_BOTH_WIDTHS, processor=process_ma_both,
        key_top5=lambda r: _ma_both_rank_key(r, sign=-1), kwargs=dict(direction="below"), merged=True,
        nav_label="MA50/200-"),
    "iv_atr": dict(
        label="HIGH IV RANGE BOUND", title="High IV, Range-Bound (IV/ATR)",
        subtitle="High implied volatility names still trading inside a tight realized range as at {date}",
        criteria="Median ATM implied volatility across future expirations (≤6mo out) > 100%, "
                 "price ≥ $5 over the last 15 sessions, 50-day average volume ≥ 500,000, "
                 "range-bound (range_bound_3x = True) only. "
                 f"Ranked by IV% descending; capped to the top {REPORT_ROW_CAP}." + _FLOOR_NOTE,
        cols=IV_ATR_COLS, keys=IV_ATR_KEYS, widths=IV_ATR_WIDTHS, processor=process_iv_atr,
        key_top5=lambda r: r.get("iv_pct", 0), kwargs={}, merged=False,
        nav_label="HIGH IV ATR"),
    "iv_high": dict(
        label="HIGH IMPLIED VOLATILITY", title="High Implied Volatility (>80%)",
        subtitle="Elevated options-implied volatility, no range-bound condition, as at {date}",
        criteria="Median ATM implied volatility across future expirations (≤6mo out) > 80%, "
                 "price ≥ $5 over the last 15 sessions, 50-day average volume ≥ 500,000. "
                 f"Ranked by IV% descending; capped to the top {REPORT_ROW_CAP}." + _FLOOR_NOTE,
        cols=IV_HIGH_COLS, keys=IV_HIGH_KEYS, widths=IV_HIGH_WIDTHS, processor=process_iv_high,
        key_top5=lambda r: r.get("iv_pct", 0), kwargs={}, merged=False,
        nav_label="HIGH IV"),
}

# Reading order for the single combined report. Breakouts first (what a
# reader wants same-day), then ATR/MA/volatility screens. Top Gainers/Losers
# removed, MA50+MA200 merged (2026-07-16). High Implied Volatility (iv_high)
# re-added 2026-07-23 at an 80% threshold, alongside the existing 100%-threshold
# range-bound IV/ATR screen — see run_screener.py module docstring.
_SECTION_ORDER = [
    "high_breakouts", "low_breakouts", "near_high_breakouts", "near_low_breakouts",
    "atr",
    "crossed_above_both_ma", "crossed_below_both_ma",
    "iv_atr", "iv_high",
]


def _slug(*parts) -> str:
    import re
    raw = "_".join(str(p) for p in parts)
    return "wr_" + re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")


def _build_writeups(rows: list, writeups: dict, section_key: str) -> list:
    """Attach a 'detail_ref' anchor to every row (for the table's Details
    link) and build the parallel write-ups list consumed by
    generate_screener_report.py's build_section() write-ups page.

    writeups: {ticker: {"catalyst": str, "deep_dive": str,
                         "recommendation": str}} — company name comes from
    the row itself (already merged via _merge_company_info), not this dict.

    2026-07-18: only the first WRITEUP_ROW_CAP (5) of the (up to
    REPORT_ROW_CAP=10) rows are REQUIRED to have a write-up — `rows` arrives
    here already sorted by the section's own ranking (see _build_section), so
    row position IS rank. A required row (rank <= 5) missing from `writeups`
    still renders the WRITEUP_MISSING failure marker. A non-required row
    (rank 6-10) missing from `writeups` renders the separate, non-alarming
    WRITEUP_OUTSIDE_CAP_NOTE instead — expected, not a gap. Either way, if a
    ticker DOES have a `writeups` entry (e.g. because it also ranked in
    another section's top 5 and Step 4a's dedup reused that research), it
    renders in full regardless of this section's own rank — a real write-up
    is never suppressed just because this section ranked the ticker low.
    """
    writeups = writeups or {}
    out = []
    for i, r in enumerate(rows):
        ticker = r.get("ticker", "")
        anchor = _slug(section_key, ticker)
        r["detail_ref"] = anchor
        entry = writeups.get(ticker, {})
        out.append({
            "ticker": ticker,
            "company": r.get("company_name") or "—",
            "catalyst": entry.get("catalyst", ""),
            "deep_dive": entry.get("deep_dive", ""),
            "recommendation": entry.get("recommendation", ""),
            "anchor": anchor,
            "required": i < WRITEUP_ROW_CAP,
        })
    return out


def _build_section(key: str, data_date: str, writeups: dict, footnotes: list = None):
    """Load + process one screener's CSV(s) into a section dict, or None if
    the file(s) missing / 0 qualifying rows.

    2026-07-16: fully deterministic selection — universal price + dollar-
    volume floor, ETF exclusion, then a hard cap to the top REPORT_ROW_CAP
    (10) by the screener's own key_top5 metric. 2026-07-18: only the first
    WRITEUP_ROW_CAP (5) of those rows are required to carry a full write-up
    — see _build_writeups.
    """
    spec = _SECTION_SPECS[key]

    if spec["merged"]:
        (sub50, tmpl50), (sub200, tmpl200) = _MERGED_MA_SOURCES[key]
        path50 = os.path.join(SCREENERS_DIR, sub50, tmpl50.format(date=data_date))
        path200 = os.path.join(SCREENERS_DIR, sub200, tmpl200.format(date=data_date))
        if not (os.path.exists(path50) and os.path.exists(path200)):
            print(f"run_screener: skipping {spec['label']} — missing {path50} or {path200}")
            return None
        rows = spec["processor"](path50, path200, **spec["kwargs"])
        source_file = f"{os.path.basename(path50)} + {os.path.basename(path200)}"
    else:
        path = _source_path(data_date, key)
        if not os.path.exists(path):
            print(f"run_screener: skipping {spec['label']} — no file at {path}")
            return None
        rows = spec["processor"](path, **spec["kwargs"])
        source_file = os.path.basename(path)

    if not rows:
        print(f"run_screener: skipping {spec['label']} — 0 qualifying rows")
        return None

    rows = [r for r in rows if _passes_liquidity_floors(r["ticker"], data_date)]
    if not rows:
        print(f"run_screener: skipping {spec['label']} — 0 rows passed the liquidity floors "
              f"(${PRICE_FLOOR:.0f}/{PRICE_FLOOR_LOOKBACK}-session price, "
              f"{VOLUME_FLOOR:,} share volume, not delisted)")
        return None

    # Company info (incl. quote_type) merged BEFORE the cap — the ETF filter
    # needs it on the full floor-passed candidate pool, not just the final
    # 10, so a true stocks-only top-10 ranking emerges. Bounded by the two
    # liquidity floors already having cut the raw universe down first, and
    # company_reference.py caches by ticker (mostly-cache-hit for this
    # workspace's recurring stock universe).
    rows = _merge_company_info(rows)
    rows = [r for r in rows if not _is_etf(r)]
    if not rows:
        print(f"run_screener: skipping {spec['label']} — 0 non-ETF rows remained")
        return None

    rows = sorted(rows, key=lambda r: spec["key_top5"](r), reverse=True)
    if len(rows) > REPORT_ROW_CAP:
        rows = rows[:REPORT_ROW_CAP]

    writeups_list = _build_writeups(rows, writeups, key)

    section = _section(
        spec["label"], spec["title"], spec["subtitle"].format(date=data_date),
        spec["criteria"], spec["cols"], spec["keys"], spec["widths"], rows,
        writeups_list, data_date, source_file, nav_label=spec.get("nav_label")
    )
    if footnotes:
        section["footnotes"] = footnotes
    return section


# ── Main Runner ───────────────────────────────────────────────────────────────

def run_screener_reports(
    data_date: str,
    writeups: dict = None,
    footnotes: dict = None,
    output_dir: str = None,
    copy_dir: str = DEFAULT_SCREENERS_COPY_DIR,
) -> str:
    """
    Build ONE branded screener PDF covering every screener with qualifying
    data that day, in _SECTION_ORDER (2026-07-16: 9 sections — Top
    Gainers/Losers removed, MA50+MA200 merged into 2 "crossed both" screens).

    Args:
        data_date (str):  Date string matching screener output filenames (YYYY-MM-DD).
        writeups (dict):  {ticker: {"catalyst": str, "deep_dive": str,
                           "recommendation": str}} — a detailed write-up for
                           every ticker across every section's top
                           WRITEUP_ROW_CAP (5, see research_screeners.md Step
                           4) — the table itself still shows REPORT_ROW_CAP
                           (10) rows/section; rows ranked 6-10 are optional
                           (see _build_writeups). recommendation
                           should be one of: "Bullish", "Bearish", "Fade the
                           Move", "Watch & Hold", "Follow the Trend" (colored
                           green/red/neutral accordingly). A ticker missing
                           from this dict still gets a table row + write-up
                           slot, but the write-up renders the visible
                           WRITEUP_MISSING marker instead of content.
        footnotes (dict): {screener_key: [source strings]} — numbered [1],[2]..
                           footnotes for that section, referenced inline from
                           a writeup's catalyst/deep_dive text.
        output_dir (str): Override the save directory. Default:
                           02. Outputs/A. Screeners/00. Reports/.
        copy_dir (str):   Optional second copy destination. Default None —
                           output_dir is already the sole production location
                           (2026-08-02: no more Claude Research staging copy).

    Returns:
        str: the output PDF path.

    Raises:
        RuntimeError: no screener CSV for data_date had any qualifying rows
                      (nothing to report at all that day).
    """
    writeups = writeups or {}
    footnotes = footnotes or {}
    output_dir = output_dir or DEFAULT_OUTPUT_DIR

    sections = [
        s for s in (
            _build_section(k, data_date, writeups, footnotes.get(k))
            for k in _SECTION_ORDER
        )
        if s is not None
    ]
    if not sections:
        raise RuntimeError(f"run_screener_reports: no screener CSVs found for {data_date}")

    output_path = os.path.join(output_dir, f"{data_date}_screener_report.pdf")
    generate_report(
        sections, output_path, report_date=data_date,
        doc_title="Daily Screener Report",
        cover_title="Daily Screener<br/>Report",
        cover_subtitle=f"Momentum, ATR, MA &amp; IV Screens  |  {data_date}",
    )

    if copy_dir:
        os.makedirs(copy_dir, exist_ok=True)
        shutil.copy2(output_path, os.path.join(copy_dir, os.path.basename(output_path)))

    return output_path


DEFAULT_HTML_OUTPUT_DIR = os.path.join(BASE_DIR, ".claude", "00. Intermediate")


def run_screener_reports_html(
    data_date: str,
    writeups: dict = None,
    footnotes: dict = None,
    output_dir: str = None,
) -> str:
    """HTML counterpart to run_screener_reports() — 2026-07-18, built to
    explore an HTML alternative to the daily screener PDF (user request:
    reduce token cost + make navigation actually work). Calls the exact same
    _build_section() as the PDF path, so it's the SAME real data / SAME
    writeups contract / SAME REPORT_ROW_CAP — no separate research pass, just
    a different renderer. Not wired into the daily research_screeners.md
    workflow — 2026-07-18, user reviewed the HTML samples and decided to
    keep the PDF as the production format going forward. Kept available for
    a future on-request render, not deleted, but not part of the daily run
    (default output: .claude/00. Intermediate/, not the production
    Reports/Screeners/ folders).

    The "Details" link column is dropped for HTML (present in the PDF
    because a screener's table and its write-ups live on separate pages
    there) — here the write-up cards render directly under their section's
    table on the same scrollable page, so no jump is needed.

    Args/Returns: same as run_screener_reports(), minus copy_dir (this is an
    intermediate/exploratory output, not part of the Reports/Screeners/
    save-order contract).
    """
    from html_brand_utils import render_page, render_table, render_writeup, render_footnotes, slugify

    writeups = writeups or {}
    footnotes = footnotes or {}
    output_dir = output_dir or DEFAULT_HTML_OUTPUT_DIR

    sections = [
        s for s in (
            _build_section(k, data_date, writeups, footnotes.get(k))
            for k in _SECTION_ORDER
        )
        if s is not None
    ]
    if not sections:
        raise RuntimeError(f"run_screener_reports_html: no screener CSVs found for {data_date}")

    nav_items = [
        (s.get('nav_label', s['section_label']), slugify(s['section_label']))
        for s in sections
    ]
    total_tickers = sum(len(s['table_rows']) for s in sections)

    parts = []
    for s in sections:
        anchor = slugify(s['section_label'])
        # Drop the trailing "Details" column/cell — see docstring above.
        table_html = render_table(s['columns'][:-1], [row[:-1] for row in s['table_rows']])
        writeups_html = "".join(
            render_writeup(w['ticker'], w['company'], w['catalyst'], w['deep_dive'], w['recommendation'])
            for w in s['writeups']
        )
        fn_html = render_footnotes(s.get('footnotes', []))
        parts.append(
            f'<section id="{anchor}">'
            f'<h2>{_xml_escape(s["title"])} '
            f'<span style="font-weight:normal;color:#8FA6B8;font-size:13px;">'
            f'({len(s["table_rows"])} tickers)</span></h2>'
            f'<div class="criteria">{_xml_escape(s["criteria"])}</div>'
            f'{table_html}{writeups_html}{fn_html}'
            f'</section>'
        )

    html = render_page(
        doc_title="Daily Screener Report",
        subtitle=(f"Momentum, ATR, MA &amp; IV Screens  |  {data_date}  |  "
                  f"{len(sections)} active sections, {total_tickers} tickers"),
        nav_items=nav_items,
        body_html="".join(parts),
        footer_text="Daily Screener Report — Internal Use Only. Not investment advice. "
                    "All recommendations reflect the analyst's view at time of writing.",
    )

    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, f"{data_date}_screener_report.html")
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML report generated: {output_path}")
    return output_path


# ── CLI Entry Point ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Generate the single combined screener PDF from daily screener CSV data."
    )
    parser.add_argument(
        "--date", required=True,
        help="Data date in YYYY-MM-DD format (e.g. 2026-07-11), matching the "
             "screener output filenames under 02. Outputs/A. Screeners/."
    )
    parser.add_argument(
        "--output-dir", default=None,
        help="Optional override for the Reports save directory."
    )
    args = parser.parse_args()

    # writeups is analyst-authored — populate via import when calling from
    # Python (see module docstring), or extend CLI args here.
    path = run_screener_reports(
        data_date=args.date,
        output_dir=args.output_dir,
    )
    print(f"screener_report: {path}")
