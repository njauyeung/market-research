"""
a0_metadata_builder.py
======================
Bootstrap / rebuild the series_registry.json metadata file by scanning all
data directories on disk.  Run this standalone whenever the metadata file is
lost, corrupted, or out-of-sync with what is actually stored on disk.

    python a0_metadata_builder.py               # full rebuild from scratch
    python a0_metadata_builder.py --merge       # merge with existing registry
                                                #   (preserves last_error /
                                                #    last_updated from old entries)
    python a0_metadata_builder.py --dry-run     # print summary, write nothing

The script infers source / type / frequency from the directory path and uses
inputs.xlsx economic_mapping to disambiguate FRED vs BLS for the B. Economic
Data folder.  For series absent from the mapping it defaults to source=fred.
"""

import argparse
import json
import warnings
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

# ── Paths ──────────────────────────────────────────────────────────────────
ROOT          = Path(__file__).parent.parent
METADATA_DIR  = ROOT / '02. Inputs' / '0. Metadata'
REGISTRY_PATH = METADATA_DIR / 'series_registry.json'
INPUTS_PATH   = ROOT / '02. Inputs' / 'inputs.xlsx'

# ── Bar directory name → frequency string ─────────────────────────────────
BAR_FREQ = {
    '00. 1-Second Bars':  '1sec',
    '01. 5-Second Bars':  '5sec',
    '02. 10-Second Bars': '10sec',
    '03. 15-Second Bars': '15sec',
    '04. 30-Second Bars': '30sec',
    '05. 1-Minute Bars':  '1min',
    '06. 2-Minute Bars':  '2min',
    '07. 3-Minute Bars':  '3min',
    '08. 5-Minute Bars':  '5min',
    '09. 10-Minute Bars': '10min',
    '10. 15-Minute Bars': '15min',
    '11. 20-Minute Bars': '20min',
    '12. 30-Minute Bars': '30min',
    '13. 1-Hour Bars':    '1h',
    '14. 2-Hour Bars':    '2h',
    '15. 3-Hour Bars':    '3h',
    '16. 4-Hour Bars':    '4h',
    '17. 8-Hour Bars':    '8h',
    '18. 1-Day Bars':     'daily',
    '19. 1-Week Bars':    'weekly',
    '20. 1-Month Bars':   'monthly',
}

# ── Infer frequency from the median gap between dates in a DataFrame ───────
def _infer_frequency(df: pd.DataFrame, date_col: str | None = None) -> str:
    """Infer a human-readable frequency from the gaps between dates."""
    try:
        if date_col and date_col in df.columns:
            dates = pd.to_datetime(df[date_col], errors='coerce').dropna().sort_values()
        elif df.index.dtype == 'datetime64[ns]' or hasattr(df.index, 'to_pydatetime'):
            dates = df.index.sort_values()
        else:
            return 'unknown'

        if len(dates) < 2:
            return 'unknown'

        median_gap = (dates.diff().dropna().median()).days

        if median_gap <= 0.01:   return 'tick'
        if median_gap < 0.05:    return '1sec'
        if median_gap < 0.5:     return 'intraday'
        if median_gap <= 2:      return 'daily'
        if median_gap <= 8:      return 'weekly'
        if median_gap <= 35:     return 'monthly'
        if median_gap <= 100:    return 'quarterly'
        return 'annual'
    except Exception:
        return 'unknown'


# ── Read a CSV safely and extract date range + row count ──────────────────
def _read_csv_stats(
    csv_path: Path,
    date_col: str = 'date'
) -> tuple[str | None, str | None, int, str]:
    """
    Returns (first_date, last_date, row_count, frequency) for a CSV file.
    first_date / last_date are ISO 'YYYY-MM-DD' strings or None.
    """
    try:
        df = pd.read_csv(csv_path, low_memory=False)
    except Exception as e:
        return None, None, 0, 'unknown'

    if df.empty:
        return None, None, 0, 'unknown'

    row_count = len(df)

    # Identify the date column: prefer 'date', then 'time', then first column
    col = date_col if date_col in df.columns else (
        'time' if 'time' in df.columns else df.columns[0]
    )

    try:
        dates = pd.to_datetime(df[col], errors='coerce').dropna().sort_values()
    except Exception:
        return None, None, row_count, 'unknown'

    if dates.empty:
        return None, None, row_count, 'unknown'

    first = dates.iloc[0].strftime('%Y-%m-%d')
    last  = dates.iloc[-1].strftime('%Y-%m-%d')
    freq  = _infer_frequency(df, col)

    return first, last, row_count, freq


