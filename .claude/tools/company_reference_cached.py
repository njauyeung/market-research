"""Cache-only version of company_reference.py — no live yfinance calls."""
import pandas as pd
from pathlib import Path

CACHE_PATH = Path(__file__).resolve().parent / "company_reference_cache.csv"

_EMPTY_COLS = ["company_name", "sector", "industry", "quote_type"]

def _load_cache():
    if CACHE_PATH.exists():
        df = pd.read_csv(CACHE_PATH, dtype=str, keep_default_na=False).set_index("ticker")
        for col in _EMPTY_COLS:
            if col not in df.columns:
                df[col] = ""
        return df[_EMPTY_COLS]
    return pd.DataFrame(columns=_EMPTY_COLS).rename_axis("ticker")

def get_company_reference(tickers, pause_seconds=0.3, refresh=False):
    cache = _load_cache()
    missing = [t for t in tickers if t not in cache.index]
    if missing:
        # Add empty rows for missing tickers - no live fetch
        empty = pd.DataFrame(
            [{"company_name": "", "sector": "", "industry": "", "quote_type": "EQUITY"} for _ in missing],
            index=pd.Index(missing, name="ticker")
        )[_EMPTY_COLS]
        cache = pd.concat([cache, empty])
    result = cache.reindex(tickers)
    result.index.name = "ticker"
    return result[_EMPTY_COLS]
