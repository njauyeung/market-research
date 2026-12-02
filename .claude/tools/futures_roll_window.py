"""
futures_roll_window.py — maintains a rolling N-month-forward window of
SPECIFIC DATED futures contracts (e.g. CLQ26.NYM, the August 2026 WTI
contract) for a commodity, distinct from the front-month CONTINUOUS ticker
(CL=F) already in the registry. Lets you see the term structure / calendar
curve on the dashboard, not just the auto-rolling front month.

Scope (extended 2026-07-14, piloted on WTI alone first): every commodity
where a per-contract dated ticker is actually reachable on Yahoo Finance —
GC/SI/HG/ALI (.CMX), PL/PA/BZ/NG (.NYM), LE/HE/GF (.CME), OJ (.NYB), plus the
original CL (.NYM). Verified NOT reachable via yfinance (tried every plausible
exchange suffix — NYM/CMX/CME/NYB/ICE/CBT and a few long-shot alternates —
across 15 months forward, zero hits): CT (cotton), KC (coffee), CC (cocoa),
LBR (lumber). Those four stay on their existing continuous-only (XX=F) charts
— don't burn more time re-guessing symbols for them without new evidence.

Front-month/window detection is PROBE-BASED, not calendar-math, and does NOT
assume every calendar month has a contract: it walks forward from the current
month probing each candidate ticker for live data, and simply SKIPS any month
that comes back empty — this is what makes it correct for both all-months
commodities (WTI, nat gas) and irregular-cycle ones (metals often trade a
subset of months; livestock/softs vary by contract) without hardcoding a
listed-months calendar per commodity. The exact exchange expiry rule (e.g.
NYMEX WTI terminates ~3 business days before the 25th of the month before
delivery) is deliberately NOT hardcoded either — probing self-corrects around
holidays/early closes/contract-spec changes. Confirmed empirically 2026-07-14:
CLN26 (July delivery, the literal current calendar month) had already
expired/404'd while CLQ26 (August) was live — the front month running "right
now" is never reliably the current calendar month.

Rolled-off (expired) contracts are NOT actively pruned from the registry —
Yahoo simply stops returning new rows for them, so the normal daily
update_series call for that ticker becomes a cheap no-op ("no new rows").
That IS the "rolls off" behavior — no deletion logic needed.

Usage (standalone):
    python3 .claude/tools/futures_roll_window.py --root CL --exchange NYM             # dry-run
    python3 .claude/tools/futures_roll_window.py --root CL --exchange NYM --apply      # seed + backfill

Usage (wired into the daily pipeline, e.g. a0_data_update.py):
    from futures_roll_window import ensure_roll_window, ROLL_WINDOW_ROOTS
    for root, exchange in ROLL_WINDOW_ROOTS:
        ensure_roll_window(root=root, exchange=exchange, months_forward=6, apply=True)
"""
from __future__ import annotations
import argparse
import datetime as dt
import sys
from pathlib import Path

import yfinance as yf

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / '03. Automation'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from a1_backtest_data import (           # noqa: E402
    JSONIOManager, APIKeyManager, YahooFinanceTickers,
    DataStorage, DataLoader, DataUpdateManager, MetadataStorage,
    yfinance_api_keys,
)
import registry_tools as rt              # noqa: E402

_MONTH_CODES = "FGHJKMNQUVXZ"   # Jan..Dec, NYMEX/CME standard

BARS_DIR = WORKSPACE / '02. Inputs' / 'A. Bars' / '18. 1-Day Bars'
REGISTRY_PATH = WORKSPACE / '02. Inputs' / '0. Metadata' / 'series_registry.json'
BACKFILL_START = '1990-01-01'   # sentinel; yfinance clips to each contract's real inception