# ── Build uid in the same format MetadataStorage uses ─────────────────────
def _uid(source: str, data_type: str, series_id: str) -> str:
    """
    Reproduces the uid key format used by MetadataStorage.update_metadata:
        {source}_{type}_{series_id}
    """
    return f'{source}_{data_type}_{series_id}'


# ── Load economic_mapping from inputs.xlsx for source inference ───────────
def _load_econ_source_map() -> dict[str, str]:
    """
    Returns {series_id: source} from the economic_mapping sheet.
    Covers the FRED / BLS / BOC disambiguation for B. Economic Data.
    Falls back to empty dict if inputs.xlsx is unavailable.
    """
    if not INPUTS_PATH.exists():
        print(f'[WARN] inputs.xlsx not found at {INPUTS_PATH} — all economic series will default to source=fred')
        return {}
    try:
        warnings.filterwarnings('ignore', category=UserWarning, module='openpyxl')
        df = pd.read_excel(INPUTS_PATH, sheet_name='economic_mapping')
        if 'series_id' in df.columns and 'source' in df.columns:
            return dict(zip(df['series_id'].astype(str), df['source'].astype(str)))
    except Exception as e:
        print(f'[WARN] Could not read economic_mapping from inputs.xlsx: {e}')
    return {}


# ── Scanner functions — one per directory type ────────────────────────────

def scan_bars(base: Path) -> list[dict]:
    """
    Scans A. Bars subdirectories. Each named subdir maps to a known frequency.
    Series ID is the CSV stem (ticker name).  Source=yahoo, type=price.
    """
    entries = []
    for subdir in sorted(base.iterdir()):
        if not subdir.is_dir():
            continue
        freq = BAR_FREQ.get(subdir.name)
        if freq is None:
            continue  # skip directories not in the known frequency map
        for csv_file in sorted(subdir.glob('*.csv')):
            series_id = csv_file.stem
            first, last, rows, inferred_freq = _read_csv_stats(csv_file, date_col='date')
            # [FREQ] Prefer the directory-derived frequency — it is definitive for
            # price bars.  The inferred value is used only as a fallback.
            entries.append({
                'uid':                    _uid('yahoo', 'price', series_id),
                'series_id':              series_id,
                'source':                 'yahoo',
                'type':                   'price',
                'frequency':              freq,
                'first_observation_date': first,
                'last_observation_date':  last,
                'last_pull_rows':         rows,
                'storage_path':           str(csv_file),
            })
    return entries


def scan_economic(base: Path, source_map: dict[str, str]) -> list[dict]:
    """
    Scans B. Economic Data flat directory.  Source is looked up in source_map
    (built from inputs.xlsx economic_mapping); defaults to 'fred' if absent.
    Type is always 'economic'.
    """
    entries = []
    for csv_file in sorted(base.glob('*.csv')):
        series_id = csv_file.stem
        source    = source_map.get(series_id, 'fred')
        first, last, rows, freq = _read_csv_stats(csv_file)
        entries.append({
            'uid':                    _uid(source, 'economic', series_id),
            'series_id':              series_id,
            'source':                 source,
            'type':                   'economic',
            'frequency':              freq,
            'first_observation_date': first,
            'last_observation_date':  last,
            'last_pull_rows':         rows,
            'storage_path':           str(csv_file),
        })
    return entries


def scan_fundamentals(base: Path) -> list[dict]:
    """
    Scans C. Fundamentals. Each CSV is per-ticker SEC financial statement data.
    Series ID = ticker (file stem). Source=sec, type=financial.
    Frequency is irregular (quarterly/annual filings) so it is always 'irregular'.
    """
    entries = []
    for csv_file in sorted(base.glob('*.csv')):
        series_id = csv_file.stem
        first, last, rows, _ = _read_csv_stats(csv_file)
        entries.append({
            'uid':                    _uid('sec', 'financial', series_id),
            'series_id':              series_id,
            'source':                 'sec',
            'type':                   'financial',
            'frequency':              'irregular',
            'first_observation_date': first,
            'last_observation_date':  last,
            'last_pull_rows':         rows,
            'storage_path':           str(csv_file),
        })
    return entries


