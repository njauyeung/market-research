"""
company_reference.py
Cached ticker -> {company_name, sector, industry} lookup used to label screener
rows without doing per-ticker research. Backed by yfinance .info, persisted to a
local CSV cache so each ticker is only ever fetched once across all future runs.

DO NOT hand-write placeholder cache rows (e.g. company_name=ticker) to dodge a
slow or timing-out batch of live yfinance calls. That is exactly what silently
poisoned 51% of this cache by 2026-07-14 (a prior scheduled run wrote
ticker-as-name rows for 900+ tickers "to prevent yfinance re-fetch timeouts in
sandbox") — every one of those rows then rendered as a broken Company cell in
every report that ticker appeared in, with no error anywhere to catch it. If a
batch is genuinely too slow to complete inline, that's a reason to run it in
the background or split it across calls, never a reason to fabricate results.

Usage:
    from company_reference import get_company_reference

    ref = get_company_reference(["AAPL", "MSFT", "GC=F"])
    # -> DataFrame indexed by ticker with columns: company_name, sector, industry
    ref.loc["AAPL", "sector"]  # "Technology"
"""

import time
from pathlib import Path

import pandas as pd
import yfinance as yf

CACHE_PATH = Path(__file__).parent / "company_reference_cache.csv"

_EMPTY_COLS = ["company_name", "sector", "industry", "quote_type"]

# quoteTypes yfinance returns for which a blank sector/industry is expected and
# final (no GICS classification applies) — not a failed lookup.
_NON_EQUITY_QUOTE_TYPES = {"ETF", "MUTUALFUND", "INDEX", "CURRENCY", "FUTURE", "CRYPTOCURRENCY"}


def _load_cache() -> pd.DataFrame:
    if CACHE_PATH.exists():
        df = pd.read_csv(CACHE_PATH, dtype=str, keep_default_na=False).set_index("ticker")
        for col in _EMPTY_COLS:
            if col not in df.columns:
                df[col] = ""
        return df[_EMPTY_COLS]
    return pd.DataFrame(columns=_EMPTY_COLS).rename_axis("ticker")


def _save_cache(df: pd.DataFrame):
    df.to_csv(CACHE_PATH)


def _looks_unresolved(ticker: str, row: dict) -> bool:
    """
    True if `row` (company_name/sector/industry/quote_type) looks like a failed
    lookup rather than real data, so it should be retried instead of trusted.

    Two failure signatures observed in production (2026-07-14: 51% of the cache
    poisoned this way after a run that hit yfinance rate-limiting mid-batch):
      1. company_name blank — the original, already-handled case.
      2. company_name == ticker with blank sector — yfinance's "stub" response
         when .info can't fully resolve (shortName falls back to the raw
         symbol). A real company's long/short name essentially never equals
         its bare ticker symbol, so this is a reliable tell, not a coincidence.
    A blank sector alone is only a failure signal for what looks like an
    equity — ETFs/FX/futures/crypto genuinely have no GICS sector.
    """
    name = (row.get("company_name") or "").strip()
    if not name:
        return True
    if name.upper() == ticker.strip().upper():
        return True
    sector = (row.get("sector") or "").strip()
    quote_type = (row.get("quote_type") or "").strip().upper()
    if not sector and quote_type not in _NON_EQUITY_QUOTE_TYPES:
        return True
    return False


def _fetch_one(ticker: str, retries: int = 2, backoff: float = 1.5) -> dict:
    """Fetch one ticker, retrying past yfinance's transient rate-limit "stub"
    responses (info present but not actually resolved) instead of caching them
    as final on the first pass."""
    result = {"company_name": "", "sector": "", "industry": "", "quote_type": ""}
    for attempt in range(retries + 1):
        try:
            info = yf.Ticker(ticker).info
        except Exception:
            info = None

        if info:
            result = {
                "company_name": info.get("longName") or info.get("shortName") or "",
                "sector": info.get("sector") or "",
                "industry": info.get("industry") or "",
                "quote_type": info.get("quoteType") or "",
            }
            if not _looks_unresolved(ticker, result):
                return result

        if attempt < retries:
            time.sleep(backoff)

    return result


def get_company_reference(
    tickers: list[str],
    pause_seconds: float = 0.3,
    refresh: bool = False,
) -> pd.DataFrame:
    """
    Return company_name/sector/industry for each ticker, fetching only what's
    missing from the local cache (or all of them if refresh=True).

    [Parameters]
    - tickers: list of ticker symbols to resolve
    - pause_seconds: delay between live yfinance calls (be polite to the API)
    - refresh: if True, ignore cache and re-fetch every ticker passed in

    [Returns]
    - pd.DataFrame indexed by ticker, columns: company_name, sector, industry.
      Non-equity tickers (FX pairs, futures) and delisted/unresolvable tickers
      come back with empty strings rather than raising.

    A cached row that looks unresolved (see `_looks_unresolved`: blank name,
    or company_name that fell back to the raw ticker with a blank sector) is
    treated as a failed lookup — not a confirmed non-equity ticker, since
    ETFs/FX/futures still resolve a real name, just blank sector/industry —
    and is retried on every call until it resolves. This self-heals cache
    entries poisoned by a transient yfinance failure (e.g. rate-limiting
    mid-batch) instead of caching that failure forever.
    """
    tickers = list(dict.fromkeys(tickers))  # de-dup, preserve order
    cache = _load_cache()

    missing = tickers if refresh else [
        t for t in tickers
        if t not in cache.index or _looks_unresolved(t, cache.loc[t].to_dict())
    ]

    if missing:
        rows = {}
        for i, t in enumerate(missing):
            rows[t] = _fetch_one(t)
            if i < len(missing) - 1:
                time.sleep(pause_seconds)

        new_df = pd.DataFrame.from_dict(rows, orient="index")
        new_df = new_df.reindex(columns=_EMPTY_COLS).rename_axis("ticker")

        cache = pd.concat([cache, new_df])
        cache = cache[~cache.index.duplicated(keep="last")]
        _save_cache(cache)

    return cache.reindex(tickers).fillna("")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Look up company name/sector/industry for tickers.")
    parser.add_argument("tickers", nargs="+", help="Ticker symbols")
    parser.add_argument("--refresh", action="store_true", help="Bypass cache and re-fetch")
    args = parser.parse_args()

    result = get_company_reference(args.tickers, refresh=args.refresh)
    print(result.to_string())