# (root, Yahoo exchange suffix) — every commodity confirmed to have reachable
# dated contracts on Yahoo as of 2026-07-14. Verify a new root the same way
# (probe several exchange suffixes across ~15 months forward) before adding
# it here — CT/KC/CC/LBR were checked and found NOT reachable, see docstring.
ROLL_WINDOW_ROOTS = [
    ('CL', 'NYM'),   # WTI Crude
    ('GC', 'CMX'),   # Gold
    ('SI', 'CMX'),   # Silver
    ('PL', 'NYM'),   # Platinum
    ('PA', 'NYM'),   # Palladium
    ('HG', 'CMX'),   # Copper
    ('ALI', 'CMX'),  # Aluminum
    ('BZ', 'NYM'),   # Brent Crude
    ('NG', 'NYM'),   # Natural Gas
    ('LE', 'CME'),   # Live Cattle
    ('HE', 'CME'),   # Lean Hogs
    ('GF', 'CME'),   # Feeder Cattle
    ('OJ', 'NYB'),   # Orange Juice
    ('RB', 'NYM'),   # RBOB Gasoline (crack spread leg)
    ('HO', 'NYM'),   # Heating Oil (crack spread leg)
]


def contract_ticker(root: str, exchange: str, year: int, month: int) -> str:
    return f"{root}{_MONTH_CODES[month - 1]}{str(year)[2:]}.{exchange}"


def _probe_has_recent_data(ticker: str, within_days: int = 10) -> bool:
    """True if the ticker has a trade within the last `within_days` — used to
    detect whether a candidate contract is currently live vs. already expired
    (Yahoo 404s or returns an empty frame for expired dated contracts)."""
    try:
        d = yf.Ticker(ticker).history(period="10d", auto_adjust=False)
    except Exception:
        return False
    if d.empty:
        return False
    last = d.index.max()
    if getattr(last, "tzinfo", None) is not None:
        last = last.tz_localize(None)
    return (dt.datetime.now() - last).days <= within_days


def roll_window_tickers(root: str, exchange: str, *, months_forward: int = 6,
                        max_probe: int = 24) -> list[str]:
    """Walks forward from the current calendar month, probing each candidate
    contract for live data and SKIPPING any month with no listed contract —
    collects the first `months_forward` months that actually trade. Works for
    both all-months commodities (WTI) and irregular-cycle ones (metals/ags)
    without a hardcoded per-commodity contract-month calendar. Raises if fewer
    than `months_forward` live contracts are found within `max_probe` months
    (almost always means the root/exchange combination is wrong, not that the
    commodity is just thinly listed)."""
    today = dt.date.today()
    y, m = today.year, today.month
    found = []
    for i in range(max_probe):
        yy = y + (m - 1 + i) // 12
        mm = ((m - 1 + i) % 12) + 1
        t = contract_ticker(root, exchange, yy, mm)
        if _probe_has_recent_data(t):
            found.append(t)
            if len(found) >= months_forward:
                return found
    raise RuntimeError(
        f"roll_window_tickers: only found {len(found)}/{months_forward} live contracts "
        f"for {root}.{exchange} within {max_probe} months of {today} — check the "
        f"root/exchange are correct (see ROLL_WINDOW_ROOTS)."
    )


def _build_manager() -> DataUpdateManager:
    json_io = JSONIOManager()
    key_mgr = APIKeyManager(
        json_io_manager=json_io, service='yahoo',
        key_ids=yfinance_api_keys, daily_limit=100000, minute_limit=100,
    )
    yahoo_api = YahooFinanceTickers(api_key_manager=key_mgr)
    metadata = MetadataStorage(json_io_manager=json_io, path=REGISTRY_PATH)
    storage = DataStorage(base_path=BARS_DIR, metadata_storage=metadata)
    loader = DataLoader(yahoo_api=yahoo_api, storage=storage, pause_seconds=2)
    return DataUpdateManager(loader=loader, storage=storage, metadata=metadata)


