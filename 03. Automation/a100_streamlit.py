# [AUTO-LAUNCH] Must be the very first block — before any st.* calls.
# When invoked as `python a100_streamlit.py`, Python executes every top-level
# statement (including st.set_page_config, dashboard.render, etc.) before
# reaching a __main__ guard at the bottom, which crashes the script.
# Placing the guard here intercepts plain-Python invocations immediately and
# relaunches via `streamlit run` before any Streamlit commands execute.
import sys as _sys
if __name__ == '__main__':
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx as _get_ctx
        _in_streamlit = _get_ctx() is not None
    except Exception:
        _in_streamlit = False

    if not _in_streamlit:
        import subprocess as _sp
        import webbrowser as _wb
        import threading as _th
        import time as _t
        from pathlib import Path as _Path

        # [FIX 3] Track whether the server actually responded before opening.
        # Previously _wb.open() was called unconditionally — browser opened even
        # when the server crashed, producing ERR_CONNECTION_REFUSED.
        _server_ready = False

        def _open_browser():
            global _server_ready
            # Poll until the server is ready rather than using a fixed sleep.
            # [FIX] Use 127.0.0.1 explicitly — Windows 11 resolves 'localhost' to ::1
            # (IPv6) but Streamlit binds to 127.0.0.1 (IPv4), causing connection refused.
            import urllib.request
            for _ in range(40):          # extended to 40 s — heavy imports on Windows
                _t.sleep(1)
                try:
                    urllib.request.urlopen('http://127.0.0.1:8501', timeout=1)
                    _server_ready = True
                    break                # server responded — open the tab
                except Exception:
                    continue
            # [FIX 3] Only open browser when server confirmed ready.
            if _server_ready:
                _wb.open('http://127.0.0.1:8501')
            else:
                print(
                    '[streamlit-launcher] Server did not respond within 40 s. '
                    'Check the terminal above for startup errors.',
                    file=_sys.stderr,
                )

        _th.Thread(target=_open_browser, daemon=True).start()

        # [FIX 1] Use sys.executable + '-m streamlit' instead of bare 'streamlit'.
        # 'streamlit' requires the venv Scripts/ folder on the subprocess PATH, which
        # is not guaranteed when launching from an IDE or double-click. sys.executable
        # is always the active interpreter and always finds its own installed packages.
        #
        # [FIX 2] Pass cwd=Path(__file__).parent so the subprocess working directory
        # is 03. Automation/. Without this, 'from a1_backtest_data import ...' raises
        # ModuleNotFoundError when launched from any other directory, Streamlit crashes
        # before binding port 8501, and the browser shows ERR_CONNECTION_REFUSED.
        _result = _sp.run(
            [_sys.executable, '-m', 'streamlit', 'run', __file__] + _sys.argv[1:],
            cwd=str(_Path(__file__).parent),
        )
        _sys.exit(_result.returncode)

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from functools import reduce
from pathlib import Path
import subprocess                   # For running pipeline scripts from Inputs page
import openpyxl                     # For writing back to inputs.xlsx on Save & Apply only
import io                           # For in-memory Excel export in Backtest download
import json                         # For loading series_registry.json metadata
from streamlit_option_menu import option_menu  # Two-level sidebar navigation

# [IMPORT] Reuse existing classes — no modifications to source files
from a1_backtest_data import get_backtest_config, DataStorage, MetadataStorage, JSONIOManager
from a4_research_visualization import DataVisualization

#######################################################################################
# MODULE-LEVEL CACHE FUNCTIONS
# These live outside the class so @st.cache_data can hash their arguments.
# Streamlit only reruns a cached function when its arguments change or the cache
# is explicitly cleared — NOT on every widget interaction. This means the workbook
# is opened once per session, not once per click.
#######################################################################################

@st.cache_data(show_spinner=False)
def _cached_inputs_wb(path_str: str) -> dict:
    '''
    [Cache] Reads inputs.xlsx and returns serializable dicts for the Inputs page
    and Backtest parameters panel. Cached indefinitely — cleared explicitly after
    Save & Apply so the fresh workbook state is reloaded on the next render.

    [Returns]
    dict with keys:
      input_rows  : list[dict]  — {option, selection, description} one per inputs row
      option_lists: dict        — {column_header: [values]} from options sheet
      all_symbols : list[str]   — ticker list from symbols sheet
    '''
    import warnings
    warnings.filterwarnings('ignore', category=UserWarning, module='openpyxl')

    wb = openpyxl.load_workbook(path_str, data_only=True)

    # inputs sheet → list of {option, selection, description}
    input_rows = [
        {'option': r[0], 'selection': r[1], 'description': r[2] if len(r) > 2 else ''}
        for r in wb['inputs'].iter_rows(min_row=2, values_only=True)
        if r[0] is not None
    ]

    # options sheet → {header: [values]}
    ws_opt = wb['options']
    opt_hdrs = [c.value for c in ws_opt[1]]
    option_lists = {h: [] for h in opt_hdrs if h}
    for row in ws_opt.iter_rows(min_row=2, values_only=True):
        for idx, val in enumerate(row):
            if val is not None and idx < len(opt_hdrs) and opt_hdrs[idx]:
                option_lists[opt_hdrs[idx]].append(val)

    # symbols sheet → [ticker, ...]
    all_symbols = [
        r[0] for r in wb['symbols'].iter_rows(min_row=2, values_only=True)
        if r[0] is not None
    ]

    # [SERIES EDITOR] symbols — full headers and rows for the Data Series editor
    ws_sym = wb['symbols']
    sym_headers = [c.value for c in ws_sym[1] if c.value is not None]
    symbols_rows = [
        dict(zip(sym_headers, row[:len(sym_headers)]))
        for row in ws_sym.iter_rows(min_row=2, values_only=True)
        if row and row[0] is not None
    ]

    # [SERIES EDITOR] economic_series — current active pull list (all columns)
    ws_eco_s = wb['economic_series']
    eco_series_headers = [c.value for c in ws_eco_s[1] if c.value is not None]
    eco_series_rows = [
        dict(zip(eco_series_headers, row[:len(eco_series_headers)]))
        for row in ws_eco_s.iter_rows(min_row=2, values_only=True)
        if row and row[0] is not None
    ]

    # [SERIES EDITOR] alternative_series — current active pull list (all columns)
    ws_alt_s = wb['alternative_series']
    alt_series_headers = [c.value for c in ws_alt_s[1] if c.value is not None]
    alt_series_rows = [
        dict(zip(alt_series_headers, row[:len(alt_series_headers)]))
        for row in ws_alt_s.iter_rows(min_row=2, values_only=True)
        if row and row[0] is not None
    ]

    wb.close()
    return {
        'input_rows':         input_rows,
        'option_lists':       option_lists,
        'all_symbols':        all_symbols,
        'symbols_rows':       symbols_rows,
        'sym_headers':        sym_headers,
        'eco_series_rows':    eco_series_rows,
        'eco_series_headers': eco_series_headers,
        'alt_series_rows':    alt_series_rows,
        'alt_series_headers': alt_series_headers,
    }


@st.cache_data(show_spinner=False)
def _cached_catalog_data(path_str: str) -> dict:
    '''
    [Cache] Reads all mapping sheets from inputs.xlsx for the Data Catalog.
    Cached indefinitely — shares the same invalidation as _cached_inputs_wb
    (cleared after Save & Apply).

    [Returns]
    dict with keys:
      fred_rows  : list[dict]  — economic_mapping rows where source=fred
      bls_rows   : list[dict]  — economic_mapping rows where source=bls
      alt_rows   : list[dict]  — alternative_mapping rows
      sym_rows   : list[dict]  — symbols sheet rows {ticker}
      usda_rows  : list[dict]  — economic_mapping rows where source=usda
    '''
    import warnings
    warnings.filterwarnings('ignore', category=UserWarning, module='openpyxl')

    wb = openpyxl.load_workbook(path_str, data_only=True)

    eco_cols = ['series_id', 'series_name', 'units', 'frequency',
                'series_type', 'series_sub_type', 'source', 'uid']

    def _sheet_to_rows(ws, cols):
        result = []
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not any(row):
                continue
            entry = {c: (row[i] if i < len(row) else None) for i, c in enumerate(cols)}
            if entry.get(cols[0]):
                result.append(entry)
        return result

    eco_rows  = _sheet_to_rows(wb['economic_mapping'], eco_cols)
    alt_rows  = _sheet_to_rows(wb['alternative_mapping'], eco_cols)
    sym_rows  = [{'ticker': r[0]} for r in wb['symbols'].iter_rows(min_row=2, values_only=True)
                 if r and r[0]]

    usda_rows = [r for r in eco_rows if r.get('source') == 'usda']

    # [USA SPENDING] usa_spending_series sheet uses different columns
    usas_cols = ['series_id', 'series_name', 'description',
                 'spending_group', 'award_type_codes', 'agency_name',
                 'value_field', 'frequency', 'source']
    usa_spending_rows = (
        _sheet_to_rows(wb['usa_spending_series'], usas_cols)
        if 'usa_spending_series' in wb.sheetnames else []
    )

    wb.close()

    return {
        'fred_rows':         [r for r in eco_rows if r.get('source') == 'fred'],
        'bls_rows':          [r for r in eco_rows if r.get('source') == 'bls'],
        'alt_rows':          alt_rows,
        'sym_rows':          sym_rows,
        'usda_rows':         usda_rows,
        'all_eco_rows':      eco_rows,           # [SERIES EDITOR] full catalog across all sources
        'usa_spending_rows': usa_spending_rows,  # [USA SPENDING] endpoint mapping catalog
    }


@st.cache_data(show_spinner=False)
def _cached_series_df(csv_path_str: str) -> pd.DataFrame | None:
    '''
    [Cache] Reads one series CSV from disk and returns a date-indexed DataFrame.
    Cached per file path — only re-read when the path changes or cache is cleared.
    Cleared by calling _cached_series_df.clear() after a data pull completes.

    [Returns]
    pd.DataFrame with DatetimeIndex, or None if file not found / unreadable.
    '''
    path = Path(csv_path_str)
    if not path.exists():
        return None
    try:
        df = pd.read_csv(path, index_col=0, parse_dates=True)
        df.index = pd.to_datetime(df.index, errors='coerce')
        df = df[df.index.notna()].sort_index()
        return df if not df.empty else None
    except Exception:
        return None

@st.cache_data(show_spinner=False)
def _cached_metadata_registry(path_str: str) -> dict:
    '''
    [Cache] Loads the series_registry.json and returns a dict keyed by uid.
    This is the authoritative record of every CSV file that has ever been written
    by the data pipeline — more comprehensive than inputs.xlsx mapping sheets,
    which only list series in the current pull scope.

    Cached indefinitely per path. Cleared by calling _cached_metadata_registry.clear()
    after a data pull completes (same lifecycle as _cached_series_df).

    [Returns]
    dict keyed by uid (e.g. "fred_economic_GDP"):
      series_id            : str
      source               : str  — fred | bls | yahoo | sec | sec_insider | cnbc | polymarket
      type                 : str  — economic | price | financial | insider | alternative | prediction_market
      frequency            : str
      first_observation_date: str | None
      last_observation_date : str | None
      last_updated         : str | None
      last_pull_rows       : int
      last_error           : str | None
      storage_path         : str
    '''
    path = Path(path_str)
    if not path.exists():
        return {}
    try:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except Exception:
        return {}


@st.cache_data(show_spinner=False, ttl=300)
def _cached_live_mapping(registry_path_str: str, mapping_path_str: str) -> dict:
    '''
    [Cache] Live merge of series_registry.json (authoritative) + mapping.json (manual edits).
    TTL=300s — new registry entries appear within 5 minutes of a data pull without needing
    a manual "Update Mapping" click.

    Build logic:
      1. Seed from series_registry.json — source/type/dates/paths are always registry-authoritative.
      2. Overlay human-readable fields from mapping.json — series_name, units, series_type,
         series_sub_type are preserved from prior manual edits so they survive registry rebuilds.
      3. Fall back to series_id as series_name when no name is found in mapping.json.

    [Returns]
    dict keyed by series_id:
      series_id, uid, series_name, source, type, frequency, units,
      series_type, series_sub_type,
      first_observation_date, last_observation_date,
      last_updated, last_pull_rows, storage_path
    '''
    _registry_path = Path(registry_path_str)
    _mapping_path  = Path(mapping_path_str)

    # Load series_registry.json (authoritative for pipeline metadata)
    _registry: dict = {}
    if _registry_path.exists():
        try:
            with open(_registry_path, encoding='utf-8') as _fh:
                _registry = json.load(_fh)
        except Exception:
            pass

    # Extract manual overrides from mapping.json (series_name, units, etc.)
    _manual: dict[str, dict] = {}
    _editable = ('series_name', 'units', 'series_type', 'series_sub_type')
    if _mapping_path.exists():
        try:
            with open(_mapping_path, encoding='utf-8') as _fh:
                _existing = json.load(_fh)
            for _sid, _entry in _existing.items():
                _overrides = {k: v for k, v in _entry.items() if k in _editable and v}
                if _overrides:
                    _manual[_sid] = _overrides
        except Exception:
            pass

    _merged: dict[str, dict] = {}
    for _uid, _entry in _registry.items():
        _sid = _entry.get('series_id', _uid)
        _rec = {
            'series_id':              _sid,
            'uid':                    _uid,
            'series_name':            _sid,       # default; overridden below if mapping has a name
            'source':                 _entry.get('source', ''),
            'type':                   _entry.get('type', ''),
            'frequency':              _entry.get('frequency', ''),
            'units':                  '',
            'series_type':            _entry.get('type', ''),
            'series_sub_type':        '',
            'first_observation_date': _entry.get('first_observation_date'),
            'last_observation_date':  _entry.get('last_observation_date'),
            'last_updated':           _entry.get('last_updated'),
            'last_pull_rows':         _entry.get('last_pull_rows', 0),
            'storage_path':           _entry.get('storage_path', ''),
        }
        if _sid in _manual:
            _rec.update(_manual[_sid])
        _merged[_sid] = _rec

    return _merged


# [Purpose]
# Streamlit dashboard that mirrors the visualization control center in a10_backtest_research.py.
# All data is loaded from existing CSVs on disk (no API calls). Visualization logic delegates
# to the existing DataVisualization class from a4_research_visualization.py.
#
# [Architecture]
# - StreamlitResearchDashboard: NEW class that orchestrates data loading + chart rendering
# - DataVisualization: EXISTING class, used as-is for all Plotly figure generation
# - get_backtest_config(): EXISTING function, provides file paths and series metadata
#
# [New Class]
# - StreamlitResearchDashboard wraps the visualization orchestration that was previously
#   inline in a10_backtest_research.py's __main__ block (lines 415-1143), converting
#   if/else flags into Streamlit sidebar controls and st.plotly_chart rendering

#######################################################################################
# STREAMLIT - RESEARCH DASHBOARD CLASS
#######################################################################################