def scan_insiders(base: Path) -> list[dict]:
    """
    Scans C.1 Insiders. Per-ticker SEC Form 4 insider transaction data.
    Source=sec_insider, type=insider.
    """
    entries = []
    for csv_file in sorted(base.glob('*.csv')):
        series_id = csv_file.stem
        first, last, rows, _ = _read_csv_stats(csv_file, date_col='filing_date')
        entries.append({
            'uid':                    _uid('sec_insider', 'insider', series_id),
            'series_id':              series_id,
            'source':                 'sec_insider',
            'type':                   'insider',
            'frequency':              'irregular',
            'first_observation_date': first,
            'last_observation_date':  last,
            'last_pull_rows':         rows,
            'storage_path':           str(csv_file),
        })
    return entries


def scan_alternative(base: Path) -> list[dict]:
    """
    Scans D. Alternative Data. Currently holds the CNBC Fear & Greed index.
    Source=cnbc, type=alternative.
    """
    entries = []
    for csv_file in sorted(base.glob('*.csv')):
        series_id = csv_file.stem
        first, last, rows, freq = _read_csv_stats(csv_file)
        entries.append({
            'uid':                    _uid('cnbc', 'alternative', series_id),
            'series_id':              series_id,
            'source':                 'cnbc',
            'type':                   'alternative',
            'frequency':              freq,
            'first_observation_date': first,
            'last_observation_date':  last,
            'last_pull_rows':         rows,
            'storage_path':           str(csv_file),
        })
    return entries


def scan_polymarket(base: Path) -> list[dict]:
    """
    Scans E. Polymarket. Per-market prediction-market time series.
    Source=polymarket, type=prediction_market.
    """
    entries = []
    for csv_file in sorted(base.glob('*.csv')):
        series_id = csv_file.stem
        first, last, rows, freq = _read_csv_stats(csv_file)
        entries.append({
            'uid':                    _uid('polymarket', 'prediction_market', series_id),
            'series_id':              series_id,
            'source':                 'polymarket',
            'type':                   'prediction_market',
            'frequency':              freq,
            'first_observation_date': first,
            'last_observation_date':  last,
            'last_pull_rows':         rows,
            'storage_path':           str(csv_file),
        })
    return entries


# ── Write helpers ──────────────────────────────────────────────────────────

def _load_existing_registry() -> dict:
    """Load the existing registry, returning {} on any failure."""
    if not REGISTRY_PATH.exists():
        return {}
    try:
        with open(REGISTRY_PATH, encoding='utf-8') as fh:
            return json.load(fh)
    except Exception as e:
        print(f'[WARN] Could not read existing registry: {e} — starting fresh')
        return {}


def _build_registry_entry(scan_entry: dict) -> dict:
    """
    Convert a scan result dict into a full registry entry matching the
    MetadataStorage schema used by update_metadata().
    """
    return {
        'series_id':              scan_entry['series_id'],
        'source':                 scan_entry['source'],
        'type':                   scan_entry['type'],
        'frequency':              scan_entry['frequency'],
        'first_observation_date': scan_entry['first_observation_date'],
        'last_observation_date':  scan_entry['last_observation_date'],
        'last_updated':           datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
        'last_pull_rows':         scan_entry['last_pull_rows'],
        'last_error':             None,
        'storage_path':           scan_entry['storage_path'],
    }


def _merge_entry(new: dict, old: dict) -> dict:
    """
    Merge a freshly scanned entry with the preserved fields from the old entry.
    The file-derived fields (dates, rows, path) always win from the scan.
    Operational history (last_error, last_updated) is kept from the old entry
    so that error context and pull timestamps are not erased on a rebuild.
    """
    merged = new.copy()
    # Preserve operational history from old entry if it has richer data
    if old.get('last_error'):
        merged['last_error'] = old['last_error']
    if old.get('last_updated') and not new.get('last_updated'):
        merged['last_updated'] = old['last_updated']
    return merged


# ── Main ───────────────────────────────────────────────────────────────────