def ensure_roll_window(root: str, exchange: str, *, months_forward: int = 6,
                       apply: bool = False) -> list[str]:
    """Idempotent, SEED-ONLY (no price pull here by design — see below).
    Computes today's N-month forward contract strip and, if apply=True,
    writes a registry entry for any contract not already tracked.
    apply=False is a true no-write preview (unlike bootstrap_cftc.py /
    bootstrap_commodities.py's "dry-run", which still seeds — that pattern
    bit us once already: a same-day "dry run" here silently wrote 6 registry
    entries with no backfill, and the follow-up --apply run then treated them
    as already-tracked and skipped their backfill entirely. Fixed 2026-07-14
    by making apply the single gate for every write, matching
    registry_tools.py's own CLI convention.)

    Deliberately does NOT pull price data itself. When wired into
    a0_data_update.py, call this BEFORE `metadata_data = metadata.json_io_manager
    .get_all(...)` is loaded — any newly-seeded entry is then just a normal
    yahoo_price_* registry row, and the SAME per-series loop that updates
    every other yahoo price series picks it up and pulls it in that same run.
    That is what keeps the whole strip fresh daily, not this function.

    For standalone/CLI use (seeing real data immediately instead of waiting
    for tomorrow's scheduled run), main() below does its own explicit
    backfill pass over the newly-seeded tickers after calling this.

    Returns the list of newly-seeded tickers (empty if the window hasn't
    moved since the last run, or if apply=False)."""
    tickers = roll_window_tickers(root, exchange, months_forward=months_forward)
    reg = rt.load_registry(REGISTRY_PATH)
    new_tickers = [t for t in tickers if f'yahoo_price_{t}' not in reg]
    if not apply:
        return new_tickers   # preview only — no writes, regardless of new_tickers
    if not new_tickers:
        return []

    for t in new_tickers:
        uid = f'yahoo_price_{t}'
        payload = {
            'series_id': t, 'source': 'yahoo', 'type': 'price', 'frequency': 'daily',
            'storage_path': str(BARS_DIR / f'{t}.csv'),
            'last_observation_date': BACKFILL_START,
            'futures_root': root, 'futures_exchange': exchange,   # routing metadata for the dashboard curve chart
        }
        rt.seed_entry(reg, uid, payload)
    rt.save_registry(reg, REGISTRY_PATH)
    return new_tickers


def backfill_tickers(tickers: list[str]) -> None:
    """Explicit, separate backfill pass through the real Yahoo pipeline —
    only for standalone/CLI use right after ensure_roll_window(apply=True);
    the daily-wired call relies on the main per-series loop instead (see
    ensure_roll_window's docstring)."""
    mgr = _build_manager()
    for t in tickers:
        df = mgr.update_series(series_id=t, source='yahoo', frequency='daily',
                               start_date=BACKFILL_START, api_write=True)
        rows = 0 if df is None else len(df)
        span = f'{df.index.min().date()} -> {df.index.max().date()}' if df is not None and len(df) else ''
        print(f'  {t:<14} rows={rows:<6} {span}')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', default='CL', help='Futures root symbol (default: CL, WTI)')
    ap.add_argument('--exchange', default='NYM', help='Yahoo exchange suffix (default: NYM, NYMEX)')
    ap.add_argument('--months-forward', type=int, default=6)
    ap.add_argument('--apply', action='store_true', help='seed + backfill; omit for dry-run')
    args = ap.parse_args()

    tickers = roll_window_tickers(args.root, args.exchange, months_forward=args.months_forward)
    print(f"[window] {args.root}.{args.exchange} front-month strip: {', '.join(tickers)}")

    new_tickers = ensure_roll_window(args.root, args.exchange,
                                     months_forward=args.months_forward, apply=args.apply)
    if not args.apply:
        if new_tickers:
            print(f"[preview] would seed: {', '.join(new_tickers)} (re-run with --apply)")
        else:
            print("[preview] window unchanged since last run — nothing to seed")
        return
    if not new_tickers:
        print("[ensure] no new contracts to seed — window unchanged since last run")
        return
    print(f"[ensure] seeded: {', '.join(new_tickers)}")
    print("[backfill] pulling initial history for newly-seeded contracts ...")
    backfill_tickers(new_tickers)


if __name__ == '__main__':
    main()