class StreamlitResearchDashboard:
    '''
    [Class]
    Streamlit-based research dashboard that loads pre-existing CSV data from
    DataStorage and renders interactive Plotly charts using DataVisualization.

    [Parameters]
    - config: dict returned by get_backtest_config()

    [Attributes]
    - viz: DataVisualization instance for chart generation
    - symbol_storage: DataStorage pointing to price bar CSVs
    - economic_storage: DataStorage pointing to economic series CSVs
    - alternative_storage: DataStorage pointing to alternative data CSVs
    - requested_economic_data: pd.DataFrame of series metadata from inputs.xlsx
    '''

    def __init__(self, config: dict):

        # [INIT] Store config and instantiate the visualization engine
        self.config = config
        self.viz = DataVisualization()

        # [INIT] DataStorage instances — these point to the CSV directories
        # on disk where a0_data_update.py and a10_backtest_research.py save data.
        # We only need the base_path (no metadata_storage needed for read-only).
        self.symbol_storage = DataStorage(
            base_path=config['symbol_save_file_path']
        )
        self.economic_storage = DataStorage(
            base_path=config['economic_save_file_path']
        )
        self.alternative_storage = DataStorage(
            base_path=config['alternative_save_file_path']
        )
        # [USDA] DataStorage for USDA NASS series — safe fallback when path missing
        usda_path = config.get('usda_save_file_path')
        self.usda_storage = DataStorage(base_path=usda_path) if usda_path else None

        # [INIT] Series metadata — economic_mapping sheet contains the FULL catalog
        # of series names/units (economic_series sheet only has a subset).
        # We use economic_mapping as the primary lookup, with economic_series as fallback
        # for series_type filtering (housing, liquidity, etc.).
        self.economic_mapping = config['economic_mapping']
        self.requested_economic_data = config['requested_economic_data']

    ##########################################################################
    # HELPER - SAFE DATA LOADING
    ##########################################################################

    def _load_series(self, storage: DataStorage, series_id: str) -> pd.DataFrame:
        '''
        [Function]
        Safely loads a CSV from DataStorage. Returns None if file is missing,
        preventing the dashboard from crashing on missing data.

        [Parameters]
        - storage: DataStorage instance with the target base_path
        - series_id: The series ID (maps to {series_id}.csv)

        [Returns]
        - pd.DataFrame with date index, or None if file not found
        '''
        try:
            if storage.exists(series_id):
                return storage.load_df(series_id)
            else:
                st.warning(f'Data file not found: {series_id}')
                return None
        except Exception as e:
            st.error(f'Error loading {series_id}: {e}')
            return None

    def _load_bulk_series(
        self,
        storage: DataStorage,
        series_ids: list
    ) -> dict:
        '''
        [Function]
        Loads multiple series into a dict, skipping any that fail.

        [Parameters]
        - storage: DataStorage instance
        - series_ids: list of series IDs to load

        [Returns]
        - dict {series_id: pd.DataFrame} for all successfully loaded series
        '''
        result = {}
        for sid in series_ids:
            df = self._load_series(storage, sid)
            if df is not None:
                result[sid] = df
        return result

    def _get_series_meta(self, series_id: str, field: str) -> str:
        '''
        [Function]
        Looks up a metadata field (series_name, units, etc.) for a given series_id.
        Checks economic_mapping first (full catalog), then falls back to
        requested_economic_data (subset), then returns series_id as last resort.

        [Parameters]
        - series_id: The FRED/BLS/BOC series ID
        - field: Column name to retrieve (e.g. 'series_name', 'units')

        [Returns]
        - str value, or series_id as fallback if lookup fails
        '''
        # [LOOKUP] Primary: economic_mapping has all series with proper names
        match = self.economic_mapping.loc[
            self.economic_mapping['series_id'] == series_id, field
        ]
        if len(match) > 0:
            return match.values[0]

        # [LOOKUP] Fallback: requested_economic_data (economic_series sheet)
        match = self.requested_economic_data.loc[
            self.requested_economic_data['series_id'] == series_id, field
        ]
        return match.values[0] if len(match) > 0 else series_id

    ##########################################################################
    # HELPER - CANDLESTICK WITH SUBPLOT
    ##########################################################################

    def _candlestick_with_subplot(
        self,
        symbol_df: pd.DataFrame,
        subplot_df: pd.DataFrame,
        symbol_title: str,
        secondary_val_col: str,
        secondary_title: str,
        chart_title: str,
        chart_width: int = 1200,
        chart_height: int = 800
    ) -> go.Figure:
        '''
        [Function]
        Builds a candlestick chart (row 1) with a secondary line chart (row 2).
        This method works correctly with date-indexed DataFrames from DataStorage,
        avoiding the index reset issue in DataVisualization.line_chart_candlestick_subplots.

        [Parameters]
        - symbol_df: DataFrame with OHLC columns and date index
        - subplot_df: DataFrame with secondary_val_col column and date index
        - symbol_title: Legend label for the candlestick
        - secondary_val_col: Column name in subplot_df to plot
        - secondary_title: Legend label for the secondary line
        - chart_title: Overall chart title

        [Returns]
        - fig: Plotly figure with 2-row subplot
        '''
        symbol_df = symbol_df.copy()
        subplot_df = subplot_df.copy()

        # [CANDLESTICK] Normalize both date indexes to tz-naive for alignment
        symbol_df.index = pd.to_datetime(symbol_df.index).tz_localize(None).normalize()
        subplot_df.index = pd.to_datetime(subplot_df.index).tz_localize(None).normalize()

        # [CANDLESTICK] Align to common dates
        common_dates = symbol_df.index.intersection(subplot_df.index)
        aligned_symbol = symbol_df.loc[common_dates]
        aligned_subplot = subplot_df.loc[common_dates]

        # [FIX] shared_xaxes=True locks both rows to the same date range so that
        # zooming/panning row 1 automatically updates row 2 and vice versa
        fig = make_subplots(rows=2, cols=1, row_heights=[0.6, 0.4], vertical_spacing=0.08,
                            shared_xaxes=True)

        # [CANDLESTICK] Row 1: OHLC candlestick of the primary symbol
        fig.add_trace(
            go.Candlestick(
                x=aligned_symbol.index,
                open=aligned_symbol['open'],
                high=aligned_symbol['high'],
                low=aligned_symbol['low'],
                close=aligned_symbol['close'],
                name=symbol_title
            ),
            row=1, col=1
        )

        # [CANDLESTICK] Row 2: Line chart of the secondary series
        fig.add_trace(
            go.Scatter(
                x=aligned_subplot.index,
                y=aligned_subplot[secondary_val_col],
                mode='lines',
                name=secondary_title,
                line=dict(width=2)
            ),
            row=2, col=1
        )

        fig.update_layout(
            title=chart_title,
            width=chart_width,
            height=chart_height,
            xaxis_rangeslider_visible=False,
            # [FIX] xaxis2.matches='x' ensures row 2 x-axis mirrors row 1 tick positions
            # and date labels stay aligned when zooming or panning either subplot
            xaxis2=dict(matches='x'),
            legend=dict(
                orientation='h',
                yanchor='bottom',
                y=-0.15,
                xanchor='center',
                x=0.5
            )
        )

        return fig

    ##########################################################################
    # SECTION RENDERERS - GDP
    ##########################################################################

    def render_gdp(self):
        '''
        [Function]
        Renders GDP visualizations. Mirrors the GDP region (lines 434-517)
        in a10_backtest_research.py. Each sub-chart is controlled by a
        Streamlit checkbox instead of an inputs.xlsx flag.
        '''

        st.header('GDP')

        # [GDP] Component Breakdown — stacked area chart of GDP sub-components
        # Series: Personal Consumption, Investment, Government, Net Exports
        if st.checkbox('GDP Component Breakdown', value=True, key='gdp_component'):

            gdp_component_list = [
                'DPCERE1Q156NBEA',  # Personal Consumption Expenditures
                'A006RE1Q156NBEA',  # Gross Private Domestic Investment
                'A822RE1Q156NBEA',  # Government Consumption & Investment
                'A019RE1Q156NBEA'   # Net Exports
            ]

            series_data = self._load_bulk_series(self.economic_storage, gdp_component_list)

            if series_data:
                # [GDP] Build {series_id: display_name} map from metadata
                gdp_component_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in gdp_component_list if sid in series_data
                }

                fig = self.viz.stacked_bar_chart(
                    series_dict=gdp_component_series,
                    series_dict_df=series_data,
                    x_axis='Date',
                    y_axis='Percent (%)',
                    chart_title='GDP Component Breakdown'
                )

                # [GDP] st.plotly_chart renders the Plotly figure interactively
                # use_container_width=True makes it responsive to page width
                st.plotly_chart(fig, use_container_width=True)

        # [GDP] Debt-to-GDP Ratio — computed by dividing federal debt by real GDP
        if st.checkbox('Debt-to-GDP Ratio', value=True, key='gdp_debt'):

            debt_df = self._load_series(self.economic_storage, 'GFDEBTN')
            gdp_df = self._load_series(self.economic_storage, 'GDPC1')

            if debt_df is not None and gdp_df is not None:
                # [GDP] Element-wise division of debt by GDP, then wrap in a DataFrame
                debt_to_gdp_df = (
                    debt_df['GFDEBTN']
                        .div(gdp_df['GDPC1'])
                        .to_frame(name='Debt_to_GDP')
                ).reset_index()

                fig = self.viz.line_chart(
                    df=debt_to_gdp_df,
                    series_id='Debt_to_GDP',
                    series_name='Debt to GDP',
                    x_axis='Date',
                    y_axis='Ratio',
                    chart_title='Debt-to-GDP Ratio'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [GDP] Manufacturing Output — single line chart of AMTMNO series
        if st.checkbox('Manufacturing Output', value=True, key='gdp_mfg'):

            mfg_df = self._load_series(self.economic_storage, 'AMTMNO')

            if mfg_df is not None:
                fig = self.viz.line_chart(
                    df=mfg_df,
                    series_id='AMTMNO',
                    series_name=self._get_series_meta('AMTMNO', 'series_name'),
                    x_axis='Date',
                    y_axis=self._get_series_meta('AMTMNO', 'units'),
                    chart_title=self._get_series_meta('AMTMNO', 'series_name')
                )

                st.plotly_chart(fig, use_container_width=True)

    ##########################################################################
    # SECTION RENDERERS - LABOR
    ##########################################################################

    def render_labor(self):
        '''
        [Function]
        Renders Labor market visualizations. Mirrors the Labor region
        (lines 520-689) in a10_backtest_research.py.
        '''

        st.header('Labor')

        # [LABOR] General series — individual line charts for key labor indicators
        if st.checkbox('Labor General Series', value=True, key='labor_general'):

            labor_general_list = [
                'CIVPART',   # Civilian Participation Rate
                'IHLIDXUS',  # Indeed Hiring Lab Index
                'PAYEMS',    # Total Nonfarm Payrolls
                'CCSA',      # Continued Claims
                'ICSA'       # Initial Claims
            ]

            series_data = self._load_bulk_series(self.economic_storage, labor_general_list)

            for series_id, df in series_data.items():
                series_name = self._get_series_meta(series_id, 'series_name')
                units = self._get_series_meta(series_id, 'units')

                fig = self.viz.line_chart(
                    df=df,
                    series_id=series_id,
                    series_name=series_name,
                    x_axis='Date',
                    y_axis=units,
                    chart_title=series_name
                )

                st.plotly_chart(fig, use_container_width=True)

        # [LABOR] Job Openings & Quits — multi-line chart overlay
        if st.checkbox('Job Openings & Quits', value=True, key='labor_jolts'):

            jolts_list = ['JTSJOL', 'JTSQUL']
            series_data = self._load_bulk_series(self.economic_storage, jolts_list)

            if series_data:
                jolts_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in jolts_list if sid in series_data
                }

                fig = self.viz.multiple_line_chart(
                    series_data=series_data,
                    series_map=jolts_series,
                    x_axis='Date',
                    y_axis='000s, Seasonally Adjusted',
                    chart_title='Job Openings & Quits'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [LABOR] Nonfarm Breakdown — stacked area of major sector groups
        if st.checkbox('Nonfarm Breakdown', value=True, key='labor_nonfarm'):

            labor_component_list = [
                'CEU9000000001',  # Government
                'CEU0600000001',  # Goods-Producing
                'CEU0800000001'   # Private Service-Providing
            ]

            series_data = self._load_bulk_series(self.economic_storage, labor_component_list)

            if series_data:
                labor_component_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in labor_component_list if sid in series_data
                }

                fig = self.viz.stacked_bar_chart(
                    series_dict=labor_component_series,
                    series_dict_df=series_data,
                    x_axis='Date',
                    y_axis='000s',
                    chart_title='Labor Nonfarm Component Breakdown'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [LABOR] Private Goods Jobs — detailed goods sector breakdown
        if st.checkbox('Nonfarm Private Goods Breakdown', value=True, key='labor_goods'):

            labor_goods_list = [
                'CEU1000000001',  # Mining & Logging
                'CEU2023600001',  # Construction
                'CEU3100000001',  # Durable Goods Manufacturing
                'CEU3200000001'   # Non-Durable Goods Manufacturing
            ]

            series_data = self._load_bulk_series(self.economic_storage, labor_goods_list)

            if series_data:
                goods_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in labor_goods_list if sid in series_data
                }

                fig = self.viz.stacked_bar_chart(
                    series_dict=goods_series,
                    series_dict_df=series_data,
                    x_axis='Date',
                    y_axis='000s',
                    chart_title='Labor Goods Component Breakdown'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [LABOR] Private Services Jobs — detailed services sector breakdown
        if st.checkbox('Nonfarm Private Services Breakdown', value=True, key='labor_services'):

            labor_services_list = [
                'CEU4142000001',  # Trade, Transportation & Utilities
                'CEU4200000001',  # Retail Trade
                'CEU4300000001',  # Transportation & Warehousing
                'CEU4422000001',  # Utilities
                'CEU5000000001',  # Information
                'CEU5500000001',  # Financial Activities
                'CEU6000000001',  # Professional & Business Services
                'CEU6500000001',  # Education & Health Services
                'CEU7000000001',  # Leisure & Hospitality
                'CEU8000000001'   # Other Services
            ]

            series_data = self._load_bulk_series(self.economic_storage, labor_services_list)

            if series_data:
                services_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in labor_services_list if sid in series_data
                }

                fig = self.viz.stacked_bar_chart(
                    series_dict=services_series,
                    series_dict_df=series_data,
                    x_axis='Date',
                    y_axis='000s',
                    chart_title='Labor Services Component Breakdown'
                )

                st.plotly_chart(fig, use_container_width=True)

    ##########################################################################
    # SECTION RENDERERS - HOUSING
    ##########################################################################

    def render_housing(self):
        '''
        [Function]
        Renders Housing visualizations. Mirrors the Housing region
        (lines 692-721) in a10_backtest_research.py. Iterates over all
        series tagged with series_type == 'housing' in the economic metadata.
        '''

        st.header('Housing')

        # [HOUSING] Filter metadata to housing-type series only
        housing_series = self.requested_economic_data[
            self.requested_economic_data['series_type'] == 'housing'
        ]

        if housing_series.empty:
            st.info('No housing series configured in inputs.xlsx')
            return

        for _, row in housing_series.iterrows():
            df = self._load_series(self.economic_storage, row['series_id'])

            if df is not None:
                fig = self.viz.line_chart(
                    df=df,
                    series_id=row['series_id'],
                    series_name=row['series_name'],
                    x_axis='Date',
                    y_axis=row['units'],
                    chart_title=row['series_name']
                )

                st.plotly_chart(fig, use_container_width=True)

    ##########################################################################
    # SECTION RENDERERS - LIQUIDITY
    ##########################################################################

    def render_liquidity(self):
        '''
        [Function]
        Renders Liquidity visualizations. Mirrors the Liquidity region
        (lines 723-753) in a10_backtest_research.py.
        '''

        st.header('Liquidity')

        # [LIQUIDITY] Filter metadata to liquidity-type series
        liquidity_series = self.requested_economic_data[
            self.requested_economic_data['series_type'] == 'liquidity'
        ]

        if liquidity_series.empty:
            st.info('No liquidity series configured in inputs.xlsx')
            return

        for _, row in liquidity_series.iterrows():
            df = self._load_series(self.economic_storage, row['series_id'])

            if df is not None:
                fig = self.viz.line_chart(
                    df=df,
                    series_id=row['series_id'],
                    series_name=row['series_name'],
                    x_axis='Date',
                    y_axis=row['units'],
                    chart_title=row['series_name']
                )

                st.plotly_chart(fig, use_container_width=True)

    ##########################################################################
    # SECTION RENDERERS - INTEREST RATES
    ##########################################################################

    def render_interest(self):
        '''
        [Function]
        Renders Interest Rate visualizations. Mirrors the Interest region
        (lines 755-939) in a10_backtest_research.py. Includes spreads,
        yield curves, FOMC projections, and money/capital market yields.
        '''

        st.header('Interest Rates')

        # [INTEREST] General series — individual line charts for each rate series
        if st.checkbox('Interest General Series', value=True, key='interest_general'):

            interest_general_list = [
                'DFF',             # Federal Funds Rate
                'BAMLH0A0HYM2',   # HY OAS
                'BAMLC0A0CM',      # IG OAS
                'BAMLC0A2CAA',     # AA OAS
                'BAMLC0A4CBBB',    # BBB OAS
                'BAMLH0A1HYBB',    # BB OAS
                'BAMLH0A3HYC',     # CCC OAS
                'T10Y3M',          # 10Y-3M Spread
                'T10Y2Y',          # 10Y-2Y Spread
                'BAMLC0A2CAAEY',   # AA Effective Yield
                'BAMLC0A4CBBBEY',  # BBB Effective Yield
                'BAMLH0A1HYBBEY',  # BB Effective Yield
                'BAMLH0A3HYCEY',   # CCC Effective Yield
                'T5YIE',           # 5Y Breakeven Inflation
                'T7YIEM',          # 7Y Breakeven Inflation
                'T10YIE',          # 10Y Breakeven Inflation
                'T20YIEM',         # 20Y Breakeven Inflation
                'T30YIEM'          # 30Y Breakeven Inflation
            ]

            series_data = self._load_bulk_series(self.economic_storage, interest_general_list)

            for series_id, df in series_data.items():
                series_name = self._get_series_meta(series_id, 'series_name')
                units = self._get_series_meta(series_id, 'units')

                fig = self.viz.line_chart(
                    df=df,
                    series_id=series_id,
                    series_name=series_name,
                    x_axis='Date',
                    y_axis=units,
                    chart_title=series_name
                )

                st.plotly_chart(fig, use_container_width=True)

        # [INTEREST] FOMC Federal Funds Rate Projection — stacked chart of
        # low/median/high projections from the Summary of Economic Projections
        if st.checkbox('FOMC Fed Funds Rate Projection', value=True, key='interest_fomc'):

            fomc_list = ['FEDTARRL', 'FEDTARMD', 'FEDTARRH']
            series_data = self._load_bulk_series(self.economic_storage, fomc_list)

            if series_data:
                fomc_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in fomc_list if sid in series_data
                }

                fig = self.viz.stacked_bar_chart(
                    series_dict=fomc_series,
                    series_dict_df=series_data,
                    x_axis='Date',
                    y_axis='Percent (%)',
                    chart_title='FOMC - Federal Funds Rate Projection'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [INTEREST] Money Market Yields — short-duration treasury rates (<= 1Y)
        if st.checkbox('Money Market Yields', value=True, key='interest_mm'):

            mm_yields_list = ['DGS1MO', 'DGS3MO', 'DGS6MO', 'DGS1']
            series_data = self._load_bulk_series(self.economic_storage, mm_yields_list)

            if series_data:
                mm_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in mm_yields_list if sid in series_data
                }

                fig = self.viz.multiple_line_chart(
                    series_data=series_data,
                    series_map=mm_series,
                    x_axis='Date',
                    y_axis='Percent (%)',
                    chart_title='Money Market Yield Curves (<= 1 Year)'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [INTEREST] Capital Market Yields — long-duration treasury rates (> 1Y)
        if st.checkbox('Capital Market Yields', value=True, key='interest_cm'):

            cm_yields_list = ['DGS2', 'DGS3', 'DGS7', 'DGS10', 'DGS20', 'DGS30']
            series_data = self._load_bulk_series(self.economic_storage, cm_yields_list)

            if series_data:
                cm_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in cm_yields_list if sid in series_data
                }

                fig = self.viz.multiple_line_chart(
                    series_data=series_data,
                    series_map=cm_series,
                    x_axis='Date',
                    y_axis='Percent (%)',
                    chart_title='Capital Market Yield Curves (> 1 Year)'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [INTEREST] Yield Curve with Date Slider — animated slider showing
        # the yield curve shape across time using the line_chart_slider method.
        # Combines both money market and capital market maturities.
        if st.checkbox('Yield Curve (Slider)', value=True, key='interest_yc'):

            mm_yields_list = ['DGS1MO', 'DGS3MO', 'DGS6MO', 'DGS1']
            cm_yields_list = ['DGS2', 'DGS3', 'DGS7', 'DGS10', 'DGS20', 'DGS30']
            all_yields = mm_yields_list + cm_yields_list

            series_data = self._load_bulk_series(self.economic_storage, all_yields)

            # [INTEREST] merge_series_on_data performs an inner join across all
            # yield DataFrames so each row has all maturities for that date
            available_yields = [sid for sid in all_yields if sid in series_data]

            if len(available_yields) == len(all_yields):
                yield_curve_df = self.viz.merge_series_on_data(
                    series_data=series_data,
                    series_ids=all_yields
                )

                # [INTEREST] value_map maps column names to x-axis maturity labels
                fig = self.viz.line_chart_slider(
                    df=yield_curve_df,
                    value_map={
                        'DGS1MO': '1M',
                        'DGS3MO': '3M',
                        'DGS6MO': '6M',
                        'DGS1': '1Y',
                        'DGS2': '2Y',
                        'DGS3': '3Y',
                        'DGS7': '7Y',
                        'DGS10': '10Y',
                        'DGS20': '20Y',
                        'DGS30': '30Y'
                    },
                    chart_title='Yield Curve',
                    x_axis='Maturity Dates',
                    y_axis='Yield (%)'
                )

                st.plotly_chart(fig, use_container_width=True)
            else:
                st.warning('Missing yield data for full curve — need all maturities')

    ##########################################################################
    # SECTION RENDERERS - CONSUMER
    ##########################################################################

    def render_consumer(self):
        '''
        [Function]
        Renders Consumer visualizations. Mirrors the Consumer region
        (lines 941-1055) in a10_backtest_research.py.
        '''

        st.header('Consumer')

        # [CONSUMER] General series — e.g. University of Michigan Consumer Sentiment
        if st.checkbox('Consumer General Series', value=True, key='consumer_general'):

            consumer_general_list = ['UMCSENT']
            series_data = self._load_bulk_series(self.economic_storage, consumer_general_list)

            for series_id, df in series_data.items():
                series_name = self._get_series_meta(series_id, 'series_name')
                units = self._get_series_meta(series_id, 'units')

                fig = self.viz.line_chart(
                    df=df,
                    series_id=series_id,
                    series_name=series_name,
                    x_axis='Date',
                    y_axis=units,
                    chart_title=series_name
                )

                st.plotly_chart(fig, use_container_width=True)

        # [CONSUMER] CPI vs PPI — multi-line overlay of consumer vs producer prices
        if st.checkbox('CPI to PPI', value=True, key='consumer_cpi_ppi'):

            cpi_ppi_list = ['CPIAUCSL', 'PPIACO']
            series_data = self._load_bulk_series(self.economic_storage, cpi_ppi_list)

            if series_data:
                cpi_ppi_series = {
                    sid: self._get_series_meta(sid, 'series_name')
                    for sid in cpi_ppi_list if sid in series_data
                }

                fig = self.viz.multiple_line_chart(
                    series_data=series_data,
                    series_map=cpi_ppi_series,
                    x_axis='Date',
                    y_axis='Index',
                    chart_title='CPI to PPI'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [CONSUMER] XLY/XLP Ratio vs SPY — dual-axis chart showing
        # discretionary-to-staples ratio (risk appetite proxy) vs S&P 500
        if st.checkbox('XLY/XLP to SPY', value=True, key='consumer_xly_xlp'):

            xly_df = self._load_series(self.symbol_storage, 'XLY')
            xlp_df = self._load_series(self.symbol_storage, 'XLP')
            spy_df = self._load_series(self.symbol_storage, 'SPY')

            if all(df is not None for df in [xly_df, xlp_df, spy_df]):
                # [CONSUMER] Inner-join the close prices, then compute ratio
                xly_xlp_spy = reduce(
                    lambda left, right: left.join(right, how='inner'),
                    [
                        xlp_df[['close']].copy().rename(columns={'close': 'XLP'}),
                        xly_df[['close']].copy().rename(columns={'close': 'XLY'}),
                        spy_df[['close']].copy().rename(columns={'close': 'SPY'})
                    ]
                )

                xly_xlp_spy['XLY_XLP_Ratio'] = xly_xlp_spy['XLY'] / xly_xlp_spy['XLP']

                fig = self.viz.line_chart_dual_axis(
                    df=xly_xlp_spy,
                    x_col='Date',
                    y1_col='XLY_XLP_Ratio',
                    y2_col='SPY',
                    chart_title='XLY-to-XLP Ratio vs. SPY'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [CONSUMER] Fear & Greed Index vs SPY — candlestick + subplot overlay
        if st.checkbox('Fear & Greed Index vs SPY', value=True, key='consumer_fg'):

            spy_df = self._load_series(self.symbol_storage, 'SPY')
            fg_df = self._load_series(self.alternative_storage, 'fg_index')

            if spy_df is not None and fg_df is not None:
                fig = self._candlestick_with_subplot(
                    symbol_df=spy_df,
                    subplot_df=fg_df,
                    symbol_title='SPY',
                    secondary_val_col='FG Value',
                    secondary_title='FG Index',
                    chart_title='SPY vs. Fear & Greed Index'
                )

                st.plotly_chart(fig, use_container_width=True)

    ##########################################################################
    # SECTION RENDERERS - EQUITIES
    ##########################################################################

    def render_equities(self):
        '''
        [Function]
        Renders Equities visualizations. Mirrors the Equities region
        (lines 1057-1141) in a10_backtest_research.py.
        '''

        st.header('Equities')

        # [EQUITIES] Sector Returns Correlation — heatmap of daily return correlations
        # across 11 GICS sectors + SPY + bonds
        if st.checkbox('Sector Returns Correlation', value=True, key='eq_corr'):

            industries_list = [
                'SPY', 'BND', 'TLT', 'XLE', 'XLRE', 'XLU', 'XLK',
                'XLV', 'XLB', 'XLI', 'XLC', 'XLY', 'XLP', 'XLF'
            ]

            price_data = self._load_bulk_series(self.symbol_storage, industries_list)

            if price_data:
                # [EQUITIES] Compute daily returns and build correlation matrix
                returns_data = {}
                for symbol, df in price_data.items():
                    if 'close' in df.columns:
                        returns_data[symbol] = df['close'].pct_change().dropna()

                if returns_data:
                    returns_df = pd.concat(returns_data, axis=1)
                    corr_matrix = returns_df.corr().round(4)

                    fig = self.viz.heat_map(
                        df=corr_matrix,
                        chart_title='11 Sector & SPY Price Correlations'
                    )

                    st.plotly_chart(fig, use_container_width=True)

        # [EQUITIES] SPY vs VIX — candlestick of SPY with VIX line subplot
        if st.checkbox('SPY & VIX', value=True, key='eq_spy_vix'):

            spy_df = self._load_series(self.symbol_storage, 'SPY')
            vix_df = self._load_series(self.symbol_storage, '^VIX')

            if spy_df is not None and vix_df is not None:
                fig = self._candlestick_with_subplot(
                    symbol_df=spy_df,
                    subplot_df=vix_df,
                    symbol_title='SPY',
                    secondary_val_col='close',
                    secondary_title='VIX',
                    chart_title='SPY & Volatility Index (VIX)'
                )

                st.plotly_chart(fig, use_container_width=True)

        # [EQUITIES] VIX vs VVIX — candlestick of VIX with VVIX subplot
        if st.checkbox('VIX & VVIX', value=True, key='eq_vix_vvix'):

            vix_df = self._load_series(self.symbol_storage, '^VIX')
            vvix_df = self._load_series(self.symbol_storage, '^VVIX')

            if vix_df is not None and vvix_df is not None:
                fig = self._candlestick_with_subplot(
                    symbol_df=vix_df,
                    subplot_df=vvix_df,
                    symbol_title='VIX',
                    secondary_val_col='close',
                    secondary_title='VVIX',
                    chart_title='Volatility Index (VIX) & Volatility of VIX (VVIX)'
                )

                st.plotly_chart(fig, use_container_width=True)

    ##########################################################################
    # SECTION RENDERER - MARKET DATA (single page wrapping all sub-renderers)
    ##########################################################################

    def render_market_data(self):
        '''
        [Function]
        Market Data page with horizontal sub-nav — Visualizations (macro/equity
        charts) and Single Series (per-source series picker + chart).
        '''
        st.header('Market Data')

        _md_sub = option_menu(
            menu_title=None,
            options=['Visualizations', 'Single Series'],
            icons=['bar-chart-line', 'search'],
            default_index=0,
            orientation='horizontal',
            key='md_sub_nav',
            styles={
                'container': {'padding': '0px', 'margin': '0px 0px 12px 0px'},
                'nav-link': {'font-size': '13px', 'padding': '8px 14px'},
                'nav-link-selected': {'font-weight': '700'},
            }
        )

        # ── Visualizations ────────────────────────────────────────────────────
        if _md_sub == 'Visualizations':
            (tab_gdp, tab_labor, tab_housing, tab_liq,
             tab_rates, tab_cons, tab_eq) = st.tabs(
                ['GDP', 'Labor', 'Housing', 'Liquidity',
                 'Interest Rates', 'Consumer', 'Equities']
            )
            with tab_gdp:    self.render_gdp()
            with tab_labor:  self.render_labor()
            with tab_housing: self.render_housing()
            with tab_liq:    self.render_liquidity()
            with tab_rates:  self.render_interest()
            with tab_cons:   self.render_consumer()
            with tab_eq:     self.render_equities()

        # ── Single Series ─────────────────────────────────────────────────────
        elif _md_sub == 'Single Series':
            _reg_path = Path(self.config.get(
                'metadata_file_path',
                '02. Inputs/0. Metadata/series_registry.json'
            ))
            _map_path = _reg_path.parent / 'mapping.json'

            try:
                _ss_raw = _cached_live_mapping(str(_reg_path), str(_map_path))
                _ss_df  = pd.DataFrame(list(_ss_raw.values())) if _ss_raw else pd.DataFrame()
            except Exception as _e:
                st.error(f'Failed to load series metadata: {_e}')
                return

            if _ss_df.empty:
                st.info('No series in registry yet. Run a data pull first.')
                return

            # ── Shared viewer helper ───────────────────────────────────────
            def _series_viewer(src_filter, type_filter=None, key_pfx=''):
                _mask = _ss_df['source'] == src_filter
                if type_filter and 'type' in _ss_df.columns:
                    _mask &= _ss_df['type'] == type_filter
                _sub = _ss_df[_mask].copy()
                if _sub.empty:
                    st.info(f'No series pulled yet for this source.')
                    return

                # Build display labels: series_name (fall back to series_id)
                # Disambiguate duplicate names by appending [series_id]
                _names = _sub['series_name'].fillna(_sub['series_id']).tolist()
                _ids   = _sub['series_id'].tolist()
                _seen: dict[str, int] = {}
                for n in _names:
                    _seen[n] = _seen.get(n, 0) + 1
                _labels = [
                    f'{n}  [{_ids[i]}]' if _seen[n] > 1 else n
                    for i, n in enumerate(_names)
                ]
                _label_to_id = dict(zip(_labels, _ids))
                _sorted_labels = sorted(_labels)

                _sel_label = st.selectbox('Series', _sorted_labels, key=f'ss_{key_pfx}_sid')
                if not _sel_label:
                    return
                _sid   = _label_to_id[_sel_label]
                _entry = _ss_raw.get(_sid, {})
                _name  = _entry.get('series_name', _sid)
                _units = _entry.get('units', '')
                _path  = _entry.get('storage_path', '')

                _m1, _m2, _m3 = st.columns(3)
                _m1.metric('First Date', _entry.get('first_observation_date') or '—')
                _m2.metric('Last Date',  _entry.get('last_observation_date')  or '—')
                _m3.metric('Rows', f"{_entry.get('last_pull_rows', 0):,}")

                _csv = Path(_path) if _path else None
                if not (_csv and _csv.exists()):
                    st.warning(f'No CSV on disk for {_sid}. Run a data pull first.')
                    return

                _data = _cached_series_df(str(_csv))
                if _data is None or _data.empty:
                    st.info('CSV exists but contains no data.')
                    return

                # Try to chart a numeric column
                _num_cols = _data.select_dtypes('number').columns.tolist()
                _vcol = (
                    'close' if 'close' in _data.columns
                    else (_num_cols[0] if _num_cols else None)
                )
                if _vcol:
                    _fig = go.Figure()
                    _fig.add_trace(go.Scatter(
                        x=_data.index, y=_data[_vcol],
                        mode='lines', name=_name, line=dict(width=2)
                    ))
                    _fig.update_layout(
                        title=_name, xaxis_title='Date',
                        yaxis_title=_units or _vcol, height=500,
                        xaxis_rangeslider_visible=False,
                        margin=dict(t=50, b=40, l=60, r=20)
                    )
                    st.plotly_chart(_fig, use_container_width=True)
                else:
                    # Fallback: print the raw dataframe when no numeric column is chartable
                    st.caption(f'Non-numeric data for {_name} — showing raw table.')
                    st.dataframe(_data.head(200), use_container_width=True)

            # ── Source-specific tabs ───────────────────────────────────────
            (tab_fred, tab_bls, tab_price, tab_fin, tab_ins,
             tab_alt, tab_pm, tab_usas, tab_usda) = st.tabs([
                'FRED', 'BLS', 'Price Bars', 'SEC Financials',
                'SEC Insiders', 'Alternative', 'Polymarket',
                'USA Federal Spending', 'USDA NASS',
            ])
            with tab_fred:  _series_viewer('fred',             key_pfx='fred')
            with tab_bls:   _series_viewer('bls',              key_pfx='bls')
            with tab_price: _series_viewer('yahoo',            key_pfx='yahoo')
            with tab_fin:   _series_viewer('sec', type_filter='financial',  key_pfx='sec_fin')
            with tab_ins:   _series_viewer('sec', type_filter='insider',    key_pfx='sec_ins')
            with tab_alt:   _series_viewer('cnbc',             key_pfx='cnbc')
            with tab_pm:    _series_viewer('polymarket',       key_pfx='pm')
            with tab_usas:  _series_viewer('usas',             key_pfx='usas')
            with tab_usda:  _series_viewer('usda',             key_pfx='usda')

    ##########################################################################
    # SECTION RENDERER - INPUTS
    ##########################################################################

    def render_inputs(self):
        '''
        [Function]
        Renders an interactive Inputs control panel that mirrors the inputs.xlsx
        "inputs" sheet. Users can toggle data pull flags, select options from
        dropdowns, and trigger pipeline scripts via action buttons — all without
        manually editing the Excel file.

        [Layout]
        - Data Pulls: toggle switches for pull_symbol_data, pull_economic_data, etc.
        - Pipeline Options: dropdowns for strategy, model, lookback, bars
        - Visualization Flags: toggles for each visualization sub-run
        - Actions: buttons to execute a0_data_update.py, a0_screener.py, etc.

        [Side Effects]
        - Writes updated selections back to inputs.xlsx via openpyxl when
          the user clicks "Save & Apply" so that downstream scripts pick
          up the new settings
        - Runs pipeline scripts via subprocess when action buttons are clicked
        '''

        st.header('Inputs')

        # [INPUTS] Read the current inputs.xlsx state for display.
        # Uses openpyxl (data_only=True) to get evaluated cell values.
        # [FIX] Fallback anchored to __file__ so the path is always absolute
        # regardless of CWD. get_backtest_config() does not return input_file_path,
        # so the relative fallback was resolving into 03. Automation/ after the cwd fix.
        inputs_path = Path(self.config.get(
            'input_file_path',
            Path(__file__).parent.parent / '02. Inputs' / 'inputs.xlsx'
        ))

        # [CACHE] Read inputs.xlsx once per session — not on every widget click.
        # _cached_inputs_wb caches at the module level; cleared after Save & Apply.
        try:
            cached = _cached_inputs_wb(str(inputs_path))
        except PermissionError:
            st.error('inputs.xlsx is open in Excel. Close it to use this page.')
            return
        except Exception as e:
            st.error(f'Failed to load inputs.xlsx: {e}')
            return

        input_rows   = cached['input_rows']    # list[dict] {option, selection, description}
        option_lists = cached['option_lists']  # dict {header: [values]}

        # [SERIES EDITOR] Full mapping catalog — needed for multiselect options and save logic.
        # Loaded here so the variable is in scope for both the expander and the save block.
        try:
            catalog = _cached_catalog_data(str(inputs_path))
        except Exception:
            catalog = {}

        # [CHANGE 2] All four input groups are now wrapped in st.expanders so the
        # page is collapsible and organized by function. Widget keys persist state
        # across expander open/close — variables are still in scope for Save & Apply.

        # ── A. Data Pulls ─────────────────────────────────────────────────
        with st.expander('Data Pulls', expanded=True):

            st.caption('Toggle which data sources to pull on the next pipeline run.')

            # [DATA PULLS] Boolean flags controlling which API pipelines execute
            pull_flags = [
                'pull_symbol_data', 'pull_economic_data', 'pull_financial_data',
                'pull_insider_data', 'pull_alternative_data', 'pull_polymarket_data',
                'pull_usa_spending_data',  # [USA SPENDING] federal spending annual series
                'pull_options_data',       # [OPTIONS CHAIN] daily snapshot archive
                'pull_volatility_data',    # [IMPLIED VOLATILITY] daily IV time-series
            ]

            toggle_state = {}
            cols = st.columns(min(len(pull_flags), 3))  # [CHANGED] max 3 columns
            for i, flag in enumerate(pull_flags):
                row_match = next((r for r in input_rows if r['option'] == flag), None)
                current_val = (row_match['selection'] == 'Yes') if row_match else False
                description = row_match['description'] if row_match else flag
                with cols[i % 3]:  # [CHANGED] modulo updated from 4 → 3
                    toggle_state[flag] = st.toggle(
                        flag.replace('pull_', '').replace('_', ' ').title(),
                        value=current_val,
                        key=f'input_toggle_{flag}',
                        help=description
                    )

        # ── B. Pipeline Options ───────────────────────────────────────────
        with st.expander('Pipeline Options', expanded=True):

            # [CHANGED] Removed lookback and bar-size — IBKR-only options dropped
            st.caption('Strategy and AI model settings for pipeline runs.')

            # [CHANGED] Reduced from 4 columns to 2; lookback (opt_col3) and bar (opt_col4) removed
            opt_col1, opt_col2 = st.columns(2)

            with opt_col1:
                # [UNCHANGED] Strategy — options from "strategy" column of options sheet
                strategies = option_lists.get('strategy', ['basic'])
                current_strategy = next(
                    (r['selection'] for r in input_rows if r['option'] == 'strategy_selected'),
                    strategies[0]
                )
                selected_strategy = st.selectbox(
                    'Strategy',
                    strategies,
                    index=strategies.index(current_strategy) if current_strategy in strategies else 0,
                    key='input_strategy'
                )

            with opt_col2:
                # [UNCHANGED] AI Model — options from "gemini_models" column
                models = option_lists.get('gemini_models', ['gemini-2.5-pro'])
                current_model = next(
                    (r['selection'] for r in input_rows if r['option'] == 'model_selected'),
                    models[0]
                )
                selected_model = st.selectbox(
                    'AI Model',
                    models,
                    index=models.index(current_model) if current_model in models else 0,
                    key='input_model'
                )

            # [REMOVED] opt_col3: Lookback Period (requested_look_back) — IBKR-only
            # [REMOVED] opt_col4: Bar Size (requested_bars) — IBKR-only

        # ── C. Visualizations ─────────────────────────────────────────────
        with st.expander('Visualizations', expanded=False):

            st.caption('Per-chart toggles — controls which visualization sub-runs execute.')

            # [VIZ] Collect boolean rows that belong to visualization flags only
            non_viz = {
                'backtest_run', 'momentum_screener_run', 'gainers_losers_screener_run',
                'gemini_prompt_run', 'atr_screener_run', 'ma_50_screener_run',
                'ma_200_screener_run',
            }
            viz_only = [
                r for r in input_rows
                if r['selection'] in ('Yes', 'No')
                and r['option'] not in pull_flags
                and r['option'] not in non_viz
            ]

            # [VIZ] Render in a 4-column grid for compact display
            viz_state = {}
            if viz_only:
                viz_cols = st.columns(3)  # [CHANGED] max 3 columns
                for i, row in enumerate(viz_only):
                    with viz_cols[i % 3]:
                        viz_state[row['option']] = st.toggle(
                            row['option'].replace('_run', '').replace('_', ' ').title(),
                            value=(row['selection'] == 'Yes'),
                            key=f'input_viz_{row["option"]}',
                            help=row['description']
                        )
            else:
                st.info('No visualization flags found in inputs.xlsx.')

        # ── D. Run Controls ───────────────────────────────────────────────
        with st.expander('Run Controls', expanded=True):

            # [CHANGED] Caption updated — primary action is now Run Full Pipeline
            st.caption('Enable which pipeline runs execute. Use "Run Full Pipeline" to save settings and run a10 now.')

            # [NEW] Primary pipeline execution button — saves all UI state to inputs.xlsx
            # then invokes a10_backtest_research.py in one click.
            run_pipeline_clicked = st.button(
                'Run Full Pipeline (a10)', type='primary', key='run_pipeline',
                help='Saves all current settings to inputs.xlsx then runs a10_backtest_research.py'
            )

            st.divider()

            # [CHANGED] 3-column toggle layout — row 1: backtest, momentum, gainers
            run_col1, run_col2, run_col3 = st.columns(3)

            with run_col1:
                run_backtest = st.toggle(
                    'Backtest',
                    value=next((r['selection'] == 'Yes' for r in input_rows
                               if r['option'] == 'backtest_run'), False),
                    key='input_backtest'
                )
            with run_col2:
                run_momentum = st.toggle(
                    'Momentum Screener',
                    value=next((r['selection'] == 'Yes' for r in input_rows
                               if r['option'] == 'momentum_screener_run'), False),
                    key='input_momentum'
                )
            with run_col3:
                run_gainers = st.toggle(
                    'Gainers / Losers',
                    value=next((r['selection'] == 'Yes' for r in input_rows
                               if r['option'] == 'gainers_losers_screener_run'), False),
                    key='input_gainers'
                )

            # [CHANGED] Row 2 — 3-column layout: gemini, atr, ma50
            run_col4, run_col5, run_col6 = st.columns(3)

            with run_col4:
                run_gemini = st.toggle(
                    'Gemini AI Research',
                    value=next((r['selection'] == 'Yes' for r in input_rows
                               if r['option'] == 'gemini_prompt_run'), False),
                    key='input_gemini'
                )
            with run_col5:
                run_atr = st.toggle(
                    'ATR Screener',
                    value=next((r['selection'] == 'Yes' for r in input_rows
                               if r['option'] == 'atr_screener_run'), False),
                    key='input_atr'
                )
            with run_col6:
                run_ma50 = st.toggle(
                    'MA 50 Screener',
                    value=next((r['selection'] == 'Yes' for r in input_rows
                               if r['option'] == 'ma_50_screener_run'), False),
                    key='input_ma50'
                )

            # [CHANGED] Row 3 — ma200 only, 3-column shell so it stays left-aligned
            run_col7, _, _ = st.columns(3)

            with run_col7:
                run_ma200 = st.toggle(
                    'MA 200 Screener',
                    value=next((r['selection'] == 'Yes' for r in input_rows
                               if r['option'] == 'ma_200_screener_run'), False),
                    key='input_ma200'
                )

            st.divider()

            # [CHANGED] Script action buttons — 3-column max, split across 2 rows
            st.caption('Execute individual pipeline scripts with current inputs.xlsx settings.')

            btn_col1, btn_col2, btn_col3 = st.columns(3)

            with btn_col1:
                if st.button('Run Data Update', key='run_data_update'):
                    with st.spinner('Running a0_data_update.py...'):
                        result = subprocess.run(
                            ['python', str(Path(__file__).parent / 'a0_data_update.py')],
                            capture_output=True, text=True, timeout=600
                        )
                    if result.returncode == 0:
                        _cached_series_df.clear()
                        st.success('Data update completed.')
                    else:
                        st.error(f'Data update failed:\n{result.stderr[:500]}')

            with btn_col2:
                if st.button('Run Screener', key='run_screener'):
                    with st.spinner('Running a0_screener.py...'):
                        result = subprocess.run(
                            ['python', str(Path(__file__).parent / 'a0_screener.py')],
                            capture_output=True, text=True, timeout=600
                        )
                    if result.returncode == 0:
                        st.success('Screener completed.')
                    else:
                        st.error(f'Screener failed:\n{result.stderr[:500]}')

            with btn_col3:
                if st.button('Run AI Research', key='run_ai_research'):
                    with st.spinner('Running a0_ai_research.py...'):
                        result = subprocess.run(
                            ['python', str(Path(__file__).parent / 'a0_ai_research.py')],
                            capture_output=True, text=True, timeout=600
                        )
                    if result.returncode == 0:
                        st.success('AI research completed.')
                    else:
                        st.error(f'AI research failed:\n{result.stderr[:500]}')

            # [CHANGED] Row 2 of buttons — macro events left-aligned in 3-column shell
            btn_col4, _, _ = st.columns(3)

            with btn_col4:
                if st.button('Run Macro Events', key='run_macro_events'):
                    with st.spinner('Running a0_ai_macro_events.py...'):
                        result = subprocess.run(
                            ['python', str(Path(__file__).parent / 'a0_ai_macro_events.py')],
                            capture_output=True, text=True, timeout=600
                        )
                    if result.returncode == 0:
                        st.success('Macro events completed.')
                    else:
                        st.error(f'Macro events failed:\n{result.stderr[:500]}')

        # ── E. Data Series ────────────────────────────────────────────────
        with st.expander('Data Series', expanded=False):
            st.caption(
                'Select which tickers, economic series, and alternative series to include '
                'in the next data pull. Save & Apply writes selections back to inputs.xlsx '
                'with all required columns intact.'
            )

            # -- Symbols --
            st.subheader('Symbols')
            sym_options = sorted([
                r['ticker'] for r in cached.get('symbols_rows', []) if r.get('ticker')
            ])
            selected_symbols = st.multiselect(
                'Active Tickers',
                options=sym_options,
                default=sym_options,
                key='input_symbols_select',
                help='Deselect tickers to remove from the pull.',
            )

            _new_sym_raw = st.text_area(
                'Add New Tickers (one per line)',
                height=100,
                key='input_new_tickers',
                placeholder='e.g.\nAAPL\nNVDA\nSPY',
                help='New tickers appended to the symbols sheet on Save & Apply. Duplicates are ignored.',
            )
            _new_tickers = [
                t.strip().upper()
                for t in _new_sym_raw.splitlines()
                if t.strip()
            ]
            if _new_tickers:
                st.info(f'{len(_new_tickers)} new ticker(s) will be added: {", ".join(_new_tickers)}')

            st.divider()

            # -- Economic Series --
            st.subheader('Economic Series')
            all_eco = catalog.get('all_eco_rows', [])
            eco_opt_keys = [r['series_id'] for r in all_eco if r.get('series_id')]
            eco_opt_labels = {
                r['series_id']: (
                    f"{r.get('series_name', r['series_id'])} "
                    f"— {r.get('source', '').upper()} [{r['series_id']}]"
                )
                for r in all_eco if r.get('series_id')
            }
            current_eco_ids = [
                r['series_id'] for r in cached.get('eco_series_rows', []) if r.get('series_id')
            ]
            selected_eco_ids = st.multiselect(
                'Active Economic Series',
                options=eco_opt_keys,
                default=[sid for sid in current_eco_ids if sid in eco_opt_keys],
                format_func=lambda x: eco_opt_labels.get(x, x),
                key='input_eco_select',
            )

            st.divider()

            # -- Alternative Series --
            st.subheader('Alternative Series')
            # [CHANGED] Include usa_spending_rows so USA Spending series appear in the picker
            alt_all = catalog.get('alt_rows', []) + catalog.get('usa_spending_rows', [])
            alt_opt_keys = [r['series_id'] for r in alt_all if r.get('series_id')]
            alt_opt_labels = {
                r['series_id']: (
                    f"{r.get('series_name', r['series_id'])} "
                    f"— {r.get('source', '').upper()} [{r['series_id']}]"
                )
                for r in alt_all if r.get('series_id')
            }
            current_alt_ids = [
                r['series_id'] for r in cached.get('alt_series_rows', []) if r.get('series_id')
            ]
            selected_alt_ids = st.multiselect(
                'Active Alternative Series',
                options=alt_opt_keys,
                default=[sid for sid in current_alt_ids if sid in alt_opt_keys],
                format_func=lambda x: alt_opt_labels.get(x, x),
                key='input_alt_select',
            )

        st.divider()

        # ── Save & Apply ──────────────────────────────────────────────────
        # [INPUTS] Lives outside all expanders so it is always visible.
        # Collects state from all widget keys and writes back to inputs.xlsx.
        if st.button('Save & Apply', type='primary', key='input_save'):

            updated = {}

            # Boolean data-pull toggles → 'Yes' / 'No'
            for flag in pull_flags:
                updated[flag] = 'Yes' if toggle_state.get(flag, False) else 'No'

            # Visualization toggles
            for opt, val in viz_state.items():
                updated[opt] = 'Yes' if val else 'No'

            # Run controls
            updated['backtest_run']              = 'Yes' if run_backtest else 'No'
            updated['momentum_screener_run']     = 'Yes' if run_momentum else 'No'
            updated['gainers_losers_screener_run'] = 'Yes' if run_gainers else 'No'
            updated['gemini_prompt_run']         = 'Yes' if run_gemini  else 'No'
            updated['atr_screener_run']          = 'Yes' if run_atr    else 'No'
            updated['ma_50_screener_run']        = 'Yes' if run_ma50   else 'No'
            updated['ma_200_screener_run']       = 'Yes' if run_ma200  else 'No'

            # Dropdown selections — lookback and bar removed (IBKR-only, no longer needed)
            updated['strategy_selected'] = selected_strategy
            updated['model_selected']    = selected_model

            # [SAVE] Write column B (input_selections) for each matching row
            try:
                wb_write = openpyxl.load_workbook(inputs_path)
                ws_write = wb_write['inputs']

                for row in ws_write.iter_rows(min_row=2, max_col=3):
                    option_name = row[0].value
                    if option_name in updated:
                        row[1].value = updated[option_name]

                # [SERIES] symbols sheet — write selected tickers + any new tickers
                ws_sym_w = wb_write['symbols']
                sym_hdrs_w = cached.get('sym_headers', ['ticker'])
                _existing_upper = {t.upper() for t in selected_symbols}
                _all_sym_to_save = list(selected_symbols) + [
                    t for t in _new_tickers if t.upper() not in _existing_upper
                ]
                if ws_sym_w.max_row >= 2:
                    ws_sym_w.delete_rows(2, ws_sym_w.max_row - 1)
                for i, ticker in enumerate(_all_sym_to_save, start=2):
                    for j, h in enumerate(sym_hdrs_w, start=1):
                        ws_sym_w.cell(row=i, column=j, value=ticker if h == 'ticker' else None)

                # [SERIES] economic_series sheet — write selected series with full column structure.
                # Existing row takes priority over mapping row so USDA-specific columns are preserved.
                if catalog.get('all_eco_rows'):
                    eco_catalog_map  = {r['series_id']: r for r in catalog['all_eco_rows']}
                    eco_existing_map = {r['series_id']: r for r in cached.get('eco_series_rows', [])}
                    eco_s_hdrs_w     = cached.get('eco_series_headers', ['series_id', 'series_name', 'frequency', 'source'])
                    ws_eco_sw = wb_write['economic_series']
                    if ws_eco_sw.max_row >= 2:
                        ws_eco_sw.delete_rows(2, ws_eco_sw.max_row - 1)
                    for i, sid in enumerate(selected_eco_ids, start=2):
                        row_data = eco_existing_map.get(sid) or eco_catalog_map.get(sid, {'series_id': sid})
                        for j, h in enumerate(eco_s_hdrs_w, start=1):
                            ws_eco_sw.cell(row=i, column=j, value=row_data.get(h))

                # [SERIES] alternative_series sheet — write selected series with full column structure.
                # [CHANGED] Merge alt_rows + usa_spending_rows so USA Spending entries can be saved
                _alt_catalog_all = catalog.get('alt_rows', []) + catalog.get('usa_spending_rows', [])
                if _alt_catalog_all:
                    alt_catalog_map  = {r['series_id']: r for r in _alt_catalog_all}
                    alt_existing_map = {r['series_id']: r for r in cached.get('alt_series_rows', [])}
                    alt_s_hdrs_w     = cached.get('alt_series_headers', ['series_id', 'series_name', 'frequency', 'source'])
                    ws_alt_sw = wb_write['alternative_series']
                    if ws_alt_sw.max_row >= 2:
                        ws_alt_sw.delete_rows(2, ws_alt_sw.max_row - 1)
                    for i, sid in enumerate(selected_alt_ids, start=2):
                        row_data = alt_existing_map.get(sid) or alt_catalog_map.get(sid, {'series_id': sid})
                        for j, h in enumerate(alt_s_hdrs_w, start=1):
                            ws_alt_sw.cell(row=i, column=j, value=row_data.get(h))

                wb_write.save(inputs_path)
                wb_write.close()

                # [CACHE] Clear all input-related caches so the next render picks up
                # the freshly written values — not the stale cached version.
                load_config.clear()
                _cached_inputs_wb.clear()
                _cached_catalog_data.clear()
                st.success('Settings saved to inputs.xlsx')

            except PermissionError:
                st.error('Cannot save — inputs.xlsx is open in Excel.')
            except Exception as e:
                st.error(f'Save failed: {e}')

        # ── Run Full Pipeline handler ──────────────────────────────────────
        # [NEW] When run_pipeline_clicked: write all UI state to inputs.xlsx then invoke a10.
        # All widget variables (toggle_state, viz_state, run_*, selected_*) are in scope —
        # Streamlit captures widget values on every full script rerun before this block executes.
        if run_pipeline_clicked:

            # Step 1 — build updated dict (mirrors Save & Apply logic, without lookback/bar)
            _pl_updates = {}
            for flag in pull_flags:
                _pl_updates[flag] = 'Yes' if toggle_state.get(flag, False) else 'No'
            for opt, val in viz_state.items():
                _pl_updates[opt] = 'Yes' if val else 'No'
            _pl_updates['backtest_run']                = 'Yes' if run_backtest else 'No'
            _pl_updates['momentum_screener_run']       = 'Yes' if run_momentum else 'No'
            _pl_updates['gainers_losers_screener_run'] = 'Yes' if run_gainers  else 'No'
            _pl_updates['gemini_prompt_run']           = 'Yes' if run_gemini   else 'No'
            _pl_updates['atr_screener_run']            = 'Yes' if run_atr      else 'No'
            _pl_updates['ma_50_screener_run']          = 'Yes' if run_ma50     else 'No'
            _pl_updates['ma_200_screener_run']         = 'Yes' if run_ma200    else 'No'
            _pl_updates['strategy_selected']           = selected_strategy
            _pl_updates['model_selected']              = selected_model

            # Step 2 — write to inputs.xlsx (same openpyxl pattern as Save & Apply)
            _pl_saved = False
            try:
                _wb_pl = openpyxl.load_workbook(inputs_path)
                _ws_pl = _wb_pl['inputs']
                for row in _ws_pl.iter_rows(min_row=2, max_col=3):
                    if row[0].value in _pl_updates:
                        row[1].value = _pl_updates[row[0].value]
                _wb_pl.save(inputs_path)
                _wb_pl.close()
                load_config.clear()
                _cached_inputs_wb.clear()
                _cached_catalog_data.clear()
                _pl_saved = True
            except PermissionError:
                st.error('Cannot save — inputs.xlsx is open in Excel.')
            except Exception as e:
                st.error(f'Pipeline save failed: {e}')

            # Step 3 — execute a10_backtest_research.py
            if _pl_saved:
                with st.spinner('Running full pipeline (a10_backtest_research.py)…'):
                    _pl_result = subprocess.run(
                        ['python', str(Path(__file__).parent / 'a10_backtest_research.py')],
                        capture_output=True, text=True, timeout=600
                    )
                if _pl_result.returncode == 0:
                    _cached_series_df.clear()
                    _cached_metadata_registry.clear()
                    st.success('Full pipeline completed.')
                    if _pl_result.stdout:
                        with st.expander('Pipeline log'):
                            st.code(_pl_result.stdout[-3000:], language='text')
                else:
                    st.error('Pipeline failed.')
                    with st.expander('Error details'):
                        st.code(_pl_result.stderr[:2000], language='text')

    ##########################################################################
    # SECTION RENDERER - SYMBOLS / WATCHLIST
    ##########################################################################

    def render_symbols(self):
        '''
        [Function]
        Renders a symbol watchlist: candlestick price charts for each ticker
        in the inputs.xlsx symbols sheet. Lets the user select which symbol
        to view via a dropdown and choose a lookback window.
        '''
        st.header('Symbols / Watchlist')

        # [SYMBOLS] Build list from config
        symbols = list(self.config.get('requested_symbols', {}).keys())
        if not symbols:
            st.info('No symbols configured in inputs.xlsx → symbols sheet.')
            return

        col_select, col_lookback = st.columns([2, 1])
        with col_select:
            selected = st.selectbox('Symbol', symbols, key='sym_select')
        with col_lookback:
            lookback_days = st.selectbox(
                'Lookback (days)', [90, 180, 365, 730, 1825, 0], index=2,
                format_func=lambda x: 'All' if x == 0 else f'{x}d',
                key='sym_lookback'
            )

        df = self._load_series(self.symbol_storage, selected)
        if df is None:
            st.warning(f'No data on disk for {selected}. Run Data Update first.')
            return

        df = df.copy()
        if lookback_days > 0:
            cutoff = pd.Timestamp.today() - pd.Timedelta(days=lookback_days)
            df = df[df.index >= cutoff]

        if df.empty:
            st.warning('No data in selected lookback window.')
            return

        # [SYMBOLS] Candlestick chart
        fig = go.Figure(data=[go.Candlestick(
            x=df.index,
            open=df['open'], high=df['high'], low=df['low'], close=df['close'],
            name=selected
        )])
        fig.update_layout(
            title=f'{selected} — Price History',
            xaxis_rangeslider_visible=False,
            height=500
        )
        st.plotly_chart(fig, use_container_width=True)

        # [SYMBOLS] Summary stats
        st.caption(
            f"Last close: **{df['close'].iloc[-1]:.2f}**  |  "
            f"Period high: **{df['high'].max():.2f}**  |  "
            f"Period low: **{df['low'].min():.2f}**  |  "
            f"Bars loaded: **{len(df):,}**"
        )

        # [SYMBOLS] Volume sub-chart
        if 'volume' in df.columns:
            fig_vol = go.Figure(data=[go.Bar(
                x=df.index, y=df['volume'], name='Volume', marker_color='#5A8DCC'
            )])
            fig_vol.update_layout(title=f'{selected} — Volume', height=200)
            st.plotly_chart(fig_vol, use_container_width=True)

    ##########################################################################
    # SECTION RENDERER - SCREENERS
    ##########################################################################

    def _render_screener_folder(
        self,
        label: str,
        folder: Path,
        key_prefix: str,
        run_label: str | None = None,
        run_script: str | None = None,
        run_key: str | None = None
    ):
        '''
        [Function]
        Shared helper — renders a file-picker table for one screener output folder.
        Optionally shows a run button that executes a script via subprocess.

        [Parameters]
        - label: Display name for the selectbox
        - folder: Path to the screener output directory
        - key_prefix: Unique prefix for Streamlit widget keys
        - run_label: Button label (None = no button)
        - run_script: Script path passed to `python` (None = no button)
        - run_key: Unique key for the run button

        [Change 4] Run button now streams subprocess stdout line-by-line through
        subprocess.Popen and renders a st.progress bar with an "X / N series"
        counter. N is the total symbol count from the watchlist in config.
        '''

        # [SCREENERS] Optional run button with progress tracking
        if run_label and run_script and run_key:
            if st.button(run_label, key=run_key):

                # [PROGRESS] Determine expected series count from symbol watchlist
                n_symbols = len(self.config.get('requested_symbols', {}))
                n_total   = max(n_symbols, 1)   # guard against zero-division

                prog_bar    = st.progress(0, text='Starting screener...')
                status_text = st.empty()
                lines_seen  = 0

                # [PROGRESS] Popen streams stdout so we can count printed lines.
                # Each symbol processed by a0_screener.py typically emits one print
                # statement (e.g. "DataUpdateManager: yahoo_price_AAPL - ...").
                # We use that as a lightweight per-series progress signal.
                proc = subprocess.Popen(
                    ['python', run_script],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    cwd=str(Path(__file__).parent.parent)
                )

                for line in iter(proc.stdout.readline, ''):
                    stripped = line.strip()
                    if stripped:
                        lines_seen += 1
                        # [PROGRESS] Cap at 99% until process actually finishes
                        progress = min(lines_seen / n_total, 0.99)
                        prog_bar.progress(
                            progress,
                            text=f'{lines_seen} / {n_total} series processed'
                        )
                        status_text.caption(stripped[:120])

                proc.wait()
                stderr_out = proc.stderr.read()

                prog_bar.progress(1.0, text=f'Complete — {lines_seen} lines processed')
                status_text.empty()

                if proc.returncode == 0:
                    st.success(f'Screener complete  ({lines_seen} / {n_total} series)')
                    st.rerun()
                else:
                    st.error('Screener failed.')
                    with st.expander('Error details'):
                        st.code(stderr_out[:2000])

        if not folder.exists():
            st.info(f'No screener output folder found: {folder}')
            return

        csv_files = sorted(folder.glob('*.csv'), reverse=True)
        if not csv_files:
            st.info(f'No screener CSVs in {folder.name}. Run the screener first.')
            return

        file_names = [f.name for f in csv_files]
        selected_file = st.selectbox(
            f'{label} — Output File', file_names, key=f'{key_prefix}_file'
        )
        selected_path = folder / selected_file

        try:
            df_screen = pd.read_csv(selected_path)
            st.caption(f'{len(df_screen)} rows · {selected_path}')
            st.dataframe(df_screen, use_container_width=True, height=500)
        except Exception as e:
            st.error(f'Failed to load {selected_file}: {e}')

    # [REMOVED] render_screeners() — was a duplicate of the top-level Screeners
    # section (Research → Screeners rendered the same folders as Screeners → *).
    # Canonical screener views now live solely in _render_screeners_momentum,
    # _render_screeners_gainers_losers, _render_screeners_atr, _render_screeners_ma.
    # Research section now hosts only Backtest (and future portfolio-test tools).

    ##########################################################################
    # SECTION RENDERER - BACKTEST RESULTS
    ##########################################################################

    def render_backtest(self):
        '''
        [Function]
        Backtest runner and results viewer. Allows configuration and execution of
        backtests directly from the dashboard. Displays portfolio equity curve,
        key metrics, and trade log. Provides CSV and Excel download of results.
        '''
        st.header('Backtest')

        # ── Run Parameters ────────────────────────────────────────────────────
        # [BACKTEST] Load strategy/lookback/bar options and current values from
        # inputs.xlsx so the controls here mirror what render_inputs exposes.
        st.subheader('Parameters')

        inputs_path = Path(self.config.get('input_file_path', Path(__file__).parent.parent / '02. Inputs' / 'inputs.xlsx'))
        inputs_loaded = False
        input_rows, option_lists, all_symbols = [], {}, []

        # [CACHE] Use the same module-level cache as render_inputs — avoids a second
        # openpyxl.load_workbook() call when the user navigates to this page.
        try:
            _cached = _cached_inputs_wb(str(inputs_path))
            input_rows   = _cached['input_rows']
            option_lists = _cached['option_lists']
            all_symbols  = _cached['all_symbols']
            inputs_loaded = True
        except Exception as e:
            st.warning(f'Could not load inputs.xlsx for parameters: {e}')

        # [CHANGED] Removed p2 (Lookback) and p3 (Bar Size) — IBKR-only parameters dropped.
        # Spacer column keeps the strategy box from stretching to full width.
        p1, _ = st.columns([1, 2])

        with p1:
            # [UNCHANGED] Strategy selectbox — choices from options sheet
            strategies = option_lists.get('strategy', ['basic'])
            cur_strategy = next(
                (r['selection'] for r in input_rows if r['option'] == 'strategy_selected'),
                strategies[0] if strategies else 'basic'
            )
            selected_strategy = st.selectbox(
                'Strategy',
                strategies,
                index=strategies.index(cur_strategy) if cur_strategy in strategies else 0,
                key='bt_strategy'
            )

        # [REMOVED] p2: Lookback selectbox (requested_look_back) — IBKR-only
        # [REMOVED] p3: Bar Size selectbox (requested_bars) — IBKR-only

        # [BACKTEST] Symbol multiselect — defaults to all symbols in the watchlist
        if all_symbols:
            selected_symbols = st.multiselect(
                'Symbols',
                options=all_symbols,
                default=all_symbols,
                key='bt_symbols'
            )
        else:
            selected_symbols = []

        st.divider()

        # ── Run Controls ──────────────────────────────────────────────────────
        # [BACKTEST] Save parameters to inputs.xlsx then execute a10_backtest_research.py
        run_col, _, status_col = st.columns([1, 0.2, 2.8])

        with run_col:
            run_clicked = st.button('▶  Run Backtest', type='primary', key='bt_run')

        if run_clicked:
            if inputs_loaded:
                try:
                    # [BACKTEST] Write strategy/lookback/bar + backtest_run=Yes to inputs.xlsx
                    _wb_w = openpyxl.load_workbook(inputs_path)
                    _ws_w = _wb_w['inputs']
                    # [CHANGED] requested_look_back and requested_bars removed — IBKR-only
                    _updates = {
                        'strategy_selected': selected_strategy,
                        'backtest_run':      'Yes',
                    }
                    for row in _ws_w.iter_rows(min_row=2, max_col=2):
                        if row[0].value in _updates:
                            row[1].value = _updates[row[0].value]
                    # [BACKTEST] Write selected symbols back to the symbols sheet
                    # so a10_backtest_research.py only runs on the chosen tickers
                    if selected_symbols:
                        _ws_sym = _wb_w['symbols']
                        # Clear existing tickers from row 2 down
                        for _r in _ws_sym.iter_rows(min_row=2, max_col=1):
                            _r[0].value = None
                        # Write the user's selection starting at row 2
                        for _i, _sym in enumerate(selected_symbols, start=2):
                            _ws_sym.cell(row=_i, column=1, value=_sym)

                    _wb_w.save(inputs_path)
                    _wb_w.close()
                    load_config.clear()
                    _cached_inputs_wb.clear()   # [CACHE] Invalidate after write
                except Exception as e:
                    st.error(f'Failed to save parameters: {e}')

            with status_col:
                with st.spinner('Running a10_backtest_research.py...'):
                    _result = subprocess.run(
                        ['python', str(Path(__file__).parent / 'a10_backtest_research.py')],
                        capture_output=True, text=True, timeout=600
                    )
                if _result.returncode == 0:
                    st.success('Backtest completed.')
                    st.rerun()
                else:
                    st.error('Backtest failed.')
                    with st.expander('Error details'):
                        st.code(_result.stderr[:2000])

        st.divider()

        # ── Results ───────────────────────────────────────────────────────────
        # [BACKTEST] Load and display the most recent ledger CSVs from 02. Outputs/C. Backtest/
        st.subheader('Results')

        output_base = Path(self.config.get('backtest_output_file_path', '02. Outputs/C. Backtest'))
        ledger_files = sorted(output_base.glob('*_strategy_trade_ledger.csv'), reverse=True)

        if not ledger_files:
            st.info('No backtest ledger files found in 02. Outputs/C. Backtest/. Run a backtest first.')
            return

        selected_file = st.selectbox(
            'Ledger File',
            [f.name for f in ledger_files],
            key='bt_file'
        )
        ledger_path = output_base / selected_file

        try:
            df_bt = pd.read_csv(ledger_path)
        except Exception as e:
            st.error(f'Failed to load {selected_file}: {e}')
            return

        st.caption(f'{len(df_bt)} trades  ·  {ledger_path}')

        # [BACKTEST] Key metrics row
        if 'pnl' in df_bt.columns:
            total_pnl = df_bt['pnl'].sum()
            wins      = (df_bt['pnl'] > 0).sum()
            total     = len(df_bt)
            win_rate  = wins / total * 100 if total > 0 else 0
            avg_win   = df_bt.loc[df_bt['pnl'] > 0, 'pnl'].mean() if wins > 0 else 0
            avg_loss  = df_bt.loc[df_bt['pnl'] < 0, 'pnl'].mean() if (total - wins) > 0 else 0

            m1, m2, m3, m4 = st.columns(4)
            m1.metric('Total P&L',  f'${total_pnl:,.2f}')
            m2.metric('Win Rate',   f'{win_rate:.1f}%')
            m3.metric('Avg Win',    f'${avg_win:,.2f}')
            m4.metric('Avg Loss',   f'${avg_loss:,.2f}')

        # [BACKTEST] Equity curve — only rendered when date + portfolio_value columns exist
        if 'portfolio_value' in df_bt.columns and 'date' in df_bt.columns:
            fig_eq = go.Figure(go.Scatter(
                x=pd.to_datetime(df_bt['date']),
                y=df_bt['portfolio_value'],
                mode='lines', name='Portfolio Value', line=dict(width=2)
            ))
            fig_eq.update_layout(title='Portfolio Equity Curve', height=350)
            st.plotly_chart(fig_eq, use_container_width=True)

        # [BACKTEST] Trade log table
        st.subheader('Trade Log')
        st.dataframe(df_bt, use_container_width=True, height=400)

        st.divider()

        # ── Download ──────────────────────────────────────────────────────────
        # [BACKTEST] Three download paths: browser CSV, browser Excel, save to disk path
        st.subheader('Download')

        dl1, dl2, dl3 = st.columns(3)

        with dl1:
            # [BACKTEST] In-browser CSV download — no disk write
            st.download_button(
                label='⬇ Download CSV',
                data=df_bt.to_csv(index=False).encode('utf-8'),
                file_name=selected_file,
                mime='text/csv',
                key='bt_dl_csv'
            )

        with dl2:
            # [BACKTEST] In-browser Excel download — built in memory via BytesIO
            _xl_buf = io.BytesIO()
            with pd.ExcelWriter(_xl_buf, engine='openpyxl') as _writer:
                df_bt.to_excel(_writer, index=False, sheet_name='Trade Log')
            _xl_buf.seek(0)
            st.download_button(
                label='⬇ Download Excel',
                data=_xl_buf.read(),
                file_name=selected_file.replace('.csv', '.xlsx'),
                mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                key='bt_dl_xlsx'
            )

        with dl3:
            # [BACKTEST] Save directly to a path on disk (useful for OneDrive sync targets)
            _save_path = st.text_input(
                'Save to path',
                value=str(output_base / selected_file.replace('.csv', '_export.xlsx')),
                key='bt_save_path'
            )
            if st.button('Save to File', key='bt_save_file'):
                try:
                    _out = Path(_save_path)
                    _out.parent.mkdir(parents=True, exist_ok=True)
                    with pd.ExcelWriter(_out, engine='openpyxl') as _writer:
                        df_bt.to_excel(_writer, index=False, sheet_name='Trade Log')
                    st.success(f'Saved → {_out}')
                except Exception as e:
                    st.error(f'Save failed: {e}')

    ##########################################################################
    # SECTION RENDERER - DATA CATALOG
    ##########################################################################

    def render_data_catalog(self):
        '''
        [Function]
        Series Mapping Catalog — live merge of series_registry.json (always current)
        + mapping.json (preserves manual name/unit edits). Filters: Source selectbox
        + free-text search. Editable via st.data_editor; "Update Mapping" persists
        edits back to mapping.json and refreshes the live merge cache.
        '''
        st.header('Data Catalog')

        _registry_path = Path(self.config.get(
            'metadata_file_path',
            '02. Inputs/0. Metadata/series_registry.json'
        ))
        _mapping_path = _registry_path.parent / 'mapping.json'

        st.subheader('Series Mapping Catalog')
        st.caption(
            'Live view — merges series_registry.json (auto-refreshed every 5 min) '
            'with manual name/unit edits saved in mapping.json. '
            'Edit cells directly, then click Update Mapping to persist.'
        )

        try:
            # _cached_live_mapping rebuilds from registry on every cache miss (TTL=300s)
            # and overlays manual edits from mapping.json so user changes are preserved.
            _mapping_raw = _cached_live_mapping(
                str(_registry_path), str(_mapping_path)
            )

            if not _mapping_raw:
                st.warning(
                    'series_registry.json is empty or missing. '
                    'Run a data pull first to populate the registry.'
                )
                return

            _col_order = [
                'series_id', 'series_name', 'source', 'type', 'series_type',
                'series_sub_type', 'frequency', 'units',
                'first_observation_date', 'last_observation_date',
                'last_updated', 'last_pull_rows',
            ]
            _df_map = pd.DataFrame(list(_mapping_raw.values()))
            _existing_cols = [c for c in _col_order if c in _df_map.columns]
            _df_map = _df_map[_existing_cols].sort_values(
                ['source', 'series_id'], ignore_index=True
            )

            # ── Filters: Source + free-text search only ────────────────────
            _fc1, _fc2 = st.columns(2)
            with _fc1:
                _sources = ['All'] + sorted(_df_map['source'].dropna().unique().tolist())
                _src_sel = st.selectbox('Source', _sources, key='cat_map_src')
            with _fc2:
                _search_val = st.text_input('Search ID / Name', key='cat_map_search')

            # Apply filters
            _df_view = _df_map.copy()
            if _src_sel != 'All':
                _df_view = _df_view[_df_view['source'] == _src_sel]
            if _search_val:
                _mask = (
                    _df_view['series_id'].str.contains(_search_val, case=False, na=False) |
                    _df_view['series_name'].str.contains(_search_val, case=False, na=False)
                )
                _df_view = _df_view[_mask]

            st.caption(f'{len(_df_view):,} of {len(_df_map):,} series')

            # ── Editable dataframe ─────────────────────────────────────────
            _edited_df = st.data_editor(
                _df_view.reset_index(drop=True),
                use_container_width=True,
                height=450,
                key='cat_map_editor',
                num_rows='fixed',
            )

            # ── Update Mapping — persists edits to mapping.json ────────────
            # Saves only the rows visible in the current filter; all other
            # series in mapping.json are preserved unchanged.
            _btn1, _, _ = st.columns(3)
            with _btn1:
                if st.button('Update Mapping', key='cat_update_mapping', type='primary'):
                    try:
                        # Load or seed the full mapping.json
                        if _mapping_path.exists():
                            with open(_mapping_path, encoding='utf-8') as _fh:
                                _full_map = json.load(_fh)
                        else:
                            _full_map = {}
                        # Merge edited rows into full map (keyed by series_id)
                        for _, _row in _edited_df.iterrows():
                            _sid = _row.get('series_id')
                            if _sid:
                                _full_map.setdefault(_sid, {'series_id': _sid}).update({
                                    k: (None if pd.isna(v) else v)
                                    for k, v in _row.items()
                                    if k != 'series_id'
                                })
                        _mapping_path.parent.mkdir(parents=True, exist_ok=True)
                        with open(_mapping_path, 'w', encoding='utf-8') as _fh:
                            json.dump(_full_map, _fh, indent=2, default=str)
                        _cached_live_mapping.clear()
                        st.success('Mapping updated.')
                    except Exception as _e:
                        st.error(f'Update failed: {_e}')

        except Exception as e:
            st.error(f'Failed to load catalog: {e}')

    ##########################################################################
    # SECTION RENDERER - BOOTSTRAP
    ##########################################################################

    def render_bootstrap(self):
        '''
        [Function]
        Bootstrap runner — mirrors the pipeline steps in a10_backtest_research.py
        with individual step toggles. Writes selections to inputs.xlsx then runs
        a10_backtest_research.py, or allows free-ticker overrides for symbols not
        yet in series_registry.json.

        [Steps mirrored from a10]
        STEP 2  — Price bars         (pull_symbol_data)
        STEP 3  — Economic           (pull_economic_data: FRED + BLS + BOC + USDA)
        STEP 4  — SEC Financials     (pull_financial_data)
        STEP 5  — SEC Insiders       (pull_insider_data)
        STEP 6  — Alternative data   (pull_alternative_data)
        STEP 6B — USA Spending       (pull_usa_spending_data)
        STEP 6C — USA Spending Awards(pull_usa_spending_awards)
        STEP 7  — Options chain      (pull_options_data)
        STEP 8  — Implied volatility (pull_volatility_data)
        STEP 9  — Polymarket         (pull_polymarket_data)
        STEP 10 — Backtest           (backtest_run)
        STEP 11 — Screeners          (momentum/gainers/atr/ma50/ma200)
        STEP 12 — Gemini AI          (gemini_prompt_run)
        '''
        st.header('Bootstrap')
        st.caption(
            'Select which pipeline steps to run, then click Run Bootstrap. '
            'Settings are written to inputs.xlsx before execution.'
        )

        inputs_path = Path(self.config.get(
            'input_file_path',
            Path(__file__).parent.parent / '02. Inputs' / 'inputs.xlsx'
        ))

        # ── Step toggles ──────────────────────────────────────────────────────
        with st.expander('Pipeline Steps', expanded=True):
            st.caption('Enable steps to include in this bootstrap run.')

            _step_flags = [
                ('pull_symbol_data',          'Price Bars (Yahoo)',          'STEP 2'),
                ('pull_economic_data',         'Economic Data (FRED/BLS/BOC/USDA)', 'STEP 3'),
                ('pull_financial_data',        'SEC Financials',             'STEP 4'),
                ('pull_insider_data',          'SEC Insiders',               'STEP 5'),
                ('pull_alternative_data',      'Alternative Data (CNBC)',    'STEP 6'),
                ('pull_usa_spending_data',     'USA Federal Spending',       'STEP 6B'),
                ('pull_usa_spending_awards',   'USA Spending Awards',        'STEP 6C'),
                ('pull_options_data',          'Options Chain',              'STEP 7'),
                ('pull_volatility_data',       'Implied Volatility',         'STEP 8'),
                ('pull_polymarket_data',       'Polymarket',                 'STEP 9'),
                ('backtest_run',               'Backtest',                   'STEP 10'),
            ]

            _step_state: dict[str, bool] = {}
            _step_cols = st.columns(3)
            for _i, (_flag, _label, _step) in enumerate(_step_flags):
                with _step_cols[_i % 3]:
                    _step_state[_flag] = st.toggle(
                        f'{_step} — {_label}', value=False, key=f'bs_{_flag}'
                    )

            st.caption('Screeners (STEP 11)')
            _screener_flags = [
                ('momentum_screener_run',        'Momentum Screener'),
                ('gainers_losers_screener_run',  'Gainers & Losers'),
                ('atr_screener_run',             'ATR Screener'),
                ('ma_50_screener_run',           'MA 50 Screener'),
                ('ma_200_screener_run',          'MA 200 Screener'),
            ]
            _scr_cols = st.columns(3)
            for _i, (_flag, _label) in enumerate(_screener_flags):
                with _scr_cols[_i % 3]:
                    _step_state[_flag] = st.toggle(_label, value=False, key=f'bs_{_flag}')

        # ── Symbol overrides ─────────────────────────────────────────────────
        with st.expander('Symbol Overrides', expanded=False):
            st.caption(
                'Add tickers here to bootstrap price bars for symbols not yet in '
                'series_registry.json. One ticker per line. These are appended to '
                'the existing symbols sheet before the run.'
            )
            _ticker_input = st.text_area(
                'Additional Tickers (one per line)',
                height=120,
                key='bs_ticker_overrides',
                placeholder='e.g.\nAAPL\nNVDA\nSPY',
            )
            _extra_tickers = [
                t.strip().upper()
                for t in _ticker_input.splitlines()
                if t.strip()
            ]
            if _extra_tickers:
                st.info(f'{len(_extra_tickers)} ticker(s) will be appended: {", ".join(_extra_tickers)}')

        st.divider()

        # ── Run Bootstrap ─────────────────────────────────────────────────────
        _run_clicked = st.button('Run Bootstrap', type='primary', key='bs_run')

        if _run_clicked:
            # Build the flag updates dict — all other flags stay unchanged
            _bs_updates: dict[str, str] = {
                flag: ('Yes' if enabled else 'No')
                for flag, enabled in _step_state.items()
            }
            # gemini_prompt_run defaults Off in bootstrap (no prompt override UI here)
            _bs_updates.setdefault('gemini_prompt_run', 'No')

            _bs_saved = False
            try:
                _wb_bs = openpyxl.load_workbook(inputs_path)
                _ws_bs = _wb_bs['inputs']

                # Write step flags to inputs sheet
                for _row in _ws_bs.iter_rows(min_row=2, max_col=3):
                    if _row[0].value in _bs_updates:
                        _row[1].value = _bs_updates[_row[0].value]

                # Append extra tickers to symbols sheet
                if _extra_tickers:
                    _ws_sym = _wb_bs['symbols']
                    # Read existing tickers so we don't duplicate
                    _existing_tickers = {
                        str(_ws_sym.cell(r, 1).value).upper()
                        for r in range(2, _ws_sym.max_row + 1)
                        if _ws_sym.cell(r, 1).value
                    }
                    _next_row = _ws_sym.max_row + 1
                    for _t in _extra_tickers:
                        if _t not in _existing_tickers:
                            _ws_sym.cell(_next_row, 1, _t)
                            _next_row += 1

                _wb_bs.save(inputs_path)
                _wb_bs.close()
                load_config.clear()
                _cached_inputs_wb.clear()
                _cached_catalog_data.clear()
                _bs_saved = True
                st.success('Settings written to inputs.xlsx.')
            except PermissionError:
                st.error('Cannot save — inputs.xlsx is open in Excel.')
            except Exception as _e:
                st.error(f'Pre-run save failed: {_e}')

            if _bs_saved:
                _steps_on = [lbl for (fl, lbl, _) in _step_flags if _step_state.get(fl)]
                _steps_on += [lbl for (fl, lbl) in _screener_flags if _step_state.get(fl)]
                st.info(f'Running {len(_steps_on)} step(s): {", ".join(_steps_on) or "none"}')
                with st.spinner('Running a10_backtest_research.py…'):
                    _bs_result = subprocess.run(
                        ['python', str(Path(__file__).parent / 'a10_backtest_research.py')],
                        capture_output=True, text=True, timeout=1800,
                    )
                if _bs_result.returncode == 0:
                    _cached_series_df.clear()
                    _cached_metadata_registry.clear()
                    st.success('Bootstrap complete.')
                    if _bs_result.stdout:
                        with st.expander('Run log'):
                            st.code(_bs_result.stdout[-5000:], language='text')
                else:
                    st.error('Bootstrap failed.')
                    with st.expander('Error details'):
                        st.code(_bs_result.stderr[:3000], language='text')

    ##########################################################################
    # SECTION RENDERER - AI REPORTS
    ##########################################################################

    def render_ai_outputs(self):
        '''
        [Function]
        Renders the AI research output file browser for 02. Outputs/B. AI/.
        Lists all PDFs, Word docs, and text files with metadata and quick
        download links. Groups by date for easy navigation.
        '''
        st.header('AI Research Reports')

        ai_path = Path(self.config.get('ai_api_output_path', '02. Outputs/B. AI'))
        if not ai_path.exists():
            st.info(f'AI outputs folder not found: {ai_path}')
            return

        all_files = sorted(
            [f for f in ai_path.iterdir() if f.is_file()],
            key=lambda f: f.stat().st_mtime,
            reverse=True
        )

        if not all_files:
            st.info('No AI report files found. Run AI Research or Macro Events first.')
            return

        # [AI] Filter by file type
        ext_filter = st.radio(
            'File Type', ['All', 'PDF', 'Word (.docx)', 'Text (.txt)'],
            horizontal=True, key='ai_ext_filter'
        )
        ext_map = {'PDF': '.pdf', 'Word (.docx)': '.docx', 'Text (.txt)': '.txt'}

        filtered_files = all_files
        if ext_filter != 'All':
            ext = ext_map[ext_filter]
            filtered_files = [f for f in all_files if f.suffix.lower() == ext]

        st.caption(f'{len(filtered_files)} files · {ai_path}')

        # [AI] File table
        rows = []
        for f in filtered_files:
            stat = f.stat()
            rows.append({
                'File': f.name,
                'Type': f.suffix.upper().lstrip('.'),
                'Size': f'{stat.st_size / 1024:.1f} KB',
                'Modified': pd.Timestamp(stat.st_mtime, unit='s').strftime('%Y-%m-%d %H:%M'),
            })

        df_files = pd.DataFrame(rows)
        st.dataframe(df_files, use_container_width=True, height=300)

        # [AI] File preview/download — text files only (PDFs open externally)
        st.subheader('File Preview')
        if filtered_files:
            file_names = [f.name for f in filtered_files]
            selected_name = st.selectbox('Select File to Preview', file_names, key='ai_file_sel')
            selected_path = ai_path / selected_name

            if selected_path.suffix.lower() == '.txt':
                try:
                    content = selected_path.read_text(encoding='utf-8', errors='replace')
                    st.text_area('Content', content, height=400, key='ai_preview')
                except Exception as e:
                    st.error(f'Cannot read file: {e}')
            elif selected_path.suffix.lower() in ('.pdf', '.docx'):
                with open(selected_path, 'rb') as fh:
                    st.download_button(
                        f'Download {selected_name}',
                        data=fh.read(),
                        file_name=selected_name,
                        key='ai_download'
                    )
            else:
                st.info('Preview not available for this file type.')

    ##########################################################################
    # SECTION RENDERER - CLAUDE WORKSPACE BROWSER
    ##########################################################################

    def render_claude_workspace(self):
        '''
        [Function]
        Read-only browser for the 00. Claude agent workspace. Lets the user
        view context files, prompts, workflows, and tool scripts directly in
        the dashboard without navigating the filesystem.
        '''
        st.header('Claude Workspace')

        claude_base = Path(__file__).parent.parent / '00. Claude'
        if not claude_base.exists():
            st.info('00. Claude workspace folder not found.')
            return

        # [CLAUDE] Subfolder tabs
        tab_context, tab_prompts, tab_workflows, tab_tools = st.tabs(
            ['Context', 'Prompts', 'Workflows', 'Tools']
        )

        folder_map = {
            'Context': claude_base / 'context',
            'Prompts': claude_base / 'prompts',
            'Workflows': claude_base / 'workflows',
            'Tools': claude_base / 'tools',
        }

        for tab, (label, folder) in zip(
            [tab_context, tab_prompts, tab_workflows, tab_tools],
            folder_map.items()
        ):
            with tab:
                if not folder.exists():
                    st.info(f'Folder not found: {folder}')
                    continue

                files = sorted([
                    f for f in folder.iterdir()
                    if f.is_file() and not f.name.startswith('.')
                ])

                if not files:
                    st.info(f'No files in {label} folder yet.')
                    continue

                file_names = [f.name for f in files]
                selected_name = st.selectbox(
                    f'{label} File', file_names, key=f'claude_{label}'
                )
                selected_path = folder / selected_name

                # [CLAUDE] Render Markdown files as formatted text; others as code
                ext = selected_path.suffix.lower()
                try:
                    content = selected_path.read_text(encoding='utf-8', errors='replace')
                    if ext == '.md':
                        st.markdown(content)
                    elif ext in ('.py', '.json', '.txt', '.csv'):
                        st.code(content, language='python' if ext == '.py' else 'text')
                    else:
                        st.text_area('Content', content, height=500, key=f'claude_preview_{label}')
                except Exception as e:
                    st.error(f'Cannot read {selected_name}: {e}')

    ##########################################################################
    # SECTION RENDERER - PORTFOLIO (Sharpe ratio calculator)
    ##########################################################################

    def render_portfolio(self):
        '''
        [Function]
        [NEW] Portfolio metrics page. User enters {ticker, dollars} rows in an
        editable grid; on Calculate the page pulls each ticker's price series
        from symbol_storage, computes annualized returns and the full daily-return
        covariance matrix, then derives per-ticker and portfolio Sharpe ratios.

        [Inputs]
        - Editable st.data_editor with columns:
            ticker (str)    — must match a CSV in 02. Inputs/A. Bars/<freq>/
            dollars (float) — dollar allocation; sets portfolio weight = $/total
        - Risk-free rate (annualized decimal) and lookback window (years).

        [Outputs]
        - Per-ticker table: ticker, weight, dollars, ann_return, ann_stdev, sharpe
        - Correlation heatmap of daily returns
        - Portfolio summary: total dollars, weighted return, portfolio stdev
          (sqrt(wᵀΣw) — covariance-based, accounts for diversification), Sharpe

        [Assumptions]
        - 252 trading days per year for stdev annualization; 365.25 calendar
          days for CAGR. Returns aligned to the intersection of all tickers'
          trading dates so covariance is computed on a common sample.
        '''
        st.header('Portfolio — Sharpe Ratio Calculator')
        st.caption(
            'Enter tickers and dollar allocations. Returns and the covariance '
            'matrix are computed from saved price bars. Portfolio stdev = '
            '√(wᵀΣw) — uses the full covariance matrix, not a naive weighted average.'
        )

        # ── Parameters ────────────────────────────────────────────────────────
        col_rf, col_yrs = st.columns(2)
        with col_rf:
            rf_rate = st.number_input(
                'Risk-free rate (annualized decimal)',
                min_value=0.0, max_value=0.20, value=0.045, step=0.005,
                format='%.4f', key='pf_rf'
            )
        with col_yrs:
            lookback_years = st.number_input(
                'Return lookback (years)',
                min_value=1, max_value=20, value=3, step=1, key='pf_lookback'
            )

        # ── Holdings input grid ───────────────────────────────────────────────
        # [PORTFOLIO] Seed with a few rows; user edits inline. data_editor returns
        # a DataFrame back, so we keep it persistent in session_state to survive reruns.
        # [CHANGE] Dropped 'stdev' column — stdev is now computed from price history.
        if 'pf_holdings' not in st.session_state:
            st.session_state['pf_holdings'] = pd.DataFrame({
                'ticker':  ['SPY', 'QQQ', 'TLT'],
                'dollars': [10000.0, 5000.0, 5000.0],
            })

        edited = st.data_editor(
            st.session_state['pf_holdings'],
            num_rows='dynamic',
            use_container_width=True,
            key='pf_editor',
            column_config={
                'ticker':  st.column_config.TextColumn('Ticker', required=True),
                'dollars': st.column_config.NumberColumn('Dollars ($)', min_value=0.0, format='$%.2f'),
            },
        )
        st.session_state['pf_holdings'] = edited

        if not st.button('Calculate Sharpe Ratios', key='pf_calc', type='primary'):
            return

        # ── Validate input ────────────────────────────────────────────────────
        df_in = edited.dropna(subset=['ticker', 'dollars']).copy()
        df_in['ticker'] = df_in['ticker'].astype(str).str.strip().str.upper()
        df_in = df_in[df_in['ticker'] != '']
        df_in = df_in.drop_duplicates(subset=['ticker'], keep='last')
        if df_in.empty:
            st.warning('Add at least one ticker with a dollar amount.')
            return

        total_dollars = float(df_in['dollars'].sum())
        if total_dollars <= 0:
            st.error('Total dollars must be positive.')
            return

        # ── Pull price series & build aligned daily-return panel ──────────────
        # [PORTFOLIO] Same loader as Equities — 02. Inputs/A. Bars/<freq>/<TICKER>.csv.
        cutoff = pd.Timestamp.today().normalize() - pd.DateOffset(years=int(lookback_years))
        close_series = {}
        missing = []
        for tkr in df_in['ticker']:
            df = self._load_series(self.symbol_storage, tkr)
            if df is None or 'close' not in df.columns or df.empty:
                missing.append(tkr)
                continue
            s = df.loc[df.index >= cutoff, 'close'].dropna()
            if len(s) < 2:
                missing.append(tkr)
                continue
            close_series[tkr] = s

        if missing:
            st.warning(f'Skipped (no price data in last {lookback_years}y): {", ".join(missing)}')
        if not close_series:
            st.error('No tickers had usable price data — check 02. Inputs/A. Bars/.')
            return

        # [PORTFOLIO] Concat → forward-align on calendar; pct_change → drop rows
        # where any ticker is NaN so covariance is computed on a common sample.
        prices = pd.concat(close_series, axis=1).sort_index()
        daily_returns = prices.pct_change().dropna(how='any')
        if len(daily_returns) < 2:
            st.error('Insufficient overlapping price history across tickers.')
            return

        tickers = list(daily_returns.columns)

        # [PORTFOLIO] CAGR per ticker — uses the original (unaligned) series so a
        # short-history ticker isn't penalized by overlap trimming for return calc.
        ann_returns = {}
        for tkr in tickers:
            s = close_series[tkr]
            n_days = (s.index[-1] - s.index[0]).days
            ann_returns[tkr] = (s.iloc[-1] / s.iloc[0]) ** (365.25 / n_days) - 1.0 if n_days > 0 else float('nan')

        # [PORTFOLIO] Annualized covariance matrix (Σ) from daily returns × 252.
        cov_annual = daily_returns.cov() * 252.0
        ann_stdev = (daily_returns.std() * (252.0 ** 0.5)).to_dict()

        # ── Re-base weights against tickers we actually loaded ────────────────
        loaded_dollars = df_in[df_in['ticker'].isin(tickers)].set_index('ticker')['dollars'].astype(float)
        weights = (loaded_dollars / loaded_dollars.sum()).reindex(tickers).values

        # ── Per-ticker results ────────────────────────────────────────────────
        results = pd.DataFrame({
            'ticker':     tickers,
            'dollars':    [float(loaded_dollars[t]) for t in tickers],
            'weight':     weights,
            'ann_return': [ann_returns[t] for t in tickers],
            'ann_stdev':  [ann_stdev[t] for t in tickers],
        })
        results['sharpe'] = (results['ann_return'] - rf_rate) / results['ann_stdev'].where(results['ann_stdev'] > 0)

        st.subheader('Per-Ticker Metrics')
        st.dataframe(
            results.style.format({
                'dollars':    '${:,.2f}',
                'weight':     '{:.2%}',
                'ann_return': '{:.2%}',
                'ann_stdev':  '{:.2%}',
                'sharpe':     '{:.3f}',
            }),
            use_container_width=True,
            hide_index=True,
        )

        # ── Correlation heatmap (reuses DataVisualization.heat_map like Equities) ──
        if len(tickers) >= 2:
            st.subheader('Daily Return Correlations')
            corr_matrix = daily_returns.corr().round(3)
            fig = self.viz.heat_map(df=corr_matrix, chart_title='Portfolio Holdings — Return Correlations')
            st.plotly_chart(fig, use_container_width=True)

        # ── Portfolio summary (covariance-based stdev) ────────────────────────
        # [PORTFOLIO] σ_p = √(wᵀ Σ w). Captures diversification — strictly ≤ the
        # naive weighted average of stdevs (equality only when all ρ=1).
        import numpy as np
        w = np.asarray(weights, dtype=float)
        port_variance = float(w @ cov_annual.values @ w)
        port_stdev    = port_variance ** 0.5 if port_variance > 0 else float('nan')
        port_return   = float((results['weight'] * results['ann_return']).sum())
        port_sharpe   = (port_return - rf_rate) / port_stdev if port_stdev and port_stdev > 0 else float('nan')

        st.subheader('Portfolio Summary')
        c1, c2, c3, c4 = st.columns(4)
        c1.metric('Total Allocation',  f'${float(loaded_dollars.sum()):,.0f}')
        c2.metric('Weighted Return',   f'{port_return:.2%}')
        c3.metric('Portfolio Stdev',   f'{port_stdev:.2%}')
        c4.metric('Portfolio Sharpe',  f'{port_sharpe:.3f}')

    ##########################################################################
    # SECTION RENDERERS - SCREENERS (top-level nav sub-pages)
    ##########################################################################

    def _render_screeners_momentum(self):
        '''
        [Function]
        Renders the Momentum screener sub-page (top-level Screeners nav).
        Shows high/near-high/low/near-low breakout CSVs with a run button.
        '''
        st.header('Screeners — Momentum')

        screener_base = Path(self.config.get(
            'screeners_output_file_path', '02. Outputs/A. Screeners'
        ))
        screener_script = str(Path(__file__).parent / 'a0_screener.py')

        self._render_screener_folder(
            label='Momentum',
            folder=screener_base / '01. Momentum',
            key_prefix='top_scr_mom',
            run_label='Run Screener (Momentum + Gainers/Losers)',
            run_script=screener_script,
            run_key='top_scr_run_mom'
        )

    def _render_screeners_gainers_losers(self):
        '''
        [Function]
        Renders the Gainers & Losers screener sub-page (top-level Screeners nav).
        Shows top gainers and top losers CSVs with a run button.
        '''
        st.header('Screeners — Gainers & Losers')

        screener_base = Path(self.config.get(
            'screeners_output_file_path', '02. Outputs/A. Screeners'
        ))
        screener_script = str(Path(__file__).parent / 'a0_screener.py')

        self._render_screener_folder(
            label='Gainers & Losers',
            folder=screener_base / '02. Gainers & Losers',
            key_prefix='top_scr_gl',
            run_label='Run Screener (Momentum + Gainers/Losers)',
            run_script=screener_script,
            run_key='top_scr_run_gl'
        )

    def _render_screeners_atr(self):
        '''
        [Function]
        Renders the ATR (Average True Range) screener sub-page (top-level Screeners nav).
        Shows ATR% ranked results with a dedicated run button for the ATR screener.
        '''
        st.header('Screeners — ATR (Average True Range)')

        st.caption(
            'ATR% = Average True Range ÷ Price. Ranks stocks by volatility relative '
            'to price level. Higher ATR% = wider daily ranges relative to the stock price.'
        )

        screener_base = Path(self.config.get(
            'screeners_output_file_path', '02. Outputs/A. Screeners'
        ))
        screener_script = str(Path(__file__).parent / 'a0_screener.py')

        self._render_screener_folder(
            label='ATR',
            folder=screener_base / '03. ATR',
            key_prefix='top_scr_atr',
            run_label='Run ATR Screener',
            run_script=screener_script,
            run_key='top_scr_run_atr'
        )

    def _render_screeners_ma(self, period: int):
        '''
        [Function]
        Renders a Moving Average screener sub-page (top-level Screeners nav).
        Shows above/below/crossover CSVs for the given MA period.

        [Parameters]
        - period: MA window (50 or 200)
        '''
        st.header(f'Screeners — {period}-Day Moving Average')

        st.caption(
            f'Distance% = (Price − MA{period}) ÷ MA{period} × 100. '
            f'Positive = above MA (bullish). Negative = below MA (bearish). '
            f'Crossed Above/Below = price crossed the MA within the last 5 sessions.'
        )

        screener_base = Path(self.config.get(
            'screeners_output_file_path', '02. Outputs/A. Screeners'
        ))
        screener_script = str(Path(__file__).parent / 'a0_screener.py')
        folder_name = '04. MA50' if period == 50 else '05. MA200'

        self._render_screener_folder(
            label=f'MA{period}',
            folder=screener_base / folder_name,
            key_prefix=f'top_scr_ma{period}',
            run_label=f'Run MA{period} Screener',
            run_script=screener_script,
            run_key=f'top_scr_run_ma{period}'
        )

    ##########################################################################
    # MAIN RENDER - SIDEBAR NAVIGATION + PAGE DISPATCH
    ##########################################################################

    def render(self):
        '''
        [Function]
        Main entry point for the Streamlit dashboard. Sets up the page config,
        top-of-body navigation, and dispatches to section renderers based on user
        selection. This replaces the linear if/else flow of a10_backtest_research.py
        with an interactive, navigable interface.

        [Layout]
        Navigation lives in the main body at the top — not the sidebar.
        - Left narrow column: vertical option_menu (Controls / Market Data / Research)
        - Right wider column: horizontal option_menu for sub-pages within the selection
        - Below the nav row: full-width content rendered by the selected renderer
        '''

        # [RENDER] Sidebar — vertical top-level navigation
        with st.sidebar:
            st.title('Research Dashboard')
            st.divider()

            # [NAV L1] Vertical primary navigation in sidebar
            # [CHANGE 1] Removed: "Hedge Fund Research Platform" caption, v2.0 version
            # label, and the Open in Browser link — all clutter with no functional value.
            # [CHANGE] Added 'Portfolio' as new L1 section between Screeners and Research.
            # 'Research' kept for Backtest (and future testing tools); Screeners is the
            # canonical place to view screener output (de-duplicated from Research).
            top_section = option_menu(
                menu_title=None,
                options=['Controls', 'Market Data', 'Screeners', 'Portfolio', 'Research'],
                icons=['gear-fill', 'graph-up', 'funnel', 'pie-chart-fill', 'search'],
                default_index=0,
                orientation='vertical',
                key='top_nav',
                styles={
                    'container': {'padding': '4px 0px', 'margin': '0px'},
                    'nav-link': {'font-size': '13px', 'padding': '8px 12px'},
                    'nav-link-selected': {'font-weight': '700'},
                }
            )

        # [NAV L2] Horizontal sub-page selector at top of body — options change per top_section.
        # [CHANGE] Market Data now uses st.tabs inside render_market_data() — no sub-nav here.
        # [CHANGE] Research no longer has Screeners sub-page (moved fully to top-level Screeners),
        # so Research renders Backtest directly with no sub-nav.
        # [CHANGE] Portfolio is a single page with no sub-nav.
        sub_page = None
        if top_section == 'Controls':
            sub_page = option_menu(
                menu_title=None,
                options=['Inputs & Pipeline', 'Data Catalog', 'Bootstrap'],
                icons=['sliders', 'table', 'cloud-download'],
                default_index=0,
                orientation='horizontal',
                key='sub_nav_controls',
                styles={
                    'container': {'padding': '0px', 'margin': '0px'},
                    'nav-link': {'font-size': '13px', 'padding': '8px 14px'},
                    'nav-link-selected': {'font-weight': '700'},
                }
            )
        elif top_section == 'Screeners':
            sub_page = option_menu(
                menu_title=None,
                options=['Momentum', 'Gainers & Losers', 'ATR', 'MA 50', 'MA 200'],
                icons=['arrow-up-circle', 'arrows-expand', 'activity', 'graph-up', 'graph-up-arrow'],
                default_index=0,
                orientation='horizontal',
                key='sub_nav_screeners',
                styles={
                    'container': {'padding': '0px', 'margin': '0px'},
                    'nav-link': {'font-size': '13px', 'padding': '8px 14px'},
                    'nav-link-selected': {'font-weight': '700'},
                }
            )
        elif top_section == 'Market Data':
            sub_page = 'Market Data'   # [CHANGE] Single-page renderer dispatches via st.tabs
        elif top_section == 'Portfolio':
            sub_page = 'Portfolio'     # [CHANGE] Single-page renderer for new Portfolio section
        else:  # Research → only Backtest now
            sub_page = 'Backtest'

        st.divider()

        # [RENDER] Dispatch map — sub_page → renderer; content renders full-width below nav.
        # [CHANGE] Removed individual Market Data sub-page entries (GDP/Labor/...) since
        # render_market_data() handles them all via st.tabs in one page render.
        # [CHANGE] Removed 'Screeners' (the duplicated Research → Screeners renderer).
        # [CHANGE] Added 'Portfolio' → render_portfolio.
        renderer_map = {
            'Inputs & Pipeline':  self.render_inputs,
            'Data Catalog':       self.render_data_catalog,
            'Bootstrap':          self.render_bootstrap,
            'Market Data':        self.render_market_data,
            'Backtest':           self.render_backtest,
            'Portfolio':          self.render_portfolio,
            # [SCREENERS] Top-level Screeners nav sub-pages
            'Momentum':           self._render_screeners_momentum,
            'Gainers & Losers':   self._render_screeners_gainers_losers,
            'ATR':                self._render_screeners_atr,
            'MA 50':              lambda: self._render_screeners_ma(50),
            'MA 200':             lambda: self._render_screeners_ma(200),
        }

        renderer_map[sub_page]()


#######################################################################################
# STREAMLIT - MAIN ENTRY POINT
#######################################################################################

# [MAIN] st.set_page_config must be the first Streamlit command called.
# wide layout maximizes chart real estate; collapsed sidebar keeps focus on charts.
st.set_page_config(
    page_title='Research Dashboard',
    layout='wide',
    initial_sidebar_state='expanded'
)

# [MAIN] Cache the config so it's only loaded once per session, not on every rerun.
# get_backtest_config() reads inputs.xlsx which involves file I/O — caching avoids
# re-reading on every sidebar interaction.
@st.cache_data
def load_config():
    return get_backtest_config()

# [MAIN] Initialize config. If inputs.xlsx is open in Excel, this will fail gracefully
# with an error message rather than crashing the app.
try:
    config = load_config()
except PermissionError:
    st.error('Please close inputs.xlsx and refresh the page.')
    st.stop()
except Exception as e:
    st.error(f'Failed to load configuration: {e}')
    st.stop()

# [MAIN] Instantiate the dashboard and render. The class constructor sets up
# DataStorage instances; the render() method handles all Streamlit UI.
dashboard = StreamlitResearchDashboard(config)
dashboard.render()