def build_metadata(merge: bool = False, dry_run: bool = False) -> dict:
    """
    Scans all data directories and builds (or rebuilds) series_registry.json.

    [Parameters]
    - merge:   if True, preserve last_error / last_updated from the existing
               registry for entries that already exist.
    - dry_run: if True, print a summary but do not write anything to disk.

    [Returns]
    The newly built registry dict (keyed by uid).
    """
    print('=' * 60)
    print('a0_metadata_builder — Series Registry Builder')
    print('=' * 60)

    existing = _load_existing_registry() if merge else {}
    if merge and existing:
        print(f'Merge mode: loaded {len(existing):,} existing entries')

    econ_source_map = _load_econ_source_map()
    print(f'Economic source map: {len(econ_source_map):,} series from inputs.xlsx')

    all_scan_entries: list[dict] = []

    # ── A. Bars ────────────────────────────────────────────────────────────
    bars_base = ROOT / '02. Inputs' / 'A. Bars'
    if bars_base.exists():
        bar_entries = scan_bars(bars_base)
        print(f'A. Bars:              {len(bar_entries):6,} entries')
        all_scan_entries.extend(bar_entries)
    else:
        print('A. Bars:              folder not found — skipped')

    # ── B. Economic Data ───────────────────────────────────────────────────
    econ_base = ROOT / '02. Inputs' / 'B. Economic Data'
    if econ_base.exists():
        econ_entries = scan_economic(econ_base, econ_source_map)
        print(f'B. Economic Data:     {len(econ_entries):6,} entries')
        all_scan_entries.extend(econ_entries)
    else:
        print('B. Economic Data:     folder not found — skipped')

    # ── C. Fundamentals ────────────────────────────────────────────────────
    fund_base = ROOT / '02. Inputs' / 'C. Fundamentals'
    if fund_base.exists():
        fund_entries = scan_fundamentals(fund_base)
        print(f'C. Fundamentals:      {len(fund_entries):6,} entries')
        all_scan_entries.extend(fund_entries)
    else:
        print('C. Fundamentals:      folder not found — skipped')

    # ── C.1 Insiders ───────────────────────────────────────────────────────
    ins_base = ROOT / '02. Inputs' / 'C.1 Insiders'
    if ins_base.exists():
        ins_entries = scan_insiders(ins_base)
        print(f'C.1 Insiders:         {len(ins_entries):6,} entries')
        all_scan_entries.extend(ins_entries)
    else:
        print('C.1 Insiders:         folder not found — skipped')

    # ── D. Alternative Data ────────────────────────────────────────────────
    alt_base = ROOT / '02. Inputs' / 'D. Alternative Data'
    if alt_base.exists():
        alt_entries = scan_alternative(alt_base)
        print(f'D. Alternative Data:  {len(alt_entries):6,} entries')
        all_scan_entries.extend(alt_entries)
    else:
        print('D. Alternative Data:  folder not found — skipped')

    # ── E. Polymarket ──────────────────────────────────────────────────────
    pm_base = ROOT / '02. Inputs' / 'E. Polymarket'
    if pm_base.exists():
        pm_entries = scan_polymarket(pm_base)
        print(f'E. Polymarket:        {len(pm_entries):6,} entries')
        all_scan_entries.extend(pm_entries)
    else:
        print('E. Polymarket:        folder not found — skipped')

    print('-' * 60)
    print(f'Total scanned:        {len(all_scan_entries):6,} entries')

    # ── Build final registry ───────────────────────────────────────────────
    new_registry: dict = {}
    for scan_entry in all_scan_entries:
        uid   = scan_entry['uid']
        built = _build_registry_entry(scan_entry)
        if merge and uid in existing:
            built = _merge_entry(built, existing[uid])
        new_registry[uid] = built

    # ── Write ──────────────────────────────────────────────────────────────
    if dry_run:
        print('[DRY RUN] No files written.')
    else:
        METADATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(REGISTRY_PATH, 'w', encoding='utf-8') as fh:
            json.dump(new_registry, fh, indent=2, default=str)
        print(f'Written:  {REGISTRY_PATH}')
        print(f'Entries:  {len(new_registry):,}')

    print('=' * 60)
    return new_registry


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='Rebuild series_registry.json from filesystem scan.'
    )
    parser.add_argument(
        '--merge',
        action='store_true',
        help='Merge with existing registry — preserves last_error and last_updated for existing entries.'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Print a summary without writing anything to disk.'
    )
    args = parser.parse_args()
    build_metadata(merge=args.merge, dry_run=args.dry_run)
