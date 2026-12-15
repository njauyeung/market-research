from _config import *
from bs4 import BeautifulSoup
from collections import defaultdict
import datetime as dt
from docx import Document
from docx.shared import Pt
from fredapi import Fred
from google import genai
from google.genai import types
from ibapi.client import *
from ibapi.wrapper import *
from ibapi.contract import Contract
import json
import logging
import os
import pandas as pd
from pathlib import Path
import random
import re
import requests
import sys
import shutil
from threading import Event, Lock
from time import sleep
import time
import uuid
import warnings
import yfinance as yf

'''
[Purpose]
The purpose of this file is to source financial data from various data providers and
store and load the data using the DataStorage and DataLoader classes. The sourced data
classes include the following:
- TradeApp: IBKR TWS API connection for live and historical data
- YahooFinanceTickers: yfinance connection for historical data
- EconomicData: Economic data sourced from various providers including:
    > FRED: Federal Reserve Economic Data API
    > BLS: Bureau of Labor Statistics
    > BoC: Bank of Canada
- AlternativeData: Alternative data sourced from various providers including:
    > CNBC: Fear & Greed Index
- SECEdgar: SEC EDGAR request class to collect fundamental data from symbols

[Data Storage]
- DataStorage: This class manages the storage and renaming of data pulled

[Data Loading]
- DataLoader: This class loads data from the various sources of data in the environment
'''

#######################################################################################
#DATA - CONFIGURATION
#######################################################################################

def get_backtest_config():

    '''
    [Function]
    Configures the inputs and output paths of the Backtest Engine. This function
    utilizes an input.xlsx file to configure the inputs and outputs. This is located
    in the specified filepath below

    [Returns]
    Dictionary with the required inputs and output paths for the Backtest as follows

    (MAPPING)
    - prompt_mapping: AI mapping of the prompts
    - context_mapping: AI mapping of the context
    - economic_mapping: Mapping of the economic data series
    - alternative_mapping: Mapping of the alternative data series
    - financial_mapping: Mapping of the financial line items

    (DATA SERIES)
    - requested_symbols: Symbols for the backtest in format
        > {ticker: frequency}
    - requested_economic_data: pd.DataFrame of Series IDs
    - requested_alternative_data: pd.DataFrame of Alternative Data
    - requested_fred_series: FRED series requested in format
        > {series_id: {series_name: series_name, frequency: frequency}}
    - requested_bls_series: BLS series requested in format
        > {series_id: {series_name: series_name, frequency: frequency}}
    - requested_boc_series: BOC series requested in format
        > {series_id: {series_name: series_name, frequency: frequency}}

    (INPUTS)
    - pull_symbol_data: Boolean selection to pull symbol data
    - pull_economic_data: Boolean selection to pull economic data
    - pull_financial_data: Boolean selection to pull symbol financial data
    - pull_insider_data: Boolean selection to pull insider data
    - pull_alternative_data: Boolean selection to pull alternative data
    - gemini_prompt_run: Boolean selection to run Gemini research
    - backtest_run: Boolean selection to run the backtest
    - momentum_screener_run: Boolean selection to run the momentum screener
    - gainers_losers_screener_run: Boolean selection to run the gainers/losers screener
    - strategy_selected: Selected strategy for the backtest
    - initial_capital: Initialized capital for the backtest portfolio
    - period_start_date: Start date for data pull
    - requested_look_back: IBKR-specific lookback period for symbols
    - requested_bars: IBKR-specific bars for symbols
    - model_temperature: AI model temperature selected
    - model_selected: AI model selected for API

    (SAVE OUTPUT)
    - metadata_file_path: Filepath for metadata
    - symbol_output_file_path: Filepath for saved OHLCV symbol data
    - financial_output_file_path: Filepath for saved financial data
    - insider_save_file_path: Filepath for saved insider data
    - screeners_output_file_path: Filepath for saved screener outputs
        > momentum_screeners_output_file_path: Momentum
    - output_file_path: Filepath for saved outputs
    - ai_api_output_path: Filepath for saving AI API responses
    '''

    ##########################################################################
    #CONFIGURATION - FILE PATH
    ##########################################################################
    #region

    base_url_path = Path(__file__).parent.parent

    input_file_path = base_url_path / '02. Inputs' / 'inputs.xlsx'

    try:
        #CONFIGURATION - WARNINGS SUPPRESSION
        warnings.filterwarnings(
            'ignore',
            message='Data Validation extension is not supported and will be removed',
            category=UserWarning,
            module='openpyxl'
        )
        
        input_file = pd.read_excel(
            input_file_path,
            sheet_name=None
        )
    
    except PermissionError:
        print('PermissionError: Please close input.xlsx file')
        sys.exit(1)

    #endregion

    ##########################################################################
    #CONFIGURATION - INPUT SHEETS & MAPPING
    ##########################################################################
    #region

    #CONFIGURATION - INPUTS
    inputs_sheet = input_file['inputs']

    #CONFIGURATION - SERIES
    requested_symbols_sheet = input_file['symbols']
    requested_economic_data_sheet = input_file['economic_series']
    requested_alternative_data_sheet = input_file['alternative_series']
    # [OPTIONS] options_series sheet retained for legacy reference but is no longer used for ticker selection

    #CONFIGURATION - OPTIONS
    options_sheet = input_file['options']
    financial_options_sheet = input_file['financial_options']

    #CONFIGURATION - MAPPING
    prompt_mapping = input_file['prompt_inputs']
    context_mapping = input_file['context_inputs']
    economic_mapping = input_file['economic_mapping']
    alternative_mapping = input_file['alternative_mapping']
    financial_mapping = input_file['financial_mapping']

    #endregion

    ##########################################################################
    #CONFIGURATION - DATA
    ##########################################################################
    #region

    requested_symbols = {
        ticker: 'daily'
        for ticker in requested_symbols_sheet['ticker']
    }

    requested_fred_series = {
        row['series_id']: {
            'series_name': row['series_name'],
            'frequency': row['frequency']
        }
        for _, row in requested_economic_data_sheet.loc[
            requested_economic_data_sheet['source'] == 'fred'
        ].iterrows()
    }
    
    requested_bls_series = {
        row['series_id']: {
            'series_name': row['series_name'],
            'frequency': row['frequency']
        }
        for _, row in requested_economic_data_sheet.loc[
            requested_economic_data_sheet['source'] == 'bls'
        ].iterrows()
    }

    requested_boc_series = {
        row['series_id']: {
            'series_name': row['series_name'],
            'frequency': row['frequency']
        }
        for _, row in requested_economic_data_sheet.loc[
            requested_economic_data_sheet['source'] == 'boc'
        ].iterrows()
    }

    requested_alternative_data = {
        row['series_id']: {
            'series_name':  row['series_name'],
            'frequency':    row['frequency'],
            'source':       row['source'],
            # [USA SPENDING] extra routing params — present only for source == 'usas' rows
            'spending_group':   row.get('spending_group', 'fiscal_year'),
            'award_type_codes': row.get('award_type_codes', ''),
            'agency_name':      row.get('agency_name', ''),
            'value_field':      row.get('value_field', 'aggregated_amount'),
        }
        for _, row in requested_alternative_data_sheet.iterrows()
    }

    # [OPTIONS] Ticker universe for options chain and IV pulls — mirrors the symbols sheet.
    requested_options_tickers = list(requested_symbols_sheet['ticker'].dropna())

    # Build requested_usda_series from economic_series where source == 'usda'.
    # Each entry carries the NASS API parameters needed by USDAData.get_usda_data().
    requested_usda_series = {}
    for _, row in requested_economic_data_sheet.loc[
        requested_economic_data_sheet['source'] == 'usda'
    ].iterrows():
        sid = row.get('series_id')
        if not sid or pd.isna(sid):
            continue
        requested_usda_series[sid] = {
            'series_name':       row.get('series_name', sid),
            'frequency':         row.get('frequency', 'annual'),
            'commodity_desc':    row.get('commodity_desc', ''),
            'statisticcat_desc': row.get('statisticcat_desc', ''),
            'unit_desc':         row.get('unit_desc', ''),
            'agg_level_desc':    row.get('agg_level_desc', 'NATIONAL'),
            'freq_desc':         row.get('freq_desc', 'ANNUAL'),
        }

    #endregion

    ##########################################################################
    #CONFIGURATION - INPUTS
    ##########################################################################
    #region

    input_options = (
        inputs_sheet
            .set_index('input_options')['input_selections']
            .to_dict()
    )

    #CONFIGURATION - INPUTS - DATA PULL
    pull_symbol_data = input_options['pull_symbol_data']
    pull_economic_data = input_options['pull_economic_data']
    pull_financial_data = input_options['pull_financial_data']
    pull_insider_data = input_options['pull_insider_data']
    pull_alternative_data = input_options['pull_alternative_data']
    # [POLYMARKET] Safe fallback — key does not exist in inputs.xlsx yet;
    # add row pull_polymarket_data / Yes|No to the inputs sheet to activate
    pull_polymarket_data = input_options.get('pull_polymarket_data', 'No')
    # [USA SPENDING] Safe fallback — activated by the pull_usa_spending_data row
    pull_usa_spending_data = input_options.get('pull_usa_spending_data', 'No')
    # [USA SPENDING AWARDS] Safe fallback — activated by pull_usa_spending_awards row
    pull_usa_spending_awards = input_options.get('pull_usa_spending_awards', 'No')
    # [OPTIONS] Safe fallback — activated by adding rows to inputs sheet
    pull_options_data = input_options.get('pull_options_data', 'No')
    pull_volatility_data = input_options.get('pull_volatility_data', 'No')

    #CONFIGURATION - INPUTS - BACKTEST
    gemini_prompt_run = input_options['gemini_prompt_run']
    backtest_run = input_options['backtest_run']
    strategy_selected = input_options['strategy_selected']
    momentum_screener_run = input_options['momentum_screener_run']
    gainers_losers_screener_run = input_options['gainers_losers_screener_run']
    # [SCREENERS] Safe fallback — rows added to inputs.xlsx by run_atr_screener workflow
    atr_screener_run = input_options.get('atr_screener_run', 'No')
    ma_50_screener_run = input_options.get('ma_50_screener_run', 'No')
    ma_200_screener_run = input_options.get('ma_200_screener_run', 'No')
    initial_capital = input_options['initial_capital']

    #CONFIGURATION - INPUTS - MODELS
    model_temperature = input_options['model_temperature']
    model_selected = input_options['model_selected']

    #CONFIGURATION - INPUTS - DATA DATES
    period_start_date = (
        pd.to_datetime(input_options['period_start_date'])
        .strftime('%Y-%m-%d')
    )

    requested_look_back = input_options['requested_look_back']
    requested_bars = input_options['requested_bars']

    #endregion

    ##########################################################################
    #CONFIGURATION - OUTPUTS
    ##########################################################################    
    #region

    mapping_save_path = (
        options_sheet
            .set_index('bar')['save_path']
            .to_dict()
    )

    metadata_file_path = (
        base_url_path 
        / '02. Inputs' 
        / '0. Metadata'
        / 'series_registry.json'
    )

    symbol_save_file_path = (
        base_url_path 
        / '02. Inputs' 
        / 'A. Bars' 
        / mapping_save_path[requested_bars]
    )

    economic_save_file_path = (
        base_url_path 
        / '02. Inputs' 
        / 'B. Economic Data'
    )

    financial_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'C. Fundamentals'
    )

    insider_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'C.1 Insiders'
    )

    alternative_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'D. Alternative Data'
    )

    # [POLYMARKET] Output folder — created automatically by DataStorage.mkdir
    polymarket_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'E. Polymarket'
    )

    # [POLYMARKET HISTORY] Daily time-series subfolder per market
    polymarket_history_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'E. Polymarket'
        / 'history'
    )

    usda_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'B. Economic Data'
        / '00. USDA'
    )

    # [USA SPENDING] Output folder — created automatically by DataStorage.mkdir
    usa_spending_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'D. Alternative Data'
        / '00. USA Spending'
    )

    # [OPTIONS CHAIN] Daily snapshot archive — one CSV per ticker
    options_chain_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'A.1. Options'
        / '18. 1-Day Bars'
    )

    # [IMPLIED VOLATILITY] Daily IV time-series — one CSV per ticker
    implied_volatility_save_file_path = (
        base_url_path
        / '02. Inputs'
        / 'A.2. Volatility'
        / '18. 1-Day Bars'
    )

    output_file_path = base_url_path / '02. Outputs'
    screeners_output_file_path = output_file_path / 'A. Screeners'
    ai_api_output_path = output_file_path / 'B. AI'
    backtest_output_file_path = output_file_path / 'C. Backtest'
    momentum_screeners_output_file_path = screeners_output_file_path / '01. Momentum'
    gainers_losers_screeners_output_file_path = screeners_output_file_path / '02. Gainers & Losers'
    atr_screeners_output_file_path = screeners_output_file_path / '03. ATR'
    ma_50_screeners_output_file_path = screeners_output_file_path / '04. MA50'
    ma_200_screeners_output_file_path = screeners_output_file_path / '05. MA200'
    iv_atr_screener_output_file_path = screeners_output_file_path / '07. IV ATR'
    iv_high_screener_output_file_path = screeners_output_file_path / '08. IV High'

    #endregion

    return {
        #CONFIGURATION - OUTPUT - MAPPING
        'prompt_mapping': prompt_mapping,
        'context_mapping': context_mapping,
        'economic_mapping': economic_mapping,
        'alternative_mapping': alternative_mapping,
        'financial_mapping': financial_mapping,

        #CONFIGURATION - OUTPUT - DATA SERIES
        'requested_symbols': requested_symbols,
        'requested_economic_data': requested_economic_data_sheet,
        'requested_alternative_data': requested_alternative_data,
        'requested_fred_series': requested_fred_series,
        'requested_bls_series': requested_bls_series,
        'requested_boc_series': requested_boc_series,
        'requested_usda_series': requested_usda_series,     # [USDA]

        #CONFIGURATION - OUTPUT - INPUTS - NON VISUALIZATION
        'pull_symbol_data': pull_symbol_data,
        'pull_economic_data': pull_economic_data,
        'pull_financial_data': pull_financial_data,
        'pull_insider_data': pull_insider_data,
        'pull_alternative_data': pull_alternative_data,
        'pull_polymarket_data': pull_polymarket_data,      # [POLYMARKET]
        'pull_usa_spending_data': pull_usa_spending_data,     # [USA SPENDING]
        'pull_usa_spending_awards': pull_usa_spending_awards,  # [USA SPENDING AWARDS]
        'pull_options_data': pull_options_data,            # [OPTIONS CHAIN]
        'pull_volatility_data': pull_volatility_data,      # [IMPLIED VOLATILITY]
        'requested_options_tickers': requested_options_tickers,  # [OPTIONS]
        'gemini_prompt_run': gemini_prompt_run,
        'backtest_run': backtest_run,
        'momentum_screener_run': momentum_screener_run,
        'gainers_losers_screener_run': gainers_losers_screener_run,
        'atr_screener_run': atr_screener_run,
        'ma_50_screener_run': ma_50_screener_run,
        'ma_200_screener_run': ma_200_screener_run,
        'strategy_selected': strategy_selected,
        'initial_capital': initial_capital,
        'period_start_date': period_start_date,
        'requested_look_back': requested_look_back,
        'requested_bars': requested_bars,
        'model_temperature': model_temperature,
        'model_selected': model_selected,

        #CONFIGURATION - OUTPUTS - SAVE OUTPUT
        'metadata_file_path': metadata_file_path,
        'symbol_save_file_path': symbol_save_file_path,
        'economic_save_file_path': economic_save_file_path,
        'financial_save_file_path': financial_save_file_path,
        'insider_save_file_path': insider_save_file_path,
        'alternative_save_file_path': alternative_save_file_path,
        'polymarket_save_file_path': polymarket_save_file_path,            # [POLYMARKET]
        'usa_spending_save_file_path': usa_spending_save_file_path,        # [USA SPENDING]
        'polymarket_history_save_file_path': polymarket_history_save_file_path,  # [POLYMARKET HISTORY]
        'usda_save_file_path': usda_save_file_path,                              # [USDA]
        'options_chain_save_file_path': options_chain_save_file_path,           # [OPTIONS CHAIN]
        'implied_volatility_save_file_path': implied_volatility_save_file_path, # [IMPLIED VOLATILITY]
        'output_file_path': output_file_path,
        'backtest_output_file_path': backtest_output_file_path,
        'screeners_output_file_path': screeners_output_file_path,
        'ai_api_output_path': ai_api_output_path,
        'momentum_screeners_output_file_path': momentum_screeners_output_file_path,
        'gainers_losers_screeners_output_file_path': gainers_losers_screeners_output_file_path,
        'atr_screeners_output_file_path': atr_screeners_output_file_path,
        'ma_50_screeners_output_file_path': ma_50_screeners_output_file_path,
        'ma_200_screeners_output_file_path': ma_200_screeners_output_file_path,
        'iv_atr_screener_output_file_path': iv_atr_screener_output_file_path,
        'iv_high_screener_output_file_path': iv_high_screener_output_file_path
    }

#######################################################################################
#DATA - JSON I/O MANAGER
#######################################################################################

class JSONIOManager:

    # [FIX 2026-07-04] Class-level throttle for the stale temp-file purge in _write
    _last_orphan_purge = 0.0

    def _read(
        self,
        path,
        retries=10,
        delay=0.3
    ):

        '''
        [Function]
        Reads the metadata file

        [Parameters]
        - retries: Number of retries
        - delay: Delay between retries

        [Returns]
        Python dictionary with the metadata
        '''

        path = Path(path)
        if not path.exists():
            return {}

        for i in range(retries):
            # [FIX 2026-07-04] The read copy is now always removed via finally.
            # Previously an exception between copy2 and unlink leaked one
            # '.readcopy' file per failed read (9,400+ orphans accumulated).
            # Also removed the stray space in the temp filename.
            read_copy = path.with_name(f'{path.stem}_{uuid.uuid4().hex}.readcopy')
            try:
                shutil.copy2(path, read_copy)

                with read_copy.open('r', encoding='utf-8') as f:
                    data = json.load(f)

                return data

            except (PermissionError, json.JSONDecodeError, FileNotFoundError):
                if i == retries - 1:
                    raise
                sleep(delay)

            finally:
                try:
                    read_copy.unlink(missing_ok=True)
                except OSError:
                    pass
        
    def _safe_replace(
        self,
        src,
        dst,
        retries = 10,
        delay = 0.5
    ):
        '''
        [Function]
        Safely retries to replace the source file to the destination file

        [Parameters]
        - src: Source file path
        - dst: Destination file path
        - retries: Number of retries
        - delay: Delay between retries
        '''

        for i in range(retries):
            try:
                src.replace(dst)
                return
            except PermissionError:
                if i == retries - 1:
                    backup = dst.with_name(
                        f"{dst.stem}_backup_{int(time.time())}.json"
                    )
                    shutil.copy2(src, backup)
                    src.unlink(missing_ok=True)
                    # [FIX 2026-07-04] This fallback previously failed SILENTLY,
                    # leaving the destination stale while the fresh state sat in a
                    # backup file nobody read. Surface it so the daily log shows it.
                    print(
                        f'JSONIOManager: WARNING - could not replace {dst.name} '
                        f'after {retries} attempts; latest state saved to '
                        f'{backup.name} - destination is STALE'
                    )
                    return

                sleep(delay)

    def _write(
        self,
        path,
        data
    ):
        
        '''
        [Function]
        Writes the metadata file by firstly creating a temporary file to update and
        writing the final file to the metadata
        '''

        tmp = path.with_name(f'{path.stem}_{uuid.uuid4().hex}.tmp')
        with tmp.open('w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, sort_keys=True)

        self._safe_replace(tmp, path)

        # [FIX 2026-07-04] Best-effort purge of stale temp artifacts (.tmp /
        # .readcopy) left behind by crashed or killed runs — these had built up
        # to ~9,400 orphan files (~196 MB) in 0. Metadata/. Throttled to once
        # per hour per process; only files older than 1 day are removed.
        now_ts = time.time()
        if now_ts - JSONIOManager._last_orphan_purge > 3600:
            JSONIOManager._last_orphan_purge = now_ts
            for pattern in (f'{path.stem}_*.tmp', f'{path.stem}_*.readcopy'):
                for stale in path.parent.glob(pattern):
                    try:
                        if now_ts - stale.stat().st_mtime > 86400:
                            stale.unlink()
                    except OSError:
                        pass

    def write_all(
        self,
        path: str,
        data: dict
    ):
        '''
        [Function]
        Safely writes the full JSON object to disk. Uses atomic write to prevent
        corruption

        [Parameters]
        - path: Path to write
        - data: Data to write
        '''

        path = Path(path)
        self._write(
            path=path,
            data=data
        )

    def get_all(
        self,
        path
    ):
        return self._read(path=path)
    
    def update_all(
        self, 
        path,
        data
    ):
        self._write(
            path=path,
            data=data
        )

#######################################################################################
#DATA - API KEY MANAGER
#######################################################################################

class APIKeyManager:

    def __init__(
        self,
        json_io_manager: JSONIOManager,
        service: str,
        key_ids: list[str],
        daily_limit: int,
        minute_limit: int = 60,
        path: str | Path = Path(__file__).parent.parent
            / "02. Inputs"
            / "0. Metadata"
            / "api_key_manager.json"
    ):
        
        '''
        [Function]
        Initializes the API key list

        [Parameters]
        - json_io_manager: JSON Read/Write Class
        - service: The type of service calling the API Key
        - key_ids: List of API Keys
        - daily_limit: Daily Limit per Key
        - minute_limit: Minute Limit per Key
        - metadata_storage: Store the API Key calls in a JSON file
        '''

        self.json_io_manager = json_io_manager
        self.service = service
        self.key_ids = [str(k) for k in key_ids]
        self.daily_limit = daily_limit
        self.minute_limit = minute_limit
        self.path = Path(path)
        self.lock = Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._load_or_init()

    def _today(self):
        '''
        [Function]
        Returns today's date in format YYYY-MM-DD
        '''

        return pd.Timestamp.now(tz='US/Eastern').strftime('%Y-%m-%d')

    def _load_or_init(self):

        '''
        [Function]
        Loads or initializes the metadata for the day
        '''

        today = self._today()
        data = self.json_io_manager.get_all(path=self.path) or {}
        changed = False

        #API KEY MANAGER - INITIALIZE NEW DATE IF MISSING
        if today not in data:
            data[today] = {}
            changed = True

        #API KEY MANAGER - INITIALIZE SERVICE IF MISSING
        if self.service not in data[today]:
            data[today][self.service] = {
                k: {
                    'daily_count': 0,
                    'minute_count': 0,
                    'minute_start': time.time()
                }
                for k in self.key_ids
            }
            changed = True

        self.data = data

        #API KEY MANAGER - WRITE IF CHANGES OCCUR
        if changed:
            self.json_io_manager.update_all(path=self.path, data=data)

    def get_key(self):

        '''
        [Function]
        Selects API Key to use based on usage limits

        [Returns]
        - available_key: Selected key to use based on stored data
        '''

        wait_start = None

        while True:

            with self.lock:

                today = self._today()
                service_data = self.data[today][self.service]
                now = time.time()

                available_key = None
                daily_exhausted = True

                for k in self.key_ids:

                    key_data = service_data[k]

                    #RESET MINUTE WINDOW
                    if now - key_data['minute_start'] >= 60:
                        key_data['minute_start'] = now
                        key_data['minute_count'] = 0
                    
                    daily_ok = key_data['daily_count'] < self.daily_limit
                    minute_ok = key_data['minute_count'] < self.minute_limit

                    if daily_ok:
                        daily_exhausted = False

                    if daily_ok and minute_ok:
                        available_key = k
                        break

                if available_key:
                    return available_key
                
                if daily_exhausted:
                    raise RuntimeError(
                        f'APIKeyManager: {self.service.upper()} Daily API Quota exhausted - Exiting'
                    )

            #START WAIT TIMER
            if wait_start is None:
                wait_start = time.time()

            elapsed = int(time.time() - wait_start)

            if elapsed % 10 == 0: #PRINT EVERY 10 SECONDS
                print(
                    f'APIKeyManager: {self.service.upper()} Minute API Quota exhaused '
                    f'- Waiting {elapsed}s...'
                )

            time.sleep(1)

    def register_call(self, key_id):
        '''
        [Function]
        Registers an API call by increasing the counter of the call
        '''

        with self.lock:

            today = self._today()

            if key_id not in self.data[today][self.service]:
                raise KeyError(f'APIKeyManager: Unknown API Key: {key_id}')
            
            key_data = self.data[today][self.service][key_id]
            key_data['daily_count'] += 1
            key_data['minute_count'] += 1

            self.json_io_manager.update_all(path=self.path, data=self.data)

#######################################################################################
#DATA - METADATA
#######################################################################################

class MetadataStorage:
    '''
    [Class]
    Metadata Class for storing the latest updates of the classes in a JSON file

    [Description]
    Integrates with the DataStorage class and should be pulled with the DataLoader
    Class for when to make updates to the data
    '''

    def __init__(
        self,
        json_io_manager: JSONIOManager,
        path: str | Path = Path(__file__).parent.parent
        / "02. Inputs"
        / "0. Metadata"
        / "series_registry.json"
    ):
        
        self.json_io_manager = json_io_manager
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

        if not self.path.exists():
            self.json_io_manager._write(path=self.path, data={})

    def _date_to_str(
        self,
        value
    ):
        
        if value is None:
            return None
        
        #PANDAS TIMESTAMP OR DATETIME
        if hasattr(value, 'to_pydatetime'):
            value = value.to_pydatetime()

        if isinstance(value, (dt.datetime, dt.date)):
            return value.strftime('%Y-%m-%d')
        
        return str(value)

    def get(
        self,
        series_id
    ):
        
        '''
        [Function]
        Returns the metadata for one series and returns None if it doesn't exist
        '''
        try:
            return self.json_io_manager._read(path=self.path).get(series_id)
        except Exception as e:
            print(f'MetadataStorage: Read Failed {e}')
            return None

    def reset_metadata_run_state(
        self,
        uid: str
    ):
        '''
        [Function]
        Clears all run-state fields so series can be re-pulled cleanly

        [Parameters]
        - uid: UID of the series in the metadata
        '''

        with self._lock:
            data = self.json_io_manager._read(path=self.path)

            if uid in data:
                del data[uid]

            self.json_io_manager._write(path=self.path, data=data)

    def update_metadata_run_state(
        self,
        uid: str,
        last_error: str,
        last_pull_rows: int = 0,
        status: str = None,                  # 'active' | 'delisted' | 'no_options' | 'error'
        consecutive_empty_pulls: int = None  # ADDED: rolling strike counter; None = don't touch
    ):
        '''
        [Function]
        Updates the defined metadata with the details of the latest data pull IF there
        is an unsuccessfull or no pull scenario

        [Parameters]
        - uid: Registry key for the series
        - last_pull_rows: Number of rows pulled in the last update
        - last_error: Last error message if any
        - status: Optional lifecycle status — only written when explicitly passed
        - consecutive_empty_pulls: Strike counter for empty/no-data runs; resets to 0 on
            a successful pull (via update_metadata); only written when explicitly passed
        '''

        with self._lock:
            data = self.json_io_manager._read(path=self.path)

            entry = data.get(uid, {})

            entry.update({
                'last_updated': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
                'last_error': last_error,
                'last_pull_rows': last_pull_rows
            })

            if status is not None:
                entry['status'] = status

            # ADDED: persist strike counter — only update when caller explicitly provides it
            if consecutive_empty_pulls is not None:
                entry['consecutive_empty_pulls'] = consecutive_empty_pulls

            data[uid] = entry

            self.json_io_manager._write(path=self.path, data=data)

    def update_metadata(
        self,
        data,
        uid,
        type,
        series_id,
        source,
        frequency,
        first_observation_date,
        last_observation_date,
        last_pull_rows,
        last_error,
        storage_path
    ):
        
        '''
        [Function]
        Updates the defined metadata with the details of the latest data pull IF there
        is a successful pull

        [Parameters]
        - data: Metadata file to update
        - series_id: Series ID of the data
        - source: Source of the data
        - frequency: Frequency of the data updates
        - first_observation_date: First observation date in the series
        - last_observation_date: Last observation date in the series
        - last_pull_rows: Number of rows pulled in the last update
        - last_error: Last error message if any
        - storage_path: Storage path of the series
        '''

        with self._lock:
            data = self.json_io_manager._read(path=self.path)

            # [FIX 2026-07-04] Merge into the existing entry instead of replacing it.
            # Replacement silently dropped provider routing params patched into the
            # registry (award_type_codes, agency_name, spending_group, value_field,
            # usda params) — the root cause of the 21 broken USAS entries whose
            # daily runs fell back to default params after every bootstrap.
            entry = data.get(uid, {})
            entry.update({
                'series_id': series_id,
                'source': source,
                'frequency': frequency,
                'type': type,
                'first_observation_date': self._date_to_str(first_observation_date),
                'last_observation_date': self._date_to_str(last_observation_date),
                'last_updated': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
                'last_pull_rows': last_pull_rows,
                'last_error': last_error,
                'storage_path': storage_path,
                'status': 'active',               # new data written → series is live
                'consecutive_empty_pulls': 0      # ADDED: any successful pull resets the strike counter
            })
            data[uid] = entry

            self.json_io_manager._write(path=self.path, data=data)

#######################################################################################
#DATA - IBKR TWS API
#######################################################################################

class TradeApp(EWrapper, EClient):
    '''
    [Class]
    TradeApp for Interfacing w/ IBKR TWS API

    [Description]
    Inherits EWrapper and EClient from IBKR TWS API
    '''

    def __init__(self):
        EClient.__init__(self, self)

        self.next_order_id = None

        #BASIC DATA - TICKER
        self.historical_data = {}
        self.hist_data_event = {}

        #BASIC DATA - OPTIONS
        self.option_data = {}
        self.option_contract_details = {}

    #EWRAPPER FUNCTIONS - HISTORICAL DATA
    def historicalData(self, reqId, bar):
        self.historical_data.setdefault(reqId, []).append({
            'date': bar.date,
            'open': bar.open,
            'high': bar.high,
            'low': bar.low,
            'close': bar.close,
            'volume': bar.volume
        })

    #EWRAPPER FUNCTIONS - OPTIONS GREEKS DATA
    def tickOptionComputation(
        self,
        reqId,
        tickType,
        impliedVol,
        delta,
        optPrice,
        pvDividend,
        gamma,
        vega,
        theta,
        undPrice
    ):
        '''
        [Function]
        Delivers real-time option greeks and IV data after requested market data
        '''

        if reqId not in self.option_data:
            self.option_data[reqId] = {}

        self.option_data[reqId].update({
            'impliedVol': impliedVol,
            'delta': delta,
            'gamma': gamma,
            'vega': vega,
            'theta': theta,
            'optionPrice': optPrice,
            'underlyingPrice': undPrice
        })

    #EWRAPPER UFNCTIONS - OPTIONS CHAIN DATA
    def securityDefinitionOptionParameter(
        self,
        reqId,
        exchange,
        underlyingConId,
        tradingClass,
        multiplier,
        expirations,
        strikes
    ):
        '''
        [Function]
        EWrapper Client Method for Storing Option Chain Results per reqId
        '''

        self.option_contract_details['expirations'] = list(expirations)
        self.option_contract_details['strikes'] = list(strikes)

    #EWRAPPER FUNCTIONS - HISTORICAL DATA END
    def historicalDataEnd(self, reqId, start, end):
        self.hist_data_event[reqId].set()

    #EWRAPPER FUNCTIONS - ORDER IDS
    def nextValidId(self, orderId: int):
        print("NextValidId:", orderId)
        self.next_order_id = orderId

    #CUSTOM FUNCTIONS - REQUEST OPTION CHAIN & EXPIRIES
    def req_option_chain(self, symbol):
        '''
        [Function]
        Requests available option strikes & expirations for a given
        underlying. Populates data via 'securityDefinitionOptionParameter'
        '''
        req_id = self.get_next_valid_id()

        self.reqSecDefOptParams(
            reqId = req_id,
            underlyingSymbol=symbol,
            futFopExchange='',
            underlyingSecType='STK',
            underlyingConId=0
        )

    #CUSTOM FUNCTIONS - GET IV TERM STRUCTURE
    def get_iv_term_structure(self, symbol):
        '''
        [Function]
        Returns a dictionary mapping ooption expiry dates to average
        implied volatilities for all options we currently have data for

        [Output Format]
        {
            '20250117': 0.245,
            '20250221': 0.233,
            ...
        }
        '''

        iv_term_structure = {}

        #IV TERM STRUCTURE - LOOP THROUGH ALL OPTION DATA
        for reqId, data in self.option_data.items():
            contract_info = self.option_contract_details.get(reqId, {})
            if contract_info.get('tradingClass') != symbol:
                continue

            expiry = contract_info.get('expirations')[0]
            implied_vol = data.get('impliedVol')
            if implied_vol is None:
                continue

            iv_term_structure.setdefault(expiry, []).append(implied_vol)

        return iv_term_structure

    #CUSTOM FUNCTIONS - INCREMENT NEXT ORDER ID
    def get_next_valid_id(self):
        valid_order_id = self.next_order_id
        self.next_order_id += 1
        return valid_order_id

    #CUSTOM FUNCTION - CREATING CONTRACT OBJECT
    def create_contract_object(
        self,
        symbol,  
        contract_currency = 'USD',
        contract_exchange = 'SMART'  
    ):
        contract = Contract()
        contract.symbol = symbol
        contract.secType = 'STK'
        contract.currency = contract_currency
        contract.exchange = contract_exchange
        return contract
    
    #CUSTOM FUNCTION - CREATING OPTION CONTRACT OBJECT
    def create_option_contract(
        self,
        symbol,
        expiry,
        strike,
        right,
        contract_exchange = 'SMART',
        contract_currency = 'USD',
        multiplier = '100'
    ):
        contract = Contract()
        contract.symbol = symbol
        contract.secType = 'OPT'
        contract.exchange = contract_exchange
        contract.lastTradeDateOrContractMonth = expiry #YYYYMMDD
        contract.strike = strike
        contract.right = right #'C' or 'P'
        contract.currency = contract_currency
        contract.multiplier = multiplier
        return contract
    
    #CUSTOM FUNCTION - GET HISTORICAL DATA
    def get_historical_df(
        self,
        contract,
        duration,
        bar_size,
        what_to_show = 'ADJUSTED_LAST'
    ):

        reqId = self.get_next_valid_id()
        self.hist_data_event[reqId] = Event()

        self.reqHistoricalData(
            reqId = reqId,
            contract = contract,
            endDateTime = '',
            durationStr = duration,
            barSizeSetting = bar_size,
            whatToShow = what_to_show,
            useRTH = 1,
            formatDate = 2,
            keepUpToDate = False,
            chartOptions = []
        )

        #WAIT FOR IBKR TO FINISH SENDING DATA
        self.hist_data_event[reqId].wait(timeout = 30)

        #CONVERT TO DATAFRAME
        df = pd.DataFrame(self.historical_data.pop(reqId, []))

        return df

#######################################################################################
#DATA - POLYMARKET API
#######################################################################################

class Polymarket:
    '''
    [Class]
    Polymarket API Client for Prediction Market Data

    [Description]
    Interfaces with the Polymarket Gamma API and CLOB API to retrieve prediction
    market contracts and their implied probabilities. No authentication is required
    for read operations.

    [Sources]
    - Gamma API:  https://gamma-api.polymarket.com  (market search & metadata)
    - CLOB API:   https://clob.polymarket.com       (order book & price history)
    '''

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
        self.api_key_manager = api_key_manager
        self.gamma_base_url = 'https://gamma-api.polymarket.com'
        self.clob_base_url = 'https://clob.polymarket.com'

    ##########################################################################
    #POLYMARKET - MARKET SEARCH & METADATA (GAMMA API)
    ##########################################################################

    def get_markets(
        self,
        keyword: str = None,
        active: bool = True,
        closed: bool = False,
        limit: int = 100,
        offset: int = 0,
        order: str = 'liquidityNum',
        ascending: bool = False,
        api_write: bool = True
    ) -> pd.DataFrame:
        '''
        [Function]
        Returns a list of Polymarket prediction markets via the Gamma API,
        sorted by the specified field. Each row corresponds to one binary
        YES/NO contract.

        [Parameters]
        - keyword: Reserved for caller-side filtering only — the Gamma API
                   does NOT support server-side keyword/text search. Pass a
                   keyword here and filter the returned DataFrame on the
                   `question` column yourself, or use load_polymarket_data()
                   in DataLoader which does this automatically.
        - active: Filter to only active (live) markets; default True
        - closed: Include closed (resolved) markets; default False
        - limit: Number of markets to return per request; default 100
        - offset: Pagination offset; default 0
        - order: API sort field; default 'liquidityNum' (highest on-book
                 liquidity first). Use 'volumeNum' to sort by total volume.
                 The default is intentional: macro/financial markets carry
                 the deepest liquidity and surface at the top.
        - ascending: Sort direction; default False (descending)
        - api_write: Boolean for writing API call to APIKeyManager; default True

        [Returns]
        - df: pd.DataFrame with the following columns:
            > condition_id          (str):   Unique market identifier (hex string)
            > question              (str):   Human-readable question for the contract
            > end_date              (str):   Market resolution date (ISO-8601 UTC)
            > start_date            (str):   Market open date (ISO-8601 UTC)
            > created_at            (str):   Record creation timestamp (ISO-8601 UTC)
            > active                (bool):  Whether the market is currently live
            > closed                (bool):  Whether the market has been resolved
            > yes_price             (float): Current implied probability of YES (0-1)
            > no_price              (float): Current implied probability of NO (0-1)
            > last_trade_price      (float): Most recent executed trade price (0-1)
            > one_day_price_change  (float): 24h price change in probability points
            > best_bid              (float): Best resting bid on the order book (0-1)
            > best_ask              (float): Best resting ask on the order book (0-1)
            > spread                (float): best_ask - best_bid (bid-ask spread)
            > volume                (float): Cumulative trading volume (USD)
            > volume_24hr           (float): Rolling 24-hour trading volume (USD)
            > liquidity             (float): Current on-book liquidity (USD)
            > description           (str):   Full market description text
            > slug                  (str):   URL slug identifier
            > resolution_source     (str):   Source URL used for market resolution
        '''

        #POLYMARKET - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        params = {
            'active': str(active).lower(),
            'closed': str(closed).lower(),
            'limit': limit,
            'offset': offset,
            'order': order,
            'ascending': str(ascending).lower()
        }

        # NOTE: keyword is intentionally NOT added to params — the Gamma API
        # silently ignores it. Filtering is applied client-side in DataLoader.

        url = f'{self.gamma_base_url}/markets'
        r = requests.get(url, params=params)
        r.raise_for_status()

        #POLYMARKET - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        data = r.json()

        if not data:
            return pd.DataFrame()

        rows = []
        for market in data:
            #PARSE outcomePrices — stored as JSON string e.g. '["0.73", "0.27"]'
            raw_prices = market.get('outcomePrices', '[]')
            try:
                prices = json.loads(raw_prices) if isinstance(raw_prices, str) else raw_prices
                yes_price = float(prices[0]) if len(prices) > 0 else None
                no_price  = float(prices[1]) if len(prices) > 1 else None
            except (ValueError, IndexError):
                yes_price, no_price = None, None

            rows.append({
                'condition_id':         market.get('conditionId'),
                'question':             market.get('question'),
                'end_date':             market.get('endDate'),
                'start_date':           market.get('startDate'),        # [EXPANDED] market open date
                'created_at':           market.get('createdAt'),        # [EXPANDED] record creation timestamp
                'active':               market.get('active'),
                'closed':               market.get('closed'),
                'yes_price':            yes_price,
                'no_price':             no_price,
                'last_trade_price':     float(market.get('lastTradePrice', 0) or 0),    # [EXPANDED] last executed trade
                'one_day_price_change': float(market.get('oneDayPriceChange', 0) or 0), # [EXPANDED] 24h prob change
                'best_bid':             float(market.get('bestBid', 0) or 0),            # [EXPANDED] order book best bid
                'best_ask':             float(market.get('bestAsk', 0) or 0),            # [EXPANDED] order book best ask
                'spread':               float(market.get('spread', 0) or 0),             # [EXPANDED] bid-ask spread
                'volume':               float(market.get('volume', 0) or 0),
                'volume_24hr':          float(market.get('volume24hr', 0) or 0),         # [EXPANDED] rolling 24h volume
                'liquidity':            float(market.get('liquidity', 0) or 0),
                'description':          (market.get('description') or '').strip(),       # [EXPANDED] full description
                'slug':                 market.get('slug', ''),                          # [EXPANDED] URL slug
                'resolution_source':    market.get('resolutionSource', ''),              # [EXPANDED] resolution URL
            })

        df = pd.DataFrame(rows)
        return df

    ##########################################################################
    #POLYMARKET - SINGLE MARKET DETAIL (CLOB API)
    ##########################################################################

    def get_market(
        self,
        condition_id: str,
        api_write: bool = True
    ) -> dict:
        '''
        [Function]
        Returns full detail for a single Polymarket contract by its condition ID
        via the CLOB API.

        [Parameters]
        - condition_id: Unique market hex identifier (from get_markets column)
        - api_write: Boolean for writing API call to APIKeyManager; default True

        [Returns]
        - data: dict with full CLOB market record including:
            > condition_id (str):   Market identifier
            > question     (str):   Market question
            > tokens       (list):  YES/NO token objects each with:
                - token_id   (str): CLOB token identifier used for price queries
                - outcome    (str): 'Yes' or 'No'
            > active       (bool):  Market live status
            > closed       (bool):  Market resolved status
            > end_date_iso (str):   Resolution date (ISO-8601)
        '''

        #POLYMARKET - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        url = f'{self.clob_base_url}/markets/{condition_id}'
        r = requests.get(url)
        r.raise_for_status()

        #POLYMARKET - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        return r.json()

    ##########################################################################
    #POLYMARKET - HISTORICAL PRICE / PROBABILITY (CLOB API)
    ##########################################################################

    def get_price_history(
        self,
        token_id: str,
        interval: str = '1d',
        start_date: str = None,
        end_date: str = None,
        api_write: bool = True
    ) -> pd.DataFrame:
        '''
        [Function]
        Returns the historical implied probability (price) for a single token
        (YES or NO side) using the CLOB prices-history endpoint.

        Obtain token_id from get_market() -> data['tokens'][0]['token_id']

        [Parameters]
        - token_id:   CLOB token identifier for the YES or NO side of a contract
        - interval:   Candle interval — '1m' | '1h' | '1d' | '1w' | '1mo' | 'all'
                      Default: '1d'
        - start_date: Start date string in format YYYY-MM-DD; optional
        - end_date:   End date string in format YYYY-MM-DD; optional
        - api_write:  Boolean for writing API call to APIKeyManager; default True

        [Returns]
        - df: pd.DataFrame with the following columns:
            > date  (datetime): UTC timestamp of the candle
            > price (float):    Implied probability of the outcome (0-1)
        '''

        #POLYMARKET - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        params = {
            'market': token_id,
            'interval': interval
        }

        #CONVERT DATE STRINGS TO UNIX TIMESTAMPS IF PROVIDED
        if start_date:
            params['startTs'] = int(
                dt.datetime.strptime(start_date, '%Y-%m-%d').timestamp()
            )
        if end_date:
            params['endTs'] = int(
                dt.datetime.strptime(end_date, '%Y-%m-%d').timestamp()
            )

        url = f'{self.clob_base_url}/prices-history'
        r = requests.get(url, params=params)
        r.raise_for_status()

        #POLYMARKET - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        data = r.json()
        history = data.get('history', [])

        if not history:
            return pd.DataFrame(columns=['date', 'price'])

        df = pd.DataFrame(history)
        #RENAME CLOB FIELDS TO INTERNAL CONVENTIONS
        df = df.rename(columns={'t': 'date', 'p': 'price'})
        df['date'] = pd.to_datetime(df['date'], unit='s', utc=True).dt.tz_localize(None)
        df['price'] = pd.to_numeric(df['price'], errors='coerce')
        df = df[['date', 'price']].dropna()
        df = df.sort_values('date').reset_index(drop=True)

        return df

#######################################################################################
#DATA - YAHOO FINANCE API
#######################################################################################

class YahooFinanceTickers:

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
        self.api_key_manager = api_key_manager

    def get_ticker_data(
        self,
        start_date,
        end_date,
        symbol,
        api_write = True
    ):
        
        '''
        [Function]
        Serves as an alternative to IBKR for pulling daily OHLCV data for
        stock tickers, as IBKR can only pull based on lookback periods

        This file is intended to pull daily OHLCV data from the yfinance 
        library based on tickers selected and saves the data in the 
        filepath specified

        [Parameters]
        - start_date: Start date of data - takes YYYY-MM-DD in a string
        - end_date: End date of data - takes YYYY-MM-DD in a string
        - symbol: Tickers requested in a list
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - df: pd.DataFrame containing the downloaded Yahoo Finance data
            > date = index
        '''

        #YFINANCE - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        ticker = yf.Ticker(symbol)
        df = ticker.history(
            start=start_date,
            end=end_date,
            interval='1d',
            auto_adjust=True
        )

        if df.empty:
            return None

        #YFINANCE -LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        df.index = pd.to_datetime(df.index).tz_localize(None)
        df.index.name = 'date'

        df.columns = [c.lower() for c in df.columns]

        numeric_cols = [
            'open',
            'high',
            'low',
            'close',
            'volume',
            'dividends',
            'stock splits'
        ]

        for col in numeric_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')
        
        df = df.dropna(subset=['open', 'high', 'low', 'close', 'volume'])

        return df

    # ── NEW METHOD: get_implied_volatility ────────────────────────────────────
    def get_implied_volatility(
        self,
        symbol: str,
        expiration: str = None,
        api_write: bool = True
    ) -> dict:

        '''
        [Function]
        Pulls the implied volatility for the underlying ticker.

        Primary source: ticker.info['impliedVolatility'] — yfinance's 30-day
        near-ATM IV estimate. If unavailable, falls back to computing ATM IV
        from the nearest expiration options chain (closest strike to spot price).

        [Parameters]
        - symbol: Ticker symbol — str (e.g. "AAPL")
        - expiration: Optional expiration date "YYYY-MM-DD" used only in the
            fallback ATM chain path. If None, the nearest available expiry is used.
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - result: dict with keys:
            > ticker             (str)
            > implied_volatility (float | None)
            > source             (str)  — "info" | "atm_chain_fallback" | "unavailable"
            > expiration_used    (str | None)
            > spot_price         (float | None)
        '''

        # YFINANCE — OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        ticker = yf.Ticker(symbol)

        # PRIMARY PATH: pull IV directly from ticker.info.
        # 'impliedVolatility' is populated by Yahoo for equities with active
        # options markets, representing the 30-day near-ATM IV as a decimal.
        info = ticker.info
        iv = info.get('impliedVolatility')  # float or None

        # YFINANCE — LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        if iv is not None:
            return {
                'ticker': symbol.upper(),
                'implied_volatility': float(iv),
                'source': 'info',
                'expiration_used': None,
                'spot_price': None
            }

        # FALLBACK PATH: compute ATM IV from the nearest options chain.
        # Triggered when info['impliedVolatility'] is missing (ETFs, thin
        # markets, or data gaps). Finds the strike nearest to spot and returns
        # that contract's IV as a proxy for the underlying IV.
        expirations = ticker.options  # tuple of available expiry date strings

        if not expirations:
            return {
                'ticker': symbol.upper(),
                'implied_volatility': None,
                'source': 'unavailable',
                'expiration_used': None,
                'spot_price': None
            }

        # Select expiration: use the argument if valid, else use nearest
        expiry = expiration if expiration in expirations else expirations[0]

        # Pull spot price from last available close for ATM strike selection
        hist = ticker.history(period='5d', interval='1d', auto_adjust=True)
        spot = float(hist['Close'].dropna().iloc[-1]) if not hist.empty else None

        chain = ticker.option_chain(expiry)
        calls = chain.calls

        if spot is not None and not calls.empty:
            # Find the row index of the strike closest to current spot
            atm_idx = (calls['strike'] - spot).abs().idxmin()
            iv_atm = float(calls.loc[atm_idx, 'impliedVolatility'])
        elif not calls.empty:
            # No spot available — use median IV across all strikes
            iv_atm = float(calls['impliedVolatility'].median())
        else:
            iv_atm = None

        return {
            'ticker': symbol.upper(),
            'implied_volatility': iv_atm,
            'source': 'atm_chain_fallback',
            'expiration_used': expiry,
            'spot_price': spot
        }

    # ── NEW METHOD: get_options_chain ─────────────────────────────────────────
    def get_options_chain(
        self,
        symbol: str,
        expiration: str = None,
        option_type: str = 'both',
        api_write: bool = True
    ) -> pd.DataFrame:

        '''
        [Function]
        Pulls the full options chain for a given ticker and expiration date.
        Returns a normalized DataFrame with strike, price, bid, ask, implied
        volatility, volume, open interest, and option type per contract.

        [Parameters]
        - symbol: Ticker symbol — str (e.g. "AAPL")
        - expiration: Expiration date "YYYY-MM-DD". If None or not found in
            available expirations, defaults to the nearest expiry.
        - option_type: Filter for contract side — str
            > 'calls' — calls only
            > 'puts'  — puts only
            > 'both'  — full chain (default)
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - df: pd.DataFrame with columns:
            > ticker, expiration, option_type, strike, last_price,
              bid, ask, implied_volatility, volume, open_interest,
              in_the_money, contract_symbol
        '''

        # YFINANCE — OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        ticker = yf.Ticker(symbol)

        # Retrieve all listed expiration dates for this ticker
        expirations = ticker.options  # tuple of "YYYY-MM-DD" strings

        if not expirations:
            return pd.DataFrame()

        # Select expiration: use the argument if valid, else fall back to nearest
        expiry = expiration if expiration in expirations else expirations[0]

        # ticker.option_chain(expiry) returns a namedtuple with .calls and .puts,
        # each a DataFrame using yfinance's native column schema.
        chain = ticker.option_chain(expiry)

        # YFINANCE — LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        def _normalize(df: pd.DataFrame, label: str) -> pd.DataFrame:
            '''Renames yfinance columns to standard schema and tags option_type.'''
            if df.empty:
                return pd.DataFrame()

            # Reset to a clean integer index so scalar column assignments below
            # align correctly with subsequent Series assignments from df columns.
            df = df.reset_index(drop=True)
            out = pd.DataFrame(index=df.index)   # BUG FIX: init with df's index
            out['ticker']             = symbol.upper()
            out['expiration']         = expiry
            out['option_type']        = label

            # Strike price of the contract
            out['strike']             = pd.to_numeric(df['strike'], errors='coerce')

            # Last traded price of the contract
            out['last_price']         = pd.to_numeric(df['lastPrice'], errors='coerce')

            # Current bid and ask
            out['bid']                = pd.to_numeric(df['bid'], errors='coerce')
            out['ask']                = pd.to_numeric(df['ask'], errors='coerce')

            # IV as a decimal — yfinance returns this pre-scaled (0.30 = 30%)
            out['implied_volatility'] = pd.to_numeric(df['impliedVolatility'], errors='coerce')

            # Daily volume for the contract
            out['volume']             = pd.to_numeric(df['volume'], errors='coerce')

            # Number of outstanding open contracts
            out['open_interest']      = pd.to_numeric(df['openInterest'], errors='coerce')

            # Boolean: True if contract is currently in-the-money
            out['in_the_money']       = df['inTheMoney'].astype(bool)

            # Full OCC contract symbol (e.g. "AAPL250425C00200000")
            out['contract_symbol']    = df['contractSymbol'].astype(str)

            return out.reset_index(drop=True)

        frames = []
        if option_type in ('calls', 'both'):
            frames.append(_normalize(chain.calls, 'call'))
        if option_type in ('puts', 'both'):
            frames.append(_normalize(chain.puts, 'put'))

        # BUG FIX: an expiry with no calls and no puts gives two empty, column-less
        # frames; sorting their concat raised KeyError('option_type') and lost the
        # whole ticker's snapshot. Drop empty frames so that expiry is just skipped.
        frames = [f for f in frames if not f.empty]
        if not frames:
            return pd.DataFrame()

        # Concatenate calls and puts, sort by type then ascending strike
        df = pd.concat(frames, ignore_index=True)
        df = df.sort_values(['option_type', 'strike']).reset_index(drop=True)

        return df

#######################################################################################
#DATA - SEC EDGAR - FINANCIAL DATA
#######################################################################################

class SECEdgar:
    def __init__(
        self,
        sec_headers,
        api_key_manager: APIKeyManager
    ):

        self.api_key_manager = api_key_manager
        self.sec_headers = sec_headers
        self.sec_cik_url = 'https://www.sec.gov'
        self.sec_base_url = 'https://data.sec.gov'

        # [FIX 2026-08-20] company_tickers.json maps EVERY public company's
        # ticker->CIK in one file that doesn't change mid-run. get_cik_from_ticker()
        # used to re-fetch this whole file on every single call — under a
        # multi-threaded bulk pull (e.g. 5,906 tickers, 5 workers) that's
        # thousands of redundant fetches of the same large static file, and SEC's
        # rate limiter starts returning 429 Too Many Requests, cascading into
        # failures for nearly every ticker. Confirmed live 2026-08-20: an insider
        # backfill "completed" in 849s across 5,906 tickers with the run's own
        # error counter showing 0 — but only 7 tickers actually got real data;
        # everything else silently failed via 429s that update_series() absorbs
        # internally without raising. Fetch once, cache in memory, reuse.
        self._ticker_cik_cache = None
        self._ticker_cik_lock = Lock()

    def get_cik_from_ticker(
        self,
        ticker: str,
        api_write = True
    ) -> str:

        '''
        [Function]
        Obtains the CIK from the ticker passed for requesting data in SEC Edgar

        [Parameters]
        - ticker: Requested ticker for CIK
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - cik_string: Returns the CIK for the ticker selected
        '''

        #SEC - POPULATE THE TICKER->CIK CACHE ONCE (THREAD-SAFE, DOUBLE-CHECKED)
        if self._ticker_cik_cache is None:
            with self._ticker_cik_lock:
                if self._ticker_cik_cache is None:
                    key_id = self.api_key_manager.get_key()

                    url = f'{self.sec_cik_url}/files/company_tickers.json'
                    r = requests.get(url, headers=self.sec_headers)
                    r.raise_for_status()

                    if api_write:
                        self.api_key_manager.register_call(key_id)

                    companies = r.json()
                    self._ticker_cik_cache = {
                        company['ticker'].upper(): str(company['cik_str']).zfill(10)
                        for company in companies.values()
                    }

        cik_string = self._ticker_cik_cache.get(ticker.upper())
        if cik_string is None:
            raise ValueError(f'Ticker {ticker} not found')
        return cik_string
    
    def get_company_filings(
        self,
        cik: str,
        api_write = True
    ) -> pd.DataFrame:
        
        '''
        [Function]
        Obtains the Company Filings from the CIK Passed

        [Parameters]
        - cik: Requested CIK ticker
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - 
        '''       

        #SEC - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        url = f'{self.sec_base_url}/submissions/CIK{cik}.json'
        r = requests.get(url, headers=self.sec_headers)
        r.raise_for_status()

        #SEC - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        data = r.json()
        recent = data['filings']['recent']

        df = pd.DataFrame(recent)

        #BUILD ACCESSION-BASED FILING URL
        df['accessionNumber'] = df['accessionNumber'].str.replace('-', '')
        df['filing_url'] = (
            'https://www.sec.gov/Archives/edgar/data/'
            + str(int(cik))
            + '/'
            + df['accessionNumber']
            + '/'
            + df['primaryDocument']
        )

        return df
    
    def get_filing_types_by_ticker(
        self,
        ticker: str
    ) -> pd.DataFrame:
        
        cik = self.get_cik_from_ticker(ticker)
        filings_df = self.get_company_filings(cik)

        return filings_df
    
    def get_company_facts(
        self,
        cik: str,
        api_write = True
    ) -> dict:
        
        '''
        [Function]
        Pull all XRBL facts for a company

        [Parameters]
        - cik: Requested CIK ticker
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - response: Returns the XBRL facts for a company    
        '''

        #SEC - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        url = f'{self.sec_base_url}/api/xbrl/companyfacts/CIK{cik}.json'
        r = requests.get(url, headers=self.sec_headers)
        r.raise_for_status()
        response = r.json()

        #SEC - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)        

        return response
    
    def company_facts_df(
        self,
        data: json
    ):
        '''
        [Function]
        Converts company facts JSON to a DataFrame

        [Parameters]
        - data: JSON data from get_company_facts

        [Returns]
        - df: pd.DataFrame of Results
        '''

        rows = []
        facts = data.get('facts', {})

        for taxonomy, taxonomy_facts in facts.items():
            for concept, concept_data in taxonomy_facts.items():
                label = concept_data.get('label')
                description = concept_data.get('description')

                for unit, values in concept_data.get('units', {}).items():
                    for v in values:
                        rows.append({
                            'cik': data.get('cik'),
                            'entity': data.get('entityName'),
                            'taxonomy': taxonomy,
                            'concept': concept,
                            'label': label,
                            'description': description,
                            'value': v.get('val'),
                            'unit': unit,
                            'period_start_date': v.get('start'),
                            'period_end_date': v.get('end'),
                            'year': v.get('fy'),
                            'period': v.get('fp'),
                            'form': v.get('form'),
                            'date': v.get('filed')
                        })

        df = pd.DataFrame(rows)

        if df.empty:
            return df
        
        df['period_start_date'] = pd.to_datetime(df['period_start_date'], errors='coerce')
        df['period_end_date'] = pd.to_datetime(df['period_end_date'], errors='coerce')
        df['date'] = pd.to_datetime(df['date'], errors='coerce')
        df['value'] = pd.to_numeric(df['value'], errors='coerce')
        df = df.set_index('date')
        df = df.sort_index(ascending=True)
        
        return df

    def get_insider_transactions(
        self,
        ticker: str,
        form_types: list = None,
        start_date: str = None,
        api_write = True
    ):
        '''
        [Function]
        Pulls insider transactions or beneficial ownership filings for a given ticker.
        Supports Form 3/4/5 (insider transactions) and SC 13D/13G (beneficial ownership).

        [Parameters]
        - ticker: Ticker symbol of the company
        - form_types: List of SEC form types to filter for
            > Default: None -> defaults to ['3', '4', '5']
            > For beneficial ownership: ['SC 13D', 'SC 13D/A', 'SC 13G', 'SC 13G/A']
            > Can combine both: ['3', '4', '5', 'SC 13D', 'SC 13G']
        - start_date: str 'YYYY-MM-DD' — [FIX 2026-08-18] only filings strictly
          AFTER this date are fetched/parsed. Without this, every call re-fetches
          and re-parses a ticker's ENTIRE filing history from scratch — harmless
          for a one-time bootstrap, but an unbounded, ever-growing cost for daily
          incremental updates (confirmed live: a full historical pull can take
          minutes per ticker; across ~5,900 tickers daily that's a 24h+ run that
          never finishes). None = full history (bootstrap/backfill use case).
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - results_df: pd.DataFrame of the results
            > Form 3/4/5 columns: ticker, form_type, insider_name, transaction_date,
              transaction_type, shares, price, ownership_type
            > SC 13D/G columns: ticker, form_type, filing_date, reporting_person,
              shares_beneficially_owned, percent_of_class, type_of_reporting_person,
              filing_url
        '''

        #SEC - DEFAULT FORM TYPES TO FORMS 3/4/5 IF NOT SPECIFIED
        if form_types is None:
            form_types = ['3', '4', '5']

        #SEC - CLASSIFY FORM TYPES INTO PARSING CATEGORIES
        insider_forms = {'3', '4', '5'}
        ownership_forms = {'SC 13D', 'SC 13D/A', 'SC 13G', 'SC 13G/A'}

        requested_insider = [f for f in form_types if f in insider_forms]
        requested_ownership = [f for f in form_types if f in ownership_forms]

        cik = self.get_cik_from_ticker(ticker)
        records = []

        #SEC - INSIDER FORMS (3/4/5): USE SUBMISSIONS ENDPOINT + XML PARSING
        if requested_insider:
            key_id = self.api_key_manager.get_key()

            submissions_url = f'https://data.sec.gov/submissions/CIK{cik}.json'
            r = requests.get(submissions_url, headers=self.sec_headers)
            r.raise_for_status()
            filings = r.json()

            if api_write:
                self.api_key_manager.register_call(key_id)

            recent = filings['filings']['recent']
            df = pd.DataFrame(recent)
            df = df[df['form'].isin(requested_insider)]

            # [FIX 2026-08-18] INCREMENTAL WINDOW. 'recent' is already newest-first
            # from SEC, so if we're only after what's new since start_date, the
            # paginated 'files' pages (by definition strictly OLDER than 'recent')
            # can never contain anything newer — skip them entirely rather than
            # re-fetching a ticker's whole filing archive to answer "anything new
            # today?" This is what turns the daily incremental check back into a
            # cheap, bounded call instead of an unbounded full-history re-pull.
            if start_date is not None:
                df = df[df['filingDate'] > start_date]

            #SEC - ALSO PULL OLDER FILINGS FROM PAGINATED FILES (IF ANY) —
            # only for a full/backfill pull (start_date is None); an incremental
            # check never needs these, see note above.
            older_files = filings['filings'].get('files', []) if start_date is None else []
            for file_entry in older_files:
                try:
                    sleep(0.15)
                    key_id = self.api_key_manager.get_key()

                    older_url = f'https://data.sec.gov/submissions/{file_entry["name"]}'
                    older_r = requests.get(older_url, headers=self.sec_headers)
                    older_r.raise_for_status()

                    if api_write:
                        self.api_key_manager.register_call(key_id)

                    older_data = older_r.json()
                    older_df = pd.DataFrame(older_data)
                    older_df = older_df[older_df['form'].isin(requested_insider)]
                    df = pd.concat([df, older_df], ignore_index=True)

                except requests.exceptions.RequestException as e:
                    print(f'[SEC] Failed to fetch older filings {file_entry.get("name")}: {e}')
                    continue

            for _, row in df.iterrows():
                accession = row['accessionNumber'].replace('-', '')
                # [FIX 2026-08-18] SEC's submissions.json 'primaryDocument' field for
                # Form 3/4/5 is the XSLT-rendered HTML VIEWER path (e.g.
                # "xslF345X03/wf-form4_....xml" — human-readable, despite the .xml
                # extension), not the underlying structured XML. The true raw XML
                # sits one level up, directly under the accession folder with just
                # the filename. Confirmed live: fetching the un-stripped path
                # returns 200 but parses to zero rptOwnerName/nonDerivativeTransaction
                # matches every time (an HTML page, not XML) — this silently
                # produced empty results for every Form 3/4/5 pull that ever ran.
                doc = row['primaryDocument'].rsplit('/', 1)[-1]
                form = row['form']

                filing_url = (
                    f"https://www.sec.gov/Archives/edgar/data/"
                    f"{int(cik)}/{accession}/{doc}"
                )

                try:
                    #SEC - RATE LIMIT (SEC ENFORCES 10 REQ/SEC)
                    sleep(0.15)

                    #SEC - OBTAIN THE KEY FROM MAPPING
                    key_id = self.api_key_manager.get_key()

                    xml_r = requests.get(filing_url, headers=self.sec_headers)
                    xml_r.raise_for_status()

                    if api_write:
                        self.api_key_manager.register_call(key_id)

                except requests.exceptions.RequestException as e:
                    print(f'[SEC] Failed to fetch filing {filing_url}: {e}')
                    continue

                soup = BeautifulSoup(xml_r.content, 'xml')
                owner = soup.find('rptOwnerName')
                trans = soup.find_all('nonDerivativeTransaction')

                for t in trans:
                    record = {
                        'ticker': ticker,
                        'form_type': form,
                        'insider_name': owner.text if owner else None,
                        'transaction_date': self._safe_xml_text(
                            t, 'transactionDate', 'value'),
                        'transaction_type': self._safe_xml_text(
                            t, 'transactionCoding', 'transactionCode'),
                        'shares': self._safe_xml_text(
                            t, 'transactionAmounts', 'transactionShares', 'value'),
                        'price': self._safe_xml_text(
                            t, 'transactionAmounts', 'transactionPricePerShare', 'value'),
                        'ownership_type': self._safe_xml_text(
                            t, 'ownershipNature', 'directOrIndirectOwnership', 'value')
                    }
                    records.append(record)

        #SEC - OWNERSHIP FORMS (SC 13D/13G): USE EFTS TO CAPTURE ALL FILERS
        if requested_ownership:
            ownership_records = self._search_efts_sc13_filings(
                ticker=ticker,
                cik=cik,
                form_types=requested_ownership,
                api_write=api_write
            )
            records.extend(ownership_records)

        results_df = pd.DataFrame(records)

        #SEC - REORDER COLUMNS WITH DATE FIRST, SET DATE INDEX
        if not results_df.empty:
            cols = results_df.columns.tolist()
            date_col = 'filing_date' if 'filing_date' in cols else (
                'transaction_date' if 'transaction_date' in cols else None
            )
            if date_col:
                cols.remove(date_col)
                cols = [date_col] + cols
                results_df = results_df[cols]

            results_df = results_df.sort_values(
                date_col or cols[0], ascending=False
            )

            #SEC - SET INDEX AS COPY OF FILING_DATE, NAMED 'date'
            if 'filing_date' in results_df.columns:
                results_df.index = pd.to_datetime(results_df['filing_date'])
                results_df.index.name = 'date'

        return results_df

    def _search_efts_sc13_filings(
        self,
        ticker: str,
        cik: str,
        form_types: list,
        api_write: bool = True
    ) -> list:
        '''
        [Function]
        Uses the EDGAR company search endpoint with owner=include to find
        all SC 13D/13G filings referencing a company across ALL filers,
        including institutional holders who file under their own CIK.

        [Parameters]
        - ticker: Ticker symbol of the company
        - cik: CIK of the company (zero-padded to 10 digits)
        - form_types: List of SC 13 form types to search for
        - api_write: Boolean for writing API call to APIKeyManager

        [Returns]
        - records: List of dicts with filing metadata
        '''

        records = []
        seen_accessions = set()

        #SEC - DEDUPLICATE BASE FORM TYPES (SC 13G MATCHES BOTH SC 13G AND SC 13G/A)
        base_types = set()
        for ft in form_types:
            base_types.add(ft.replace('/A', '').strip())

        for form_base in base_types:
            start = 0
            page_size = 40

            while True:
                sleep(0.15)
                key_id = self.api_key_manager.get_key()

                params = {
                    'action': 'getcompany',
                    'CIK': cik,
                    'type': form_base,
                    'dateb': '',
                    'owner': 'include',
                    'count': str(page_size),
                    'start': str(start),
                    'output': 'atom'
                }

                try:
                    r = requests.get(
                        f'{self.sec_cik_url}/cgi-bin/browse-edgar',
                        params=params,
                        headers=self.sec_headers
                    )
                    r.raise_for_status()
                except requests.exceptions.RequestException as e:
                    print(f'[SEC] EDGAR company search failed for {form_base}: {e}')
                    break

                if api_write:
                    self.api_key_manager.register_call(key_id)

                #SEC - PARSE ATOM XML RESPONSE
                soup = BeautifulSoup(r.content, 'xml')
                entries = soup.find_all('entry')

                if not entries:
                    break

                for entry in entries:

                    #SEC - EXTRACT ACCESSION NUMBER FROM ENTRY ID FOR DEDUP
                    entry_id = entry.find('id')
                    accession = ''
                    if entry_id:
                        id_text = entry_id.text
                        if '=' in id_text:
                            accession = id_text.split('=')[-1]

                    if accession in seen_accessions:
                        continue
                    seen_accessions.add(accession)

                    #SEC - FORM TYPE FROM CATEGORY ELEMENT
                    category = entry.find('category')
                    form_type = category.get('term', '') if category else ''

                    if form_type not in form_types:
                        continue

                    #SEC - FILING DATE FROM UPDATED ELEMENT
                    updated = entry.find('updated')
                    filing_date = ''
                    if updated:
                        filing_date = updated.text[:10]

                    #SEC - FILING URL FROM LINK ELEMENT
                    link = entry.find('link')
                    filing_url = link.get('href', '') if link else ''

                    #SEC - REPORTING PERSON FROM TITLE ELEMENT
                    title = entry.find('title')
                    reporting_person = None
                    if title and ' - ' in title.text:
                        name_part = title.text.split(' - ', 1)[1]
                        reporting_person = name_part.split('(')[0].strip()

                    record = {
                        'ticker': ticker,
                        'form_type': form_type,
                        'filing_date': filing_date,
                        'reporting_person': reporting_person,
                        'shares_beneficially_owned': None,
                        'percent_of_class': None,
                        'type_of_reporting_person': None,
                        'filing_url': filing_url
                    }
                    records.append(record)

                #SEC - CHECK PAGINATION: TOTAL RESULTS FROM OPENSEARCH ELEMENT
                total_tag = soup.find('totalResults')
                total = int(total_tag.text) if total_tag else len(entries)

                start += page_size
                if start >= total:
                    break

        return records

    def _parse_sc13_filing(
        self,
        ticker: str,
        form: str,
        row,
        cik: str,
        accession: str,
        doc: str,
        filing_url: str,
        api_write: bool = True
    ):
        '''
        [Function]
        Parses a single SC 13D or SC 13G filing. Attempts structured XML parsing
        first, then falls back to extracting metadata from the submissions index
        when the filing document is HTML/text.

        [Parameters]
        - ticker: Ticker symbol
        - form: Form type string (e.g. 'SC 13D', 'SC 13G')
        - row: pandas Series from the submissions DataFrame for this filing
        - cik: CIK string for the company
        - accession: Accession number (dashes removed)
        - doc: Primary document filename
        - filing_url: Full URL to the primary document
        - api_write: Boolean for writing API call to APIKeyManager

        [Returns]
        - record: dict with parsed filing data, or None on failure
        '''

        record = {
            'ticker': ticker,
            'form_type': form,
            'filing_date': row.get('filingDate'),
            'reporting_person': None,
            'shares_beneficially_owned': None,
            'percent_of_class': None,
            'type_of_reporting_person': None,
            'filing_url': filing_url
        }

        try:
            #SEC - RATE LIMIT (SEC ENFORCES 10 REQ/SEC)
            sleep(0.15)

            #SEC - OBTAIN THE KEY FROM MAPPING
            key_id = self.api_key_manager.get_key()

            doc_r = requests.get(filing_url, headers=self.sec_headers)
            doc_r.raise_for_status()

            #SEC - LOG KEY API CALL IN MAPPING
            if api_write:
                self.api_key_manager.register_call(key_id)

        except requests.exceptions.RequestException as e:
            print(f'[SEC] Failed to fetch SC 13 filing {filing_url}: {e}')
            return record

        content = doc_r.text

        #SEC - ATTEMPT XML PARSING FIRST (STRUCTURED SC 13D/G FILINGS)
        if doc.endswith('.xml') or '<?xml' in content[:100]:
            soup = BeautifulSoup(doc_r.content, 'xml')

            #SEC - SC 13D/G XML SCHEMA: REPORTING PERSON NAME
            name_tag = (
                soup.find('nameOfReportingPerson')
                or soup.find('reportingPersonName')
                or soup.find('rptOwnerName')
            )
            if name_tag:
                record['reporting_person'] = name_tag.text.strip()

            #SEC - SC 13D/G XML SCHEMA: SHARES BENEFICIALLY OWNED
            shares_tag = (
                soup.find('aggregateAmountBeneficiallyOwned')
                or soup.find('shrsOrPrnAmt')
            )
            if shares_tag:
                value_tag = shares_tag.find('value') or shares_tag
                record['shares_beneficially_owned'] = value_tag.text.strip()

            #SEC - SC 13D/G XML SCHEMA: PERCENT OF CLASS
            pct_tag = soup.find('percentOfClass')
            if pct_tag:
                record['percent_of_class'] = pct_tag.text.strip()

            #SEC - SC 13D/G XML SCHEMA: TYPE OF REPORTING PERSON
            type_tag = soup.find('typeOfReportingPerson')
            if type_tag:
                record['type_of_reporting_person'] = type_tag.text.strip()

        #SEC - FALLBACK: HTML/TEXT FILING — USE INDEX ENDPOINT FOR METADATA
        else:
            try:
                sleep(0.15)
                key_id = self.api_key_manager.get_key()

                index_url = (
                    f'https://www.sec.gov/Archives/edgar/data/'
                    f'{int(cik)}/{accession}/index.json'
                )
                idx_r = requests.get(index_url, headers=self.sec_headers)
                idx_r.raise_for_status()

                if api_write:
                    self.api_key_manager.register_call(key_id)

                idx_data = idx_r.json()

                #SEC - CHECK INDEX FOR AN XML PRIMARY DOC TO PARSE INSTEAD
                for item in idx_data.get('directory', {}).get('item', []):
                    name = item.get('name', '')
                    if name.endswith('.xml') and name != doc:
                        xml_url = (
                            f'https://www.sec.gov/Archives/edgar/data/'
                            f'{int(cik)}/{accession}/{name}'
                        )
                        sleep(0.15)
                        key_id = self.api_key_manager.get_key()
                        xml_r = requests.get(xml_url, headers=self.sec_headers)

                        if api_write:
                            self.api_key_manager.register_call(key_id)

                        if xml_r.status_code == 200 and '<?xml' in xml_r.text[:200]:
                            soup = BeautifulSoup(xml_r.content, 'xml')
                            name_tag = (
                                soup.find('nameOfReportingPerson')
                                or soup.find('reportingPersonName')
                            )
                            if name_tag:
                                record['reporting_person'] = name_tag.text.strip()

                            shares_tag = (
                                soup.find('aggregateAmountBeneficiallyOwned')
                                or soup.find('shrsOrPrnAmt')
                            )
                            if shares_tag:
                                value_tag = shares_tag.find('value') or shares_tag
                                record['shares_beneficially_owned'] = value_tag.text.strip()

                            pct_tag = soup.find('percentOfClass')
                            if pct_tag:
                                record['percent_of_class'] = pct_tag.text.strip()

                            type_tag = soup.find('typeOfReportingPerson')
                            if type_tag:
                                record['type_of_reporting_person'] = type_tag.text.strip()

                            break

            except requests.exceptions.RequestException as e:
                print(f'[SEC] Failed to fetch index for {accession}: {e}')

        return record

    def _safe_xml_text(self, element, *path):
        '''
        [Function]
        Safely traverses nested XML elements and returns the text content

        [Parameters]
        - element: The root BeautifulSoup element to traverse
        - *path: Variable number of child tag names to traverse in order

        [Returns]
        - text content of the final element, or None if any element in the path is missing
        '''

        current = element
        for tag in path:
            if current is None:
                return None
            current = current.find(tag)
        return current.text if current else None

#######################################################################################
#DATA - GOOGLE GEMINI AI
#######################################################################################

class GeminiAI:

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
       
        self.api_key_manager = api_key_manager

        #GEMINI AI - BUILD ONE CLIENT PER KEY
        self.gemini_clients = {
            key_id: genai.Client(api_key=key_id)
            for key_id in self.api_key_manager.key_ids
        }

    def calculate_prompt_cost(
        self,
        input_tokens,
        output_tokens,
        input_price_per_m = 2.00,
        output_price_per_m = 4.00
    ):
        '''
        [Function]
        Calculates the cost of a prompt based on input and output tokens and pricing

        [Parameters]
        - input_tokens: int = The number of input tokens
        - output_tokens: int = The number of output tokens
        - input_price_per_m: float = The price per million input tokens (default: 2.00)
        - output_price_per_m: float = The price per million output tokens (default: 4.00)

        [Returns]
        - total_cost: float = The total cost of the prompt in dollars
        '''

        input_cost = (input_tokens / 1_000_000) * input_price_per_m
        output_cost = (output_tokens / 1_000_000) * output_price_per_m
        total_cost = input_cost + output_cost

        return total_cost
        
    def count_prompt_tokens(
        self,
        prompt: str,
        model: str
    ):
        '''
        [Function]
        Counts the number of input tokens in a prompt for a given model

        [Parameters]
        - prompt: str = The prompt to count tokens for
        - model: str = The model name to use for tokenization

        [Returns]
        - token_count.total_tokens: int = The number of tokens in the prompt
        '''

        key_id = self.api_key_manager.get_key()
        gemini_client = self.gemini_clients[key_id]

        token_count = gemini_client.models.count_tokens(
            model=model,
            prompt=prompt
        )

        return token_count.total_tokens

    def prompt(
        self,
        prompt: str,
        model: str = 'gemini-2.5-flash',
        system_instruction: str = None,
        temperature: float = 0.2,
        max_output_tokens: int = None,
        api_write: bool = True
    ):
        
        '''
        [Function]
        Prompts the Gemini AI model with the provided prompt and parameters

        [Parameters]
        - prompt: str = The prompt to send to the AI model
        - model: str = The model name to use (default: 'gemini-2.5-flash')
        - system_instruction: str = Optional system instruction for the AI
        - temperature: float = The temperature setting for the AI (default: 0.2)
        - max_output_tokens: int = The maximum number of output tokens (default: 2000)
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - response.text: The text response from the AI model
        '''

        key_id = self.api_key_manager.get_key()
        gemini_client = self.gemini_clients[key_id]

        #AI - CONFIGURATION
        grounding_tool = types.Tool(google_search=types.GoogleSearch())

        config_dict = {
            'temperature': temperature,
            'max_output_tokens': max_output_tokens,
            'tools': [grounding_tool]
        }
        
        if system_instruction:
            config_dict['system_instruction'] = system_instruction

        config = types.GenerateContentConfig(**config_dict)

        #AI - PROMPT
        retries = 5

        for i in range(retries):

            try:

                response = gemini_client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=config
                )

                #AI - LOG KEY API CALL IN MAPPING
                if api_write:
                    self.api_key_manager.register_call(key_id)

                #AI - EXTRACT TEXT FROM API
                if hasattr(response, 'text') and response.text:
                    return response.text
                
                elif hasattr(response, 'candidates') and response.candidates:
                    return response.candidates[0].content
                
                else:
                    return 'GeminiAPI: No Response Returned'

            except Exception as e:
                
                if "503" in str(e):
                    wait = 2 ** i
                    print(f'GeminiAI: Overload Error - Retrying in {wait}s')
                    time.sleep(wait)
                
                else:
                    print(f'GeminiAI: API Error: {e}')

#######################################################################################
#DATA - FRED ECONOMIC DATA
#######################################################################################

class FREDEconomicData:

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
       
        self.api_key_manager = api_key_manager

        #FRED - CREATE ONE CLIENT PER API KEY
        self.fred_clients = {
            key_id: Fred(api_key=key_id)
            for key_id in self.api_key_manager.key_ids
        }
        
    ##########################################################################
    #FRED ECONOMIC DATA
    ##########################################################################

    def get_fred_data(
        self,
        series_id,
        start_date,
        end_date,
        transform = None,
        api_write = True
    ):
        '''
        [Function]
        Fetches FRED Data and applies optional transformations.

        [Parameters]
        - series_id: FRED series_id
        - start: str = Start date (YYYY-MM-DD)
        - end: str = End date (YYYY-MM-DD)
        - transform: str = Transformation type:
            > None = Raw values (default)
            > 'pch' = % change from previous period
            > 'pc1' = % change from a year ago
            > 'cng' = absolute change from previous period
            > 'ch1' = absolute change from a year ago
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - df: pd.DataFrame of Results
        '''

        #FRED - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()
        fred = self.fred_clients[key_id]

        #FRED - INITIALIZE LIST TO STOR ALL SERIES DATA
        df = fred.get_series(
            series_id,
            observation_start=start_date,
            observation_end=end_date
        ).to_frame()

        #FRED - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        df.reset_index(inplace=True)
        df.columns = ['date', series_id]
        df['date'] = pd.to_datetime(df['date'], errors='coerce')
        df = df.dropna(subset=['date'])
        df = df.set_index('date').sort_index()

        #FRED - APPLY TRANSFORMATION IF REQUIRED
        if transform:
            if transform == 'pch':
                df[series_id] = df[series_id].pct_change() * 100
            elif transform == 'pc1':
                df[series_id] = df[series_id].pct_change(12) * 100
            elif transform == 'cng':
                df[series_id] = df[series_id].diff()
            elif transform == 'ch1':
                df[series_id] = df[series_id].diff(12)

        return df

#######################################################################################
#DATA - BOC ECONOMIC DATA
#######################################################################################

class BOCEconomicData:

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
        
        self.api_key_manager = api_key_manager

    def get_boc_series_ids(
        self,
        api_write = True
    ):
        '''
        [Function]
        Fetches Bank of Canada Valet API series IDs in JSON Format

        [Returns]
        - series_ids: pd.DataFrame of series IDs endpoints
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True
        '''

        #BOC - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()       

        url = f'https://www.bankofcanada.ca/valet/lists/series/json'
        response = requests.get(url)
        data = response.json()

        #BOC - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)             

        series_list = []

        #BOC - EXTRACT SERIES ID DETAILS
        for series_id, series_info in data.get('series', {}).items():
            series_label = series_info.get('label')
            series_description = series_info.get('description')
            series_link = series_info.get('link')

            series_list.append({
                'ID': series_id,
                'Label': series_label,
                'Description': series_description,
                'Link': series_link
            })
        
        return series_list

    def get_boc_series(
        self,
        series_id,
        start_date = None,
        end_date = None,
        api_write = True
    ):
        '''
        [Function]
        Fetch Bank of Canada Valet API series observations in JSON format

        [Parameters]
        - series_id: One or more series IDs (comma-separated)
        - start_date: Filter for earliest date to include ("YYYY-MM-DD")
        - end_date: Filter for the latest date to include ("YYYY-MM-DD")
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - series_df: pd.DataFrame of the series pulled
        - series_fig: plotly fig of the series Figure
        '''

        #BOC - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()   

        url = f'https://www.bankofcanada.ca/valet/observations/{series_id}/json'
        params = {}    

        if start_date:
            params['start_date'] = start_date

        if end_date:
            params['end_date'] = end_date
                
        #DATA - PULL THE DATA
        response = requests.get(url, params=params)
        data = response.json()

        #BOC - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)    

        #DATA - EXTRACT SERIES DETAILS AND OBSERVATIONS
        series_details = data.get('seriesDetail', {})
        observations = data.get('observations', [])

        #DATA - EXTRACT THE SERIES ID
        series_id = list(series_details.keys())[0]
        
        #DATA - CONVERT THE OBSERVATIONS LIST TO A DATAFRAME
        rows = []
        for obs in observations:
            obs_date = obs.get('d')
            obs_value = obs.get(series_id, {}).get('v')
            if obs_value is not None:
                rows.append({
                    'date': obs_date,
                    series_id: float(obs_value)
                })

        #DATA - CONVERT THE SERIES TO A DATAFRAME
        series_df = pd.DataFrame(rows)
        series_df['date'] = pd.to_datetime(series_df['date'], errors='coerce')
        series_df = series_df.dropna(subset=['date'])
        series_df = series_df.set_index('date', inplace=True).sort_index()
        
        #FIG - EXTRACT SERIES INFO FOR LABELLING
        series_info = series_details[series_id]
        series_label = series_info.get('label')
        series_description = series_info.get('description')  

        return series_df

#######################################################################################
#DATA - BLS ECONOMIC DATA
#######################################################################################

class BLSEconomicData:

    # BLS API period codes -> calendar month (day=1) for time-series indexing.
    # M01-M12 = monthly; Q01-Q04 = quarter end (Mar/Jun/Sep/Dec); A01 = annual (Jan).
    # M13 (annual avg of months) and Q05 (annual avg of quarters) are excluded so
    # they don't double-count the underlying observations.
    PERIOD_TO_MONTH = {
        'M01': 1, 'M02': 2, 'M03': 3, 'M04': 4, 'M05': 5,  'M06': 6,
        'M07': 7, 'M08': 8, 'M09': 9, 'M10': 10, 'M11': 11, 'M12': 12,
        'Q01': 3, 'Q02': 6, 'Q03': 9, 'Q04': 12,
        'A01': 1,
    }

    # [EMPLOYMENT SITUATION] Exhibit registry — maps exhibit key →
    # { description, survey, frequency, series: [(bls_id, label), ...] }
    # Household tables: 1, 3, 5, 6, 7, 8  (LNS/LNU prefix, CPS)
    # Establishment tables: 10, 11, 12     (CES prefix, payrolls)
    EMPLOYMENT_SITUATION_SERIES = {

        # ------------------------------------------------------------------
        # HOUSEHOLD SURVEY (Current Population Survey)
        # ------------------------------------------------------------------

        'table_1_household_status': {
            'description': 'Employment Status of the Civilian Population by Sex and Age (SA)',
            'survey': 'household',
            'frequency': 'monthly',
            'series': [
                ('LNS11000000', 'Civilian Labor Force Level, 16+'),
                ('LNS12000000', 'Civilian Employment Level, 16+'),
                ('LNS13000000', 'Civilian Unemployment Level, 16+'),
                ('LNS14000000', 'Unemployment Rate, 16+'),
                ('LNS11300000', 'Labor Force Participation Rate, 16+'),
                ('LNS12300000', 'Employment-Population Ratio, 16+'),
                ('LNS14000001', 'Unemployment Rate - Men, 16+'),
                ('LNS14000002', 'Unemployment Rate - Women, 16+'),
                ('LNS14000003', 'Unemployment Rate - 16-19 Years'),
                ('LNS14000012', 'Unemployment Rate - Men, 20+'),
                ('LNS14000013', 'Unemployment Rate - Women, 20+'),
                ('LNS12000001', 'Employment Level - Men, 16+'),
                ('LNS12000002', 'Employment Level - Women, 16+'),
                ('LNS12000003', 'Employment Level - 16-19 Years'),
                ('LNS11300001', 'Labor Force Participation Rate - Men, 16+'),
                ('LNS11300002', 'Labor Force Participation Rate - Women, 16+'),
                ('LNS11300003', 'Labor Force Participation Rate - 16-19'),
            ],
        },

        'table_3_educational_attainment': {
            'description': 'Employment Status of the Civilian Population 25+ by Educational Attainment (NSA)',
            'survey': 'household',
            'frequency': 'monthly',
            'series': [
                ('LNS14027659', 'Unemployment Rate - Less Than High School Diploma, 25+'),
                ('LNS14027660', 'Unemployment Rate - High School Graduate No College, 25+'),
                ('LNS14027662', 'Unemployment Rate - Some College or Associate Degree, 25+'),
                ('LNS14027689', "Unemployment Rate - Bachelor's Degree and Higher, 25+"),
                ('LNS12027659', 'Employment Level - Less Than High School Diploma, 25+'),
                ('LNS12027660', 'Employment Level - High School Graduate No College, 25+'),
                ('LNS12027662', 'Employment Level - Some College or Associate Degree, 25+'),
                ('LNS12027689', "Employment Level - Bachelor's Degree and Higher, 25+"),
            ],
        },

        'table_5_unemployed_by_reason': {
            'description': 'Unemployed Persons by Reason for Unemployment (SA)',
            'survey': 'household',
            'frequency': 'monthly',
            'series': [
                ('LNS13023558', 'Unemployed - Job Losers and Persons Completing Temp Jobs'),
                ('LNS13023653', 'Unemployed - On Temporary Layoff'),
                ('LNS13023654', 'Unemployed - Not on Temporary Layoff'),
                ('LNS13023569', 'Unemployed - Job Leavers'),
                ('LNS13023570', 'Unemployed - Reentrants to Labor Force'),
                ('LNS13023572', 'Unemployed - New Entrants'),
            ],
        },

        'table_6_unemployed_by_duration': {
            'description': 'Unemployed Persons by Duration of Unemployment (SA)',
            'survey': 'household',
            'frequency': 'monthly',
            'series': [
                ('LNS13008396', 'Unemployed - Less Than 5 Weeks'),
                ('LNS13008756', 'Unemployed - 5 to 14 Weeks'),
                ('LNS13008516', 'Unemployed - 15 to 26 Weeks'),
                ('LNS13008636', 'Unemployed - 27 Weeks and Over'),
                ('LNS13025703', 'Unemployed - Average (Mean) Duration, Weeks'),
                ('LNS13008275', 'Unemployed - Median Duration, Weeks'),
            ],
        },

        'table_7_by_occupation': {
            'description': 'Employed and Unemployed Persons by Occupation (SA)',
            'survey': 'household',
            'frequency': 'monthly',
            'series': [
                ('LNS12034560', 'Employed - Management, Professional, and Related'),
                ('LNS12034568', 'Employed - Service Occupations'),
                ('LNS12034573', 'Employed - Sales and Office Occupations'),
                ('LNS12034583', 'Employed - Natural Resources, Construction, Maintenance'),
                ('LNS12034587', 'Employed - Production, Transportation, Material Moving'),
                ('LNS14034560', 'Unemployment Rate - Management, Professional, and Related'),
                ('LNS14034568', 'Unemployment Rate - Service Occupations'),
                ('LNS14034573', 'Unemployment Rate - Sales and Office Occupations'),
                ('LNS14034583', 'Unemployment Rate - Natural Resources, Construction, Maintenance'),
                ('LNS14034587', 'Unemployment Rate - Production, Transportation, Material Moving'),
            ],
        },

        'table_8_unemployed_by_industry': {
            'description': 'Unemployed Persons by Industry and Class of Worker (NSA)',
            'survey': 'household',
            'frequency': 'monthly',
            'series': [
                ('LNU03034560', 'Unemployed - Agriculture and Related'),
                ('LNU03034568', 'Unemployed - Nonagricultural Wage and Salary'),
                ('LNU03034569', 'Unemployed - Mining, Quarrying, Oil and Gas'),
                ('LNU03034572', 'Unemployed - Construction'),
                ('LNU03034573', 'Unemployed - Durable Goods Manufacturing'),
                ('LNU03034574', 'Unemployed - Nondurable Goods Manufacturing'),
                ('LNU03034576', 'Unemployed - Wholesale and Retail Trade'),
                ('LNU03034578', 'Unemployed - Transportation and Utilities'),
                ('LNU03034579', 'Unemployed - Information'),
                ('LNU03034580', 'Unemployed - Financial Activities'),
                ('LNU03034581', 'Unemployed - Professional and Business Services'),
                ('LNU03034582', 'Unemployed - Education and Health Services'),
                ('LNU03034584', 'Unemployed - Leisure and Hospitality'),
                ('LNU03034588', 'Unemployed - Government Workers'),
            ],
        },

        # ------------------------------------------------------------------
        # ESTABLISHMENT SURVEY (Current Employment Statistics)
        # ------------------------------------------------------------------

        'table_10_nonfarm_payrolls': {
            'description': 'Employees on Nonfarm Payrolls by Industry Sector (SA, Thousands)',
            'survey': 'establishment',
            'frequency': 'monthly',
            'series': [
                ('CES0000000001', 'Nonfarm Payrolls - Total'),
                ('CES0500000001', 'Nonfarm Payrolls - Total Private'),
                ('CES0600000001', 'Nonfarm Payrolls - Goods Producing'),
                ('CES1000000001', 'Nonfarm Payrolls - Mining and Logging'),
                ('CES2000000001', 'Nonfarm Payrolls - Construction'),
                ('CES3000000001', 'Nonfarm Payrolls - Manufacturing'),
                ('CES3132900001', 'Nonfarm Payrolls - Durable Goods'),
                ('CES3133400001', 'Nonfarm Payrolls - Nondurable Goods'),
                ('CES0800000001', 'Nonfarm Payrolls - Private Service Providing'),
                ('CES4100000001', 'Nonfarm Payrolls - Wholesale Trade'),
                ('CES4200000001', 'Nonfarm Payrolls - Retail Trade'),
                ('CES4300000001', 'Nonfarm Payrolls - Transportation and Warehousing'),
                ('CES4422000001', 'Nonfarm Payrolls - Utilities'),
                ('CES5000000001', 'Nonfarm Payrolls - Information'),
                ('CES5500000001', 'Nonfarm Payrolls - Financial Activities'),
                ('CES6000000001', 'Nonfarm Payrolls - Professional and Business Services'),
                ('CES6500000001', 'Nonfarm Payrolls - Education and Health Services'),
                ('CES7000000001', 'Nonfarm Payrolls - Leisure and Hospitality'),
                ('CES7071000001', 'Nonfarm Payrolls - Accommodation and Food Services'),
                ('CES8000000001', 'Nonfarm Payrolls - Other Services'),
                ('CES9000000001', 'Nonfarm Payrolls - Government Total'),
                ('CES9091000001', 'Nonfarm Payrolls - Federal Government'),
                ('CES9092000001', 'Nonfarm Payrolls - State Government'),
                ('CES9093000001', 'Nonfarm Payrolls - Local Government'),
            ],
        },

        'table_11_hours_overtime': {
            'description': 'Average Weekly Hours and Overtime, All Employees, Private Nonfarm (SA)',
            'survey': 'establishment',
            'frequency': 'monthly',
            'series': [
                ('CES0500000002', 'Avg Weekly Hours - Total Private'),
                ('CES0500000003', 'Avg Overtime Hours - Total Private'),
                ('CES3000000002', 'Avg Weekly Hours - Manufacturing'),
                ('CES3000000003', 'Avg Overtime Hours - Manufacturing'),
                ('CES3132900002', 'Avg Weekly Hours - Durable Goods'),
                ('CES3132900003', 'Avg Overtime Hours - Durable Goods'),
                ('CES3133400002', 'Avg Weekly Hours - Nondurable Goods'),
                ('CES3133400003', 'Avg Overtime Hours - Nondurable Goods'),
            ],
        },

        'table_12_earnings': {
            'description': 'Average Hourly and Weekly Earnings, All Employees, Private Nonfarm (SA)',
            'survey': 'establishment',
            'frequency': 'monthly',
            'series': [
                ('CES0500000006', 'Avg Weekly Earnings - Total Private'),
                ('CES0500000008', 'Avg Hourly Earnings - Total Private'),
                ('CES3000000006', 'Avg Weekly Earnings - Manufacturing'),
                ('CES3000000008', 'Avg Hourly Earnings - Manufacturing'),
                ('CES3132900006', 'Avg Weekly Earnings - Durable Goods'),
                ('CES3132900008', 'Avg Hourly Earnings - Durable Goods'),
                ('CES3133400006', 'Avg Weekly Earnings - Nondurable Goods'),
                ('CES3133400008', 'Avg Hourly Earnings - Nondurable Goods'),
            ],
        },
    }

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):

        self.api_key_manager = api_key_manager

    def get_bls_data(
        self,
        series_id,
        start_date,
        end_date,
        api_write = True
    ):
        '''
        [Function]
        Fetch BLS series observations

        Note - BLS only pulls a maximum of 20 years' worth of data from the API
        Any calls with this feature will be required to call the API with the
        latest series

        [Parameters]
        - series_id: Series ID
        - start_date: Filter for earliest date to include ("YYYY-MM-DD")
        - end_date: Filter for the latest date to include ("YYYY-MM-DD")
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - df: pd.DataFrame of Series pulled
        '''   

        #BLS - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        start_year = start_date[:4]
        end_year = end_date[:4]

        endpoint = 'https://api.bls.gov/publicAPI/v2/timeseries/data/'
        data = {
            'seriesid': [series_id],
            'startyear': start_year,
            'endyear': end_year,
            'registrationKey': key_id
        }

        response = requests.post(endpoint, json=data)
        response.raise_for_status()
        json_data = response.json()

        #BLS - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        #BLS - ERROR HANDLING
        if json_data.get('status') != 'REQUEST_SUCCEEDED':
            raise RuntimeError(f"BLS API Error: {json_data.get('message')}")

        #BLS - PARSE THE RESPONSE
        series = json_data['Results']['series'][0]
        series_data = series['data']

        rows = []

        for dp in series_data:
            period = dp.get('period')
            year = dp.get('year')

            month = self.PERIOD_TO_MONTH.get(period)
            if month is None:
                continue

            try:
                date = pd.Timestamp(year=int(year), month=month, day=1)
                value = float(dp['value'])

            except Exception:
                continue

            rows.append((date, value))

        df = pd.DataFrame(rows, columns=['date', series_id])
        df['date'] = pd.to_datetime(df['date'], errors='coerce')
        df = df.dropna(subset=['date'])
        df = df.set_index('date').sort_index()

        return df

    def get_bls_data_multiple(
        self,
        series_id: list,
        start_date,
        end_date,
        api_write = True
    ):
        '''
        [Function]
        Fetch BLS series observations for multiple series

        Note - BLS only pulls a maximum of 20 years' worth of data from the API
        Any calls with this feature will be required to call the API with the
        latest series

        [Parameters]
        - series_id: List of Series IDs
        - start_date: Filter for earliest date to include ("YYYY-MM-DD")
        - end_date: Filter for the latest date to include ("YYYY-MM-DD")
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True

        [Returns]
        - df: pd.DataFrame of Series pulled
        '''   

        #BLS - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        start_year = start_date[:4]
        end_year = end_date[:4]

        endpoint = 'https://api.bls.gov/publicAPI/v2/timeseries/data/'
        data = {
            'seriesid': series_id,
            'startyear': start_year,
            'endyear': end_year,
            'registrationKey': key_id
        }

        response = requests.post(endpoint, json=data)
        response.raise_for_status()
        json_data = response.json()

        #BLS - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        #BLS - ERROR HANDLING
        if json_data.get('status') != 'REQUEST_SUCCEEDED':
            raise RuntimeError(f"BLS API Error: {json_data.get('message')}")

        #BLS - PARSE THE RESPONSE (ALL SERIES)
        dfs = {}

        for series in json_data['Results']['series']:
            sid = series['seriesID']
            series_data = series['data']
            rows = []

            for dp in series_data:
                period = dp.get('period')
                year = dp.get('year')

                month = self.PERIOD_TO_MONTH.get(period)
                if month is None:
                    continue

                try:
                    date = pd.Timestamp(year=int(year), month=month, day=1)
                    value = float(dp['value'])

                except Exception:
                    continue

                rows.append((date, value))

            df = pd.DataFrame(rows, columns=['date', sid])
            df['date'] = pd.to_datetime(df['date'], errors='coerce')
            df = df.dropna(subset=['date'])
            df = df.set_index('date').sort_index()
            dfs[sid] = df

        return dfs

    def get_employment_situation_exhibits(
        self,
        exhibit_names: list = None,
        start_date: str = None,
        end_date: str = None,
        api_write: bool = True,
        batch_size: int = 40
    ) -> dict:
        '''
        [Function]
        Fetches BLS Employment Situation exhibit series in batches of ≤ batch_size
        per API call, protecting against BLS registered-key rate limits (500/day).

        Calls get_bls_data_multiple() once per batch, which counts as one API call
        and registers one entry in APIKeyManager. A 2-second sleep separates batches.

        Available exhibits (pass as exhibit_names list, or None for all):
          table_1_household_status       — Employment status by sex/age (SA)
          table_3_educational_attainment — Employment status by education, 25+ (NSA)
          table_5_unemployed_by_reason   — Unemployed by reason (SA)
          table_6_unemployed_by_duration — Unemployed by duration (SA)
          table_7_by_occupation          — Employed/unemployed by occupation (SA)
          table_8_unemployed_by_industry — Unemployed by industry/class (NSA)
          table_10_nonfarm_payrolls      — Nonfarm payrolls by sector (SA, thousands)
          table_11_hours_overtime        — Avg weekly hours and overtime (SA)
          table_12_earnings              — Avg hourly and weekly earnings (SA)

        Note: BLS API returns a maximum of 20 years of data per request.
        For historical pulls > 20 years, split start_date / end_date into windows.

        [Parameters]
        - exhibit_names: List of exhibit keys to pull. None = all 9 exhibits (101 series).
        - start_date: 'YYYY-MM-DD'. Required.
        - end_date: 'YYYY-MM-DD'. Required.
        - api_write: Register each batch call in APIKeyManager (default True).
        - batch_size: Series per API call (default 40; registered key supports up to 50).

        [Returns]
        - dict[series_id → pd.DataFrame] — one date-indexed df per series returned
        '''

        target_exhibits = exhibit_names or list(self.EMPLOYMENT_SITUATION_SERIES.keys())

        invalid = [e for e in target_exhibits if e not in self.EMPLOYMENT_SITUATION_SERIES]
        if invalid:
            raise ValueError(
                f'BLSEconomicData: Unknown exhibit(s): {invalid}. '
                f'Valid keys: {list(self.EMPLOYMENT_SITUATION_SERIES.keys())}'
            )

        # Collect deduplicated series IDs preserving exhibit order
        seen = set()
        series_ids = []
        for exhibit in target_exhibits:
            for sid, _ in self.EMPLOYMENT_SITUATION_SERIES[exhibit]['series']:
                if sid not in seen:
                    seen.add(sid)
                    series_ids.append(sid)

        batches = [series_ids[i:i + batch_size] for i in range(0, len(series_ids), batch_size)]
        results = {}

        for i, batch in enumerate(batches, 1):
            print(
                f'BLSEconomicData: Employment Situation — '
                f'Batch {i}/{len(batches)} ({len(batch)} series)'
            )
            batch_result = self.get_bls_data_multiple(
                series_id=batch,
                start_date=start_date,
                end_date=end_date,
                api_write=api_write
            )
            results.update(batch_result)

            if i < len(batches):
                sleep(2)

        print(
            f'BLSEconomicData: Employment Situation — '
            f'Complete. {len(results)}/{len(series_ids)} series returned with data.'
        )
        return results

    def get_employment_situation_household(
        self,
        start_date: str,
        end_date: str,
        api_write: bool = True,
        batch_size: int = 40
    ) -> dict:
        '''
        [Function]
        Convenience wrapper — Household Survey exhibits only (Tables 1, 3, 5, 6, 7, 8).
        Fetches 61 series across 2 batches at default batch_size=40.

        [Parameters]
        - start_date: 'YYYY-MM-DD'. BLS max range is 20 years per call.
        - end_date: 'YYYY-MM-DD'.
        - api_write: Register batch calls in APIKeyManager.
        - batch_size: Max series per API request (default 40).

        [Returns]
        - dict[series_id → pd.DataFrame]
        '''
        household_exhibits = [
            k for k, v in self.EMPLOYMENT_SITUATION_SERIES.items()
            if v['survey'] == 'household'
        ]
        return self.get_employment_situation_exhibits(
            exhibit_names=household_exhibits,
            start_date=start_date,
            end_date=end_date,
            api_write=api_write,
            batch_size=batch_size
        )

    def get_employment_situation_establishment(
        self,
        start_date: str,
        end_date: str,
        api_write: bool = True,
        batch_size: int = 40
    ) -> dict:
        '''
        [Function]
        Convenience wrapper — Establishment Survey exhibits only (Tables 10, 11, 12).
        Fetches 40 series in a single batch at default batch_size=40.

        [Parameters]
        - start_date: 'YYYY-MM-DD'. BLS max range is 20 years per call.
        - end_date: 'YYYY-MM-DD'.
        - api_write: Register batch calls in APIKeyManager.
        - batch_size: Max series per API request (default 40).

        [Returns]
        - dict[series_id → pd.DataFrame]
        '''
        establishment_exhibits = [
            k for k, v in self.EMPLOYMENT_SITUATION_SERIES.items()
            if v['survey'] == 'establishment'
        ]
        return self.get_employment_situation_exhibits(
            exhibit_names=establishment_exhibits,
            start_date=start_date,
            end_date=end_date,
            api_write=api_write,
            batch_size=batch_size
        )

#######################################################################################
# [USDA] DATA - USDA NASS QUICKSTATS API
#######################################################################################

class USDAData:
    '''
    [Class]
    USDA NASS (National Agricultural Statistics Service) QuickStats API client.
    Fetches agricultural commodity data: prices received, production, area planted,
    area harvested, yields, stocks, and inventory — at the national level.

    [API Reference]
    https://quickstats.nass.usda.gov/api/
    Requires a free API key from: https://quickstats.nass.usda.gov/api/register/

    [Series Identification]
    Unlike FRED/BLS which use a single series_id, NASS queries are parametric.
    Each series is identified by:
    - commodity_desc    e.g. 'CORN', 'SOYBEANS', 'WHEAT'
    - statisticcat_desc e.g. 'PRICE RECEIVED', 'PRODUCTION', 'AREA PLANTED'
    - unit_desc         e.g. '$/BU', 'BU', 'ACRES'
    - freq_desc         e.g. 'ANNUAL', 'MONTHLY'
    - agg_level_desc    defaults to 'NATIONAL'

    These parameters are stored in the usda_mapping sheet of inputs.xlsx and
    passed in from the calling code (a10_backtest_research.py).

    [Storage Key]
    series_id is a human-readable compound key used as the CSV filename, e.g.
    'usda_corn_price_received'. It is never sent to the API directly.
    '''

    BASE_URL = 'https://quickstats.nass.usda.gov/api/api_GET/'

    # [USDA] Mapping of NASS reference_period_desc → calendar month integer.
    # 'JAN'-'DEC' are monthly observations; 'YEAR' / 'MARKETING YEAR' map to Jan.
    _MONTH_MAP = {
        'JAN': 1, 'FEB': 2, 'MAR': 3, 'APR': 4,  'MAY': 5,  'JUN': 6,
        'JUL': 7, 'AUG': 8, 'SEP': 9, 'OCT': 10, 'NOV': 11, 'DEC': 12,
        'YEAR': 1, 'MARKETING YEAR': 1, 'ANN': 1, 'ANNUAL': 1,
        'JAN THRU DEC': 1,
    }

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
        self.api_key_manager = api_key_manager

    def get_usda_data(
        self,
        series_id: str,
        commodity_desc: str,
        statisticcat_desc: str,
        unit_desc: str,
        start_date: str,
        end_date: str,
        agg_level_desc: str = 'NATIONAL',
        freq_desc: str = 'ANNUAL',
        api_write: bool = True
    ) -> pd.DataFrame:
        '''
        [Function]
        Fetch USDA NASS QuickStats data for a single commodity/statistic series.

        [Parameters]
        - series_id         : Composite CSV key (e.g. 'usda_corn_price_received')
        - commodity_desc    : NASS commodity name in UPPER CASE (e.g. 'CORN')
        - statisticcat_desc : NASS statistic category  (e.g. 'PRICE RECEIVED')
        - unit_desc         : Unit of measure           (e.g. '$/BU')
        - start_date        : 'YYYY-MM-DD' start of requested range
        - end_date          : 'YYYY-MM-DD' end of requested range
        - agg_level_desc    : Geographic aggregation    (default: 'NATIONAL')
        - freq_desc         : Observation frequency     (default: 'ANNUAL')
        - api_write         : Whether to register the API call in APIKeyManager

        [Returns]
        - df: pd.DataFrame  index=date (DatetimeIndex), one column named series_id
              Returns an empty DataFrame (same schema) if no data found.
        '''

        # [USDA] Get API key from the key manager
        key_id = self.api_key_manager.get_key()

        start_year = int(start_date[:4])
        end_year   = int(end_date[:4])

        # [USDA] NASS QuickStats API parameters
        params = {
            'key':               key_id,
            'commodity_desc':    commodity_desc.upper(),
            'statisticcat_desc': statisticcat_desc.upper(),
            'unit_desc':         unit_desc,
            'agg_level_desc':    agg_level_desc.upper(),
            'freq_desc':         freq_desc.upper(),
            'year__GE':          str(start_year),
            'year__LE':          str(end_year),
            'format':            'JSON',
        }

        # [USDA] Retry loop — NASS uses 401 for rate-limiting, not just bad auth.
        # Exponential backoff on 401 (60 → 120 → 240s); linear on timeout (30 → 60 → 90s).
        # Timeout raised to 90s: successful NASS queries routinely take 28–32s.
        _max_retries = 3
        json_data = None

        for _attempt in range(_max_retries + 1):
            try:
                response = requests.get(self.BASE_URL, params=params, timeout=90)

                if response.status_code == 401 and _attempt < _max_retries:
                    _delay = 60 * (2 ** _attempt)  # 60s, 120s, 240s
                    print(
                        f'USDAData: {series_id} - 401 rate limit '
                        f'(attempt {_attempt + 1}/{_max_retries + 1}) '
                        f'- retrying in {_delay}s'
                    )
                    time.sleep(_delay)
                    continue

                response.raise_for_status()
                json_data = response.json()
                break

            except requests.exceptions.Timeout:
                if _attempt < _max_retries:
                    _delay = 30 * (_attempt + 1)  # 30s, 60s, 90s
                    print(
                        f'USDAData: {series_id} - timeout '
                        f'(attempt {_attempt + 1}/{_max_retries + 1}) '
                        f'- retrying in {_delay}s'
                    )
                    time.sleep(_delay)
                    continue
                raise RuntimeError(
                    f'USDAData: API request failed for {series_id}: '
                    f'Read timed out after {_max_retries + 1} attempts'
                )

            except Exception as e:
                raise RuntimeError(f'USDAData: API request failed for {series_id}: {e}')

        else:
            # for-else fires when the loop exits without break (all 401 retries exhausted)
            raise RuntimeError(
                f'USDAData: API request failed for {series_id}: '
                f'401 Unauthorized after {_max_retries + 1} attempts'
            )

        # [USDA] Register API call after successful response
        if api_write:
            self.api_key_manager.register_call(key_id)

        data_items = json_data.get('data', [])
        if not data_items:
            return pd.DataFrame(columns=[series_id]).rename_axis('date')

        rows = []
        for item in data_items:
            year_str   = item.get('year', '')
            period     = str(item.get('reference_period_desc', 'YEAR')).upper().strip()
            value_str  = str(item.get('Value', '')).replace(',', '').strip()

            # [USDA] Skip suppressed / not available values
            if value_str in ('(D)', '(NA)', '(Z)', '', '-') or not value_str:
                continue

            try:
                value = float(value_str)
                year  = int(year_str)
            except (ValueError, TypeError):
                continue

            # [USDA] Convert period label to a calendar month integer
            month = self._MONTH_MAP.get(period)
            if month is None:
                # [USDA] Try a 3-char prefix match for abbreviated month labels
                month = self._MONTH_MAP.get(period[:3], 1)

            try:
                date = pd.Timestamp(year=year, month=month, day=1)
            except Exception:
                continue

            rows.append({'date': date, series_id: value})

        if not rows:
            return pd.DataFrame(columns=[series_id]).rename_axis('date')

        df = pd.DataFrame(rows)
        df['date'] = pd.to_datetime(df['date'])

        # [USDA] Average duplicate observations for the same date (e.g. multiple records)
        df = df.groupby('date')[series_id].mean().to_frame()
        df = df.sort_index()

        return df

#######################################################################################
#DATA - ALTERNATIVE DATA
#######################################################################################

class AlternativeData:

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
        
        self.api_key_manager = api_key_manager

    ##########################################################################
    #CNBC - FEAR & GREED INDEX
    ##########################################################################

    def get_cnbc_fg(
        self,
        headers_list: list = None,
        start_date: str = '2020-07-14',
        api_write = True
    ):
        '''
        [Function]
        Fetches CNBC Fear & Greed Index

        [Parameters]
        - start_date: Start date of series requested (YYYY-MM-DD)
        - headers_list: List of headers for multiple requests 

        [Returns]
        - fg: pd.DataFrame with the following columns:
            > date: Date in format YYYY-MM-DD
            > FG Value: Value of Fear & Greed Index (0 [EF] - 100 [EG])
            > FG Rating: Rating of Fear & Greed Index
                - Extreme Greed (EG)
                - Greed (G)
                - Neutral (N)
                - Fear (F)
                - Extreme Fear (EF)
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True
        '''
        headers = random.choice(headers_list)

        #CNBC - OBTAIN THE KEY FROM MAPPING
        key_id = self.api_key_manager.get_key()

        fg_url = 'https://production.dataviz.cnn.io/index/fearandgreed/graphdata'
        r = requests.get('{}/{}'.format(fg_url, start_date), headers=headers)
        data = r.json()

        #CNBC - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        fg_data = data['fear_and_greed_historical']['data']
        fg = pd.DataFrame.from_records(fg_data)
        fg['date'] = fg['x'].astype(int)
        dates = []
        for i in fg['date']:
            date_time = dt.datetime.fromtimestamp(i/1000)
            dates.append(date_time)
        fg['date'] = dates
        del fg['x']
        fg = fg[['date', 'y', 'rating']]
        fg.columns = ['date', 'FG Value', 'FG Rating']
        fg.set_index('date', inplace=True)

        fg.index = fg.index.normalize()
        fg['FG Rating'] = fg['FG Rating'].str.capitalize()

        return fg

#######################################################################################
# [USA SPENDING] DATA - USASPENDING.GOV API
#######################################################################################

class USASpendingData:
    '''
    [Class]
    USASpendingData — wraps the USASpending.gov public REST API.

    [Description]
    Fetches federal spending time-series (fiscal-year aggregates) via
    POST /api/v2/search/spending_over_time/.
    No API key required; rate limit is 1 000 requests/hour.

    Primary method: get_spending_over_time()
    '''

    BASE_URL = 'https://api.usaspending.gov/api/v2'

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
        self.api_key_manager = api_key_manager

    # ──────────────────────────────────────────────────────────────────────────
    # [USA SPENDING] SPENDING OVER TIME — fiscal-year aggregates
    # ──────────────────────────────────────────────────────────────────────────

    def get_spending_over_time(
        self,
        series_id: str,
        spending_group: str = 'fiscal_year',
        award_type_codes=None,
        agency_name: str = None,
        value_field: str = 'aggregated_amount',
        start_fiscal_year: int = 2008,
        api_write: bool = True
    ) -> pd.DataFrame:
        '''
        [Function]
        Fetches federal spending aggregated by fiscal year.

        [Parameters]
        - series_id:         Storage key / column name for the output series
        - spending_group:    Aggregation level — 'fiscal_year' (default), 'quarter', 'month'
        - award_type_codes:  Award types to filter; str (comma-separated) or list.
                             Pass None / '' to include all award types.
        - agency_name:       Filter to a single agency toptier name (exact match).
                             Pass None / '' to aggregate across all agencies.
        - value_field:       Which value from the response to use; default 'aggregated_amount'
        - start_fiscal_year: Earliest fiscal year to request; default 2008
        - api_write:         Whether to register this call with APIKeyManager

        [Returns]
        - df: pd.DataFrame indexed by date (FY end = Sep 30), single column = series_id
        '''
        key_id = self.api_key_manager.get_key()

        # [USA SPENDING] Build award_type_codes list
        if isinstance(award_type_codes, str):
            codes = [c.strip() for c in award_type_codes.split(',') if c.strip()]
        elif isinstance(award_type_codes, list):
            codes = [c for c in award_type_codes if c]
        else:
            codes = []

        # [USA SPENDING] Build request filters
        filters: dict = {
            'time_period': [
                {'start_date': f'{start_fiscal_year - 1}-10-01',
                 'end_date':   f'{dt.date.today().year}-09-30'}
            ]
        }
        if codes:
            filters['award_type_codes'] = codes
        if agency_name and str(agency_name).strip():
            filters['agencies'] = [
                {'type': 'awarding', 'tier': 'toptier', 'name': str(agency_name).strip()}
            ]

        payload = {
            'group':   spending_group,
            'filters': filters,
        }

        url = f'{self.BASE_URL}/search/spending_over_time/'
        try:
            resp = requests.post(url, json=payload, timeout=60)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            raise RuntimeError(f'USASpendingData.get_spending_over_time({series_id}): {exc}') from exc

        if api_write:
            self.api_key_manager.register_call(key_id)

        results = data.get('results', [])
        if not results:
            return pd.DataFrame(columns=[series_id]).rename_axis('date')

        rows = []
        for item in results:
            tp = item.get('time_period', {})
            fy_str = tp.get('fiscal_year') or tp.get('year')
            if not fy_str:
                continue
            try:
                fy = int(fy_str)
            except (ValueError, TypeError):
                continue

            # [USA SPENDING] Map fiscal year to end-of-year date (Sep 30)
            date = pd.Timestamp(year=fy, month=9, day=30)
            value = item.get(value_field, 0) or 0
            rows.append({'date': date, series_id: float(value)})

        if not rows:
            return pd.DataFrame(columns=[series_id]).rename_axis('date')

        df = pd.DataFrame(rows).set_index('date').sort_index()
        return df

    # ──────────────────────────────────────────────────────────────────────────
    # [USA SPENDING] AWARDS — individual contract/grant records
    # ──────────────────────────────────────────────────────────────────────────

    # Fields returned per award record from /api/v2/search/spending_by_award/
    _AWARD_FIELDS = [
        'Award ID', 'Recipient Name', 'Recipient UEI',
        'Awarding Agency', 'Awarding Sub Agency', 'Funding Agency',
        'Description', 'Start Date', 'End Date', 'Award Amount',
        'Contract Award Type', 'Last Modified Date', 'Base Obligation Date',
        'naics_code', 'naics_description', 'psc_code', 'psc_description',
        'generated_internal_id',
    ]

    def get_awards(
        self,
        series_id: str,
        award_type_codes=None,
        start_date: str = None,
        end_date: str = None,
        date_type: str = 'last_modified_date',
        sort_field: str = 'Last Modified Date',
        sort_order: str = 'desc',
        page_size: int = 100,
        max_pages: int = 10,
        agency_name: str = None,
        keyword: str = None,
        pause_seconds: float = 0.5,
        api_write: bool = True,
    ) -> pd.DataFrame:
        '''
        [Function]
        Fetches individual award records from /api/v2/search/spending_by_award/.

        [Parameters]
        - series_id:         Storage key — used as a tag on the returned DataFrame (not a column).
        - award_type_codes:  List or comma-separated str of award type codes.
                             Contracts: ["A","B","C","D"]
                             Grants:    ["02","03","04","05"]
                             IDVs:      ["IDV_A","IDV_B","IDV_B_A","IDV_B_B","IDV_B_C","IDV_C","IDV_D","IDV_E"]
                             Default: ["A","B","C","D"] (all contracts).
        - start_date:        ISO "YYYY-MM-DD". Default: 7 days ago.
        - end_date:          ISO "YYYY-MM-DD". Default: today.
        - date_type:         "last_modified_date" (catches new awards + mods) or "action_date".
        - sort_field:        Column to sort by. Must be one of _AWARD_FIELDS.
        - sort_order:        "desc" or "asc".
        - page_size:         Records per API call (max 100).
        - max_pages:         Safety ceiling on pagination. 10 x 100 = 1,000 records max.
        - agency_name:       Toptier agency name filter (exact match). None = all agencies.
        - keyword:           Free-text keyword filter.
        - pause_seconds:     Sleep between paginated calls (rate-limit buffer).
        - api_write:         Whether to register call with APIKeyManager.

        [Returns]
        - df: pd.DataFrame with one row per award + 'pull_timestamp' column.
              Deduplicated by "Award ID". Not indexed by date (transactional data).
        '''
        import time as _time

        key_id = self.api_key_manager.get_key()

        # [USA SPENDING] Normalise award_type_codes
        if award_type_codes is None:
            codes = ['A', 'B', 'C', 'D']
        elif isinstance(award_type_codes, str):
            codes = [c.strip() for c in award_type_codes.split(',') if c.strip()]
        else:
            codes = list(award_type_codes)

        # [USA SPENDING] Default date window
        today = dt.date.today()
        if end_date is None:
            end_date = today.isoformat()
        if start_date is None:
            start_date = (today - dt.timedelta(days=7)).isoformat()

        # [USA SPENDING] Build filters
        filters: dict = {
            'award_type_codes': codes,
            'time_period': [
                {'start_date': start_date, 'end_date': end_date, 'date_type': date_type}
            ],
        }
        if agency_name and str(agency_name).strip():
            filters['agencies'] = [
                {'type': 'awarding', 'tier': 'toptier', 'name': str(agency_name).strip()}
            ]
        if keyword and str(keyword).strip():
            filters['keywords'] = [str(keyword).strip()]

        url = f'{self.BASE_URL}/search/spending_by_award/'
        all_rows = []
        last_record_unique_id = None
        last_record_sort_value = None

        for page in range(1, max_pages + 1):
            payload = {
                'filters':    filters,
                'fields':     self._AWARD_FIELDS,
                'page':       page,
                'limit':      page_size,
                'sort':       sort_field,
                'order':      sort_order,
                'subawards':  False,
            }
            if last_record_unique_id is not None:
                payload['last_record_unique_id']   = last_record_unique_id
                payload['last_record_sort_value']  = last_record_sort_value

            try:
                resp = requests.post(url, json=payload, timeout=60)
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:
                raise RuntimeError(
                    f'USASpendingData.get_awards({series_id}) page {page}: {exc}'
                ) from exc

            results = data.get('results', [])
            if not results:
                break
            all_rows.extend(results)

            meta = data.get('page_metadata', {})
            if not meta.get('hasNext', False):
                break
            last_record_unique_id  = meta.get('last_record_unique_id')
            last_record_sort_value = meta.get('last_record_sort_value')

            if page < max_pages:
                _time.sleep(pause_seconds)

        if api_write:
            self.api_key_manager.register_call(key_id)

        if not all_rows:
            return pd.DataFrame(columns=self._AWARD_FIELDS + ['pull_timestamp'])

        df = pd.DataFrame(all_rows)

        # [USA SPENDING] Drop internal API columns
        drop_cols = [c for c in ['internal_id', 'awarding_agency_id', 'agency_slug']
                     if c in df.columns]
        df.drop(columns=drop_cols, inplace=True)

        # [USA SPENDING] Deduplicate by Award ID
        if 'Award ID' in df.columns:
            df.drop_duplicates(subset=['Award ID'], keep='first', inplace=True)

        # [USA SPENDING] Coerce numeric and add pull timestamp
        if 'Award Amount' in df.columns:
            df['Award Amount'] = pd.to_numeric(df['Award Amount'], errors='coerce')

        df['pull_timestamp'] = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
        df['series_id']      = series_id

        return df.reset_index(drop=True)


#######################################################################################
#DATA - CFTC COMMITMENTS OF TRADERS (CoT)
#######################################################################################

class CFTCData:
    '''
    [Class]
    CFTCData — wraps the CFTC public reporting Socrata API for the weekly
    Commitments of Traders (CoT) report.

    [Description]
    Fetches the Legacy Futures-Only report (dataset 6dca-aqww) filtered to a
    single futures market by its stable `cftc_contract_market_code`. No API key
    is required (public Socrata endpoint; 'public' is a dummy key placeholder for
    APIKeyManager rate-limit logging). The report is published weekly on Friday
    with data as-of the prior Tuesday, so each market is a weekly time series.

    Each pull returns a tz-naive, date-indexed DataFrame (index name 'date') of
    reported positions with derived net columns (long − short) for the three
    Legacy trader categories, ready for the standard update_series append path.

    Primary method: get_cot_data()
    '''

    # Socrata endpoints per report family. Only the Legacy Futures-Only report is
    # wired today; the dict makes adding Disaggregated / TFF a one-line change.
    REPORT_ENDPOINTS = {
        'legacy_fut': 'https://publicreporting.cftc.gov/resource/6dca-aqww.json',
    }

    # Raw Socrata field -> clean lowercase CSV column. Kept intentionally focused:
    # open interest, the long/short legs for each Legacy trader category, and the
    # weekly change in OI. Net columns are derived below. Note the source field
    # 'noncomm_postions_spread_all' carries an upstream typo ('postions').
    FIELD_MAP = {
        'open_interest_all':            'open_interest',
        'noncomm_positions_long_all':   'noncomm_long',
        'noncomm_positions_short_all':  'noncomm_short',
        'noncomm_postions_spread_all':  'noncomm_spread',
        'comm_positions_long_all':      'comm_long',
        'comm_positions_short_all':     'comm_short',
        'tot_rept_positions_long_all':  'tot_rept_long',
        'tot_rept_positions_short':     'tot_rept_short',
        'nonrept_positions_long_all':   'nonrept_long',
        'nonrept_positions_short_all':  'nonrept_short',
        'change_in_open_interest_all':  'change_in_oi',
    }

    def __init__(
        self,
        api_key_manager: APIKeyManager
    ):
        self.api_key_manager = api_key_manager

    def get_cot_data(
        self,
        market_code: str,
        start_date: str = None,
        end_date: str = None,
        report_type: str = 'legacy_fut',
        api_write: bool = True
    ):
        '''
        [Function]
        Fetches the weekly CoT time series for one futures market.

        [Parameters]
        - market_code:  CFTC contract market code (stable key, e.g. '088691' for
                        COMEX Gold). Preferred over the market name string, which
                        drifts over time.
        - start_date:   Earliest report date to include ('YYYY-MM-DD'), inclusive.
                        The caller (update_series) passes last_observation_date for
                        incremental pulls; the standard append tail then drops the
                        boundary week with its strict `index > last_obs` filter, so
                        an inclusive lower bound produces no duplicate rows.
        - end_date:     Latest report date to include ('YYYY-MM-DD'), inclusive.
        - report_type:  Report family key into REPORT_ENDPOINTS. Default 'legacy_fut'.
        - api_write:    Whether to register this call with APIKeyManager.

        [Returns]
        - df:   pd.DataFrame indexed by tz-naive 'date', one row per report week,
                sorted ascending. Columns per FIELD_MAP plus derived
                noncomm_net / comm_net / nonrept_net.
        - None: when the API returns no rows for the window (empty pull is data,
                not an error — update_series treats None as 'no new data').
        '''
        endpoint = self.REPORT_ENDPOINTS.get(report_type)
        if endpoint is None:
            raise ValueError(
                f'CFTCData: unknown report_type {report_type!r} '
                f'(known: {list(self.REPORT_ENDPOINTS)})'
            )

        key_id = self.api_key_manager.get_key()

        # Build the SoQL WHERE clause: single market by stable code + date window.
        where = [f"cftc_contract_market_code='{market_code}'"]
        if start_date:
            where.append(f"report_date_as_yyyy_mm_dd >= '{start_date}'")
        if end_date:
            where.append(f"report_date_as_yyyy_mm_dd <= '{end_date}'")

        params = {
            '$select': 'report_date_as_yyyy_mm_dd,' + ','.join(self.FIELD_MAP),
            '$where':  ' AND '.join(where),
            '$order':  'report_date_as_yyyy_mm_dd ASC',
            '$limit':  50000,   # ~1,000 weeks max per market; one page covers full history
        }

        response = requests.get(endpoint, params=params, timeout=60)
        response.raise_for_status()
        rows = response.json()

        # CFTC - LOG KEY API CALL IN MAPPING
        if api_write:
            self.api_key_manager.register_call(key_id)

        # Empty pull → return None so the update layer records 'no new data'
        # (not an error) and preserves the existing CSV.
        if not rows:
            return None

        df = pd.DataFrame(rows).rename(columns=self.FIELD_MAP)

        # Numeric coercion on every mapped position column
        for col in self.FIELD_MAP.values():
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')

        # Date index: tz-naive, normalized to midnight, named 'date'
        df['date'] = (
            pd.to_datetime(df['report_date_as_yyyy_mm_dd'], errors='coerce')
              .dt.tz_localize(None)
              .dt.normalize()
        )
        df = df.dropna(subset=['date']).drop(columns=['report_date_as_yyyy_mm_dd'])

        # Derived net positioning (long − short) per Legacy trader category —
        # the primary analytical signal. Row-wise, so always safe.
        df['noncomm_net'] = df['noncomm_long'] - df['noncomm_short']
        df['comm_net']    = df['comm_long'] - df['comm_short']
        df['nonrept_net'] = df['nonrept_long'] - df['nonrept_short']

        df = df.set_index('date').sort_index()
        # Guard against duplicate report weeks in the source (revisions/reissues)
        df = df.loc[~df.index.duplicated(keep='last')]

        return df


#######################################################################################
#DATA - CSV STORAGE
#######################################################################################

class DataStorage:
    '''
    [Class]
    DataStorage Class for Backtest Data Management

    [Description]
    Manages the downloads of data into CSV files for Backtesting
    '''

    def __init__(
        self,
        base_path: str,
        metadata_storage: MetadataStorage = None
    ):
        self.base_path = base_path
        self.base_path.mkdir(parents=True, exist_ok=True)
        self.metadata_storage = metadata_storage

    ##########################################################################
    #WORD FILES
    ##########################################################################

    def word_selected_file_path(
        self,
        name
    ):
        file_name = f'{name}.docx'
        return self.base_path / file_name

    def add_markdown_runs(
        self,
        paragraph,
        text
    ):
        '''
        [Function]
        Parses **bold**, *italic*, and ***bold+italic*** markdown in a line
        and applies formatting to python-docx paragraph runs

        [Paramaters]
        - paragraph: python-docx paragraph object
        - text: structured text that includes the paragraph lines
        '''

        pattern = r'(\*\*\*.*?\*\*\*|\*\*.*?\*\*|\*.*?\*)'
        parts = re.split(pattern, text)

        for part in parts:

            #PASSTHROUGH - NO CHANGE
            if not part:
                continue

            #MARKDOWN RUNS - BOLD + ITALICS
            if part.startswith('***') and part.endswith('***'):
                run = paragraph.add_run(part[3:-3])
                run.bold = True
                run.italic = True

            #MARKDOWN RUNS - BOLD
            elif part.startswith('**') and part.endswith('**'):
                run = paragraph.add_run(part[2:-2])
                run.bold = True
            
            #MARKDOWN RUNS - ITALIC
            elif part.startswith('*') and part.endswith('*'):
                run = paragraph.add_run(part[1:-1])
                run.italic=True
            
            #MARKDOWN RUNS - NORMAL TEXT
            else:
                paragraph.add_run(part)

    def save_word_file(
        self,
        name: str,
        prompt: str = None,
        response: str = None,
        model: str = None
    ):
        '''
        [Function]
        Saves a Word document with the provided prompt

        [Parameters]
        - name: str = The name of the Word document (without extension)
        - prompt: str = The content to save in the Word document
        - response: str = The response to save in the Word document
        - model: str = The model used to generate the response (for metadata)
        '''

        path = self.word_selected_file_path(name)
        timestamp = dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        #WORD - CREATE A NEW DOCUMENT
        doc = Document()
        style = doc.styles['Normal']
        font = style.font
        font.name = 'Arial'
        font.size = Pt(10)

        #WORD - ADD METADATA
        model_summary = doc.add_paragraph()
        model_run = model_summary.add_run(f'Generated By: {model}')
        model_run.bold = True

        timestamp_summary = doc.add_paragraph()
        timestamp_run = timestamp_summary.add_run(f'Generated On: {timestamp}')
        timestamp_run.bold = True

        #WORD - ADD PROMPT
        prompt_header = doc.add_paragraph()
        prompt_header_run = prompt_header.add_run('Prompt:')
        prompt_header_run.bold = True
        doc.add_paragraph(prompt or '')

        doc.add_page_break()

        #WORD - ADD RESPONSE
        response_header = doc.add_paragraph()
        response_run = response_header.add_run('Response:')
        response_run.bold = True

        lines = (response or '').split('\n')

        for line in lines:
            line_raw = line.rstrip()
            if not line_raw:
                continue

            #WORD - HEADERS
            if line_raw.startswith('#### '):
                doc.add_page_break()
                p = doc.add_paragraph()
                self.add_markdown_runs(p, line_raw[5:].strip())

            elif line_raw.startswith('### '):
                doc.add_page_break()
                p = doc.add_paragraph()
                self.add_markdown_runs(p, line_raw[4:].strip())

            elif line_raw.startswith('## '):
                doc.add_page_break()
                p = doc.add_paragraph()
                self.add_markdown_runs(p, line_raw[3:].strip())

            elif line_raw.startswith('# '):
                doc.add_page_break()
                p = doc.add_paragraph()
                self.add_markdown_runs(p, line_raw[2:].strip())

            #WORD - BULLETS
            elif line_raw.lstrip().startswith('* '):
                
                #WORD - BULLETS - DETECT INDENT LEVEL
                indent_level = (len(line_raw) - len(line_raw.lstrip())) // 4

                #WORD - BULLETS - #REMOVE BULLET MARKER
                text = line_raw.lstrip()[2:].strip()  

                p = doc.add_paragraph(style='List Bullet')
                if indent_level >= 1:

                    #WORD - BULLETS - INDENTING 12 PTS PER INDENT LEVEL
                    p.paragraph_format.left_indent = Pt(48 * indent_level)

                #WORD - BULLETS - APPLY MARKDOWN FORMATTING IN BULLETS
                self.add_markdown_runs(p, text)

            #WORD - NUMBERED LISTS
            elif (m := re.match(r'^(\d+)\.\s+(.*)', line_raw)):
                num_text = m.group(2)
                p = doc.add_paragraph(style='List Number')
                self.add_markdown_runs(p, num_text)

            #WORD - PARAGRAPHS
            else:
                p = doc.add_paragraph()
                self.add_markdown_runs(p, line_raw)

        #WORD - SAVE THE DOCUMENT
        doc.save(path)

    ##########################################################################
    #CSV FILES
    ##########################################################################

    #CSV - SELECTS FILE PATH
    def selected_file_path(self, symbol):
        file_name = f'{symbol}.csv'
        return self.base_path / file_name
    
    #CSV - CHECKS IF FILE EXISTS
    def exists(self, symbol) -> bool:
        return self.selected_file_path(symbol).exists()
    
    #CSV - DELETES DATAFRAME FROM CSV
    def delete_df(
        self,
        series_id: str
    ):
        '''
        [Function]
        Permanently removes stored data for a series
        '''

        path = self.base_path / f'{series_id}.csv'

        if os.path.exists(path):
            os.remove(path)

    #CSV - LOADS DATAFRAME FROM CSV
    def load_df(self, symbol) -> pd.DataFrame:
        path = self.selected_file_path(symbol)
        try:
            df = pd.read_csv(
                path,
                parse_dates=['date'],
                date_format='%Y-%m-%d'
            )
        except pd.errors.EmptyDataError:
            # File exists but is empty — treat as no stored data
            return pd.DataFrame(columns=['date']).set_index('date')
        df.set_index('date', inplace=True)
        return df
    
    #CSV - SAVES DATAFRAME TO CSV
    def save_df(
        self, 

        #SAVE DATA
        symbol: str, 
        df: pd.DataFrame,

        #METADATA ONLY
        update_metadata: bool = True,
        uid: str = None,
        source: str = None,
        type: str = None,
        last_pull_rows: int = 0,
        last_error: str = None,
        frequency: str = None
    ):
        
        '''
        [Function]
        Saves a DataFrame to CSV
        Optional: Updates the Metadata for a Series

        [Parameters]
        - symbol: Name of CSV
        - df: DataFrame to save

        Metadata Only
        - update_metadata: Boolean for whether to update the metadata for the series
        - uid: Unique Idenfitier
        - source: Source of the Data
        - type: Type of the Data (i.e. 'economic', 'financial', 'alternative')
        - last_pull_rows: Number of rows pulled in the last update
        - last_error: Last error message if any
        - frequency: Frequency of the data updates
        '''

        path = self.selected_file_path(symbol)
        df.index.name = 'date'

        # [FIX 2026-07-04] ATOMIC CSV WRITE. A direct df.to_csv(path) rewrite can be
        # interrupted mid-write (OneDrive sync lock, process kill, host shutdown),
        # leaving a truncated tail — 2,500+ daily bar CSVs were corrupted this way
        # in June 2026. Write to a temp file in the same directory, then replace:
        # on failure the previous CSV is left fully intact.
        tmp_path = path.with_name(f'{path.stem}_{uuid.uuid4().hex}.csvtmp')
        df.to_csv(tmp_path, index=True)

        for _attempt in range(6):
            try:
                tmp_path.replace(path)
                break
            except PermissionError:
                if _attempt == 5:
                    tmp_path.unlink(missing_ok=True)
                    raise
                sleep(0.5)

        #CSV - UPDATE METADATA
        if update_metadata:

            self.metadata_storage.update_metadata(
                data=df,
                uid=uid,
                series_id=symbol,
                source=source,
                type=type,
                frequency=frequency,
                first_observation_date=df.index.min(),
                last_observation_date=df.index.max(),
                last_pull_rows=last_pull_rows,
                last_error=last_error,
                storage_path=str(path)
            )
        
        else:
            pass

    ##########################################################################
    #JSON FILES
    ##########################################################################   

    #JSON - SELECTS FILE PATH
    def json_selected_file_path(self, name):
        file_name = f'{name}.json'
        return self.base_path / file_name
    
    #JSON - CHECKS IF FILE EXISTS
    def json_exists(self, name) -> bool:
        return self.json_selected_file_path(name).exists()
    
    #JSON - LOADS DATA FROM JSON
    def json_load(self, name):
        path = self.json_selected_file_path(name)
        
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    #JSON - SAVES JSON TO FILES
    def json_save(self, name, data):
        path = self.json_selected_file_path(name)

        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)

#######################################################################################
#DATA LOADER
#######################################################################################

class DataLoader:
    '''
    [Class]
    Data Loader for loading data into the current environment by determining whether to
    load the data from the storage, or to extract the data from the API classes

    [Description]
    Connects to the DataStorage and API classes, checks if the data exists in storage
    and pulls the data from the API if it is not found
    '''

    def __init__(
        self,
        trade_app: TradeApp = None,
        yahoo_api: YahooFinanceTickers = None,
        fred_economic_data: FREDEconomicData = None,
        boc_economic_data: BOCEconomicData = None,
        bls_economic_data: BLSEconomicData = None,
        financial_data: SECEdgar = None,
        alternative_data: AlternativeData = None,
        polymarket_data: 'Polymarket' = None,          # [POLYMARKET] injected client
        usda_data: 'USDAData' = None,                  # [USDA] injected client
        usa_spending_data: 'USASpendingData' = None,   # [USA SPENDING] injected client
        cftc_data: 'CFTCData' = None,                  # [CFTC CoT] injected client
        storage: DataStorage = None,
        pause_seconds: int = 2
    ):

        self.trade_app = trade_app
        self.yahoo_api = yahoo_api
        self.fred_economic_data = fred_economic_data
        self.boc_economic_data = boc_economic_data
        self.bls_economic_data = bls_economic_data
        self.financial_data = financial_data
        self.alternative_data = alternative_data
        self.polymarket_data = polymarket_data             # [POLYMARKET]
        self.usda_data = usda_data                         # [USDA]
        self.usa_spending_data = usa_spending_data         # [USA SPENDING]
        self.cftc_data = cftc_data                         # [CFTC CoT]
        self.storage = storage
        self.pause_seconds = pause_seconds

    #DATA LOADER - PULLING ALTERNATIVE DATA
    def load_alternative_data(
        self,
        series_id,
        source,
        frequency,
        start_date,
        api_load = True,
        usa_spending_params: dict = None    # [USA SPENDING] extra params from series sheet
    ):
        '''
        [Function]
        Loads alternative datasets into the environment

        [Paramters]
        - series_id: Series ID
        - frequency: Frequency of the dataset
        - start_date: Series start date
        - api_load: Boolean for loading from DataStorage
            > True: Pulls from API
            > False: Pull from DataStorage

        [Returns]
        - df: pd.DataFrame containinig the series
        '''
    
        if self.storage.exists(series_id) and api_load == False:
            df = self.storage.load_df(series_id)

        else:
            if series_id == 'fg_index':
                df = self.alternative_data.get_cnbc_fg(
                    headers_list=headers_list
                )

            elif source == 'usas':
                # [USA SPENDING] Pull federal spending time-series
                params = usa_spending_params or {}
                df = self.usa_spending_data.get_spending_over_time(
                    series_id=series_id,
                    spending_group=params.get('spending_group', 'fiscal_year'),
                    award_type_codes=params.get('award_type_codes', None),
                    agency_name=params.get('agency_name', None),
                    value_field=params.get('value_field', 'aggregated_amount'),
                )

            sleep(self.pause_seconds)

        if df is not None and not df.empty:
            df.index = pd.to_datetime(df.index, errors='coerce')
            df.index = df.index.normalize()
            df = df.sort_index()

        return df

    ##########################################################################
    # [POLYMARKET] DATA LOADER - PULLING POLYMARKET PREDICTION MARKET SNAPSHOT
    ##########################################################################

    def load_polymarket_data(
        self,
        series_id: str,
        limit: int = 100,
        api_load: bool = True
    ) -> pd.DataFrame:
        '''
        [Function]
        Fetches a snapshot of Polymarket prediction markets via the Gamma API.

        [Parameters]
        - series_id: Keyword search term passed to Polymarket.get_markets(); pass
                     'all' to return all active markets without keyword filtering.
        - limit:     Max markets per request; default 100.
        - api_load:  True → call the live API; False → load from DataStorage cache.

        [Returns]
        - df: pd.DataFrame indexed by end_date (DatetimeIndex), with columns:
            condition_id (str), question (str), active (bool), closed (bool),
            yes_price (float), no_price (float), volume (float), liquidity (float)

        [Design note — why end_date as index]
        DataStorage.save_df() calls df.index.name = 'date' and saves to CSV with
        index=True.  end_date is the closest natural datetime on a markets snapshot.
        Multi-contract collisions on the same end_date are intentional: each refresh
        REPLACES the file (no pd.concat append), so dedup is never applied.
        '''

        #DATA LOADER - LOAD FROM CACHE IF REQUESTED
        if self.storage.exists(series_id) and api_load == False:
            df = self.storage.load_df(series_id)
            return df

        #DATA LOADER - CALL LIVE GAMMA API
        # Fetch top markets sorted by liquidity descending so financial/macro
        # contracts (deep liquidity) rise to the top. The Gamma API does NOT
        # support server-side keyword filtering — text search is applied
        # client-side below after the fetch.
        # For keyword searches fetch 5x deeper (up to 500) so lower-liquidity
        # financial contracts (e.g. WTI oil, Ukraine ceasefire) are reachable.
        # 'all' keeps the caller-specified limit to avoid pulling a huge feed.
        fetch_limit = limit if series_id == 'all' else min(limit * 5, 500)
        df = self.polymarket_data.get_markets(
            active=True,
            closed=False,
            limit=fetch_limit,
            order='liquidityNum',
            ascending=False
        )

        sleep(self.pause_seconds)

        if df is None or df.empty:
            return pd.DataFrame()

        #DATA LOADER - CLIENT-SIDE KEYWORD FILTER
        # 'all' returns the full liquidity-sorted feed unfiltered.
        # Any other series_id is treated as a case-insensitive substring
        # match against the question text.
        if series_id != 'all':
            mask = df['question'].str.contains(series_id, case=False, na=False)
            df = df[mask]
            if df.empty:
                print(
                    f'DataLoader.load_polymarket_data: '
                    f'no markets matched keyword "{series_id}" '
                    f'in top-{fetch_limit} liquidity-sorted results — '
                    f'try expanding fetch_limit or adding this term to '
                    f'Polymarket once market liquidity grows'
                )
                return pd.DataFrame()

        #DATA LOADER - SET end_date AS DATETIME INDEX
        # Coerce to UTC-naive datetime so DataStorage.save_df() can write index
        df['end_date'] = pd.to_datetime(df['end_date'], errors='coerce', utc=True)
        df['end_date'] = df['end_date'].dt.tz_localize(None)
        df = df.set_index('end_date')
        df.index.name = 'date'

        return df

    ##########################################################################
    # [POLYMARKET HISTORY] DATA LOADER - DAILY TIME-SERIES FOR ONE MARKET
    ##########################################################################

    def load_polymarket_history(
        self,
        condition_id: str,
        start_date: str = None,
        end_date: str = None,
        api_load: bool = True
    ) -> pd.DataFrame:
        '''
        [Function]
        Returns a daily implied-probability time-series for the YES side of
        one Polymarket contract, identified by its condition_id.

        Two API calls are made per market:
          1. CLOB /markets/{condition_id}  → resolves the YES token_id
          2. CLOB /prices-history          → fetches raw price history

        The raw data (minute-level candles from `interval=all`) is resampled
        to daily close prices so the DataFrame matches the economic series
        format used everywhere else in this system.

        [Parameters]
        - condition_id: Hex market identifier from get_markets() column
        - start_date:   'YYYY-MM-DD' incremental start; passed as startTs to
                        the CLOB API. None fetches all history since creation.
        - end_date:     'YYYY-MM-DD' end; passed as endTs. None defaults to now.
        - api_load:     True → live API; False → return cached CSV if it exists.

        [Returns]
        - df: pd.DataFrame indexed by date (DatetimeIndex, daily, UTC-naive)
            > yes_price       (float64): daily closing implied probability of YES (0-1)
            > no_price        (float64): derived NO probability = 1 - yes_price (0-1)
            > spread          (float64): YES minus NO = 2*yes_price - 1 (–1 to +1);
                                         positive → market leans YES, negative → NO
            > days_to_expiry  (int64):   calendar days remaining to resolution date;
                                         0 once market is past end_date
            > question        (object):  market question text (repeated every row for
                                         easy filtering in combined DataFrames)
            > condition_id    (object):  hex condition_id (repeated every row)
            > end_date        (object):  ISO-8601 resolution date string

        [Design note — resampling]
        The CLOB prices-history endpoint returns minute-level candles.
        We call .resample('1D').last() so one row = one calendar day with
        the end-of-day probability. This is the correct grain for overlaying
        against daily economic series (FRED, BLS, yfinance).
        '''

        #DATA LOADER - LOAD FROM CACHE IF REQUESTED
        cache_key = condition_id
        if self.storage.exists(cache_key) and api_load == False:
            df = self.storage.load_df(cache_key)
            return df

        #DATA LOADER - STEP 1: RESOLVE YES TOKEN_ID VIA CLOB /markets/
        market_detail = self.polymarket_data.get_market(condition_id=condition_id)
        tokens = market_detail.get('tokens', [])
        yes_token = next(
            (t for t in tokens if t.get('outcome', '').lower() == 'yes'),
            None
        )

        if yes_token is None:
            print(
                f'DataLoader.load_polymarket_history: '
                f'no YES token found for {condition_id[:16]}...'
            )
            return pd.DataFrame()

        token_id         = yes_token['token_id']
        question         = market_detail.get('question', '')
        end_date_iso     = market_detail.get('end_date_iso', '')  # [EXPANDED] resolution date for days_to_expiry

        sleep(self.pause_seconds)

        #DATA LOADER - STEP 2: FETCH RAW PRICE HISTORY VIA CLOB /prices-history
        # interval='all' returns every candle since market creation.
        # start_date/end_date are forwarded as Unix timestamps (startTs/endTs)
        # so only the incremental slice is fetched on subsequent updates.
        df_raw = self.polymarket_data.get_price_history(
            token_id=token_id,
            interval='all',
            start_date=start_date,
            end_date=end_date
        )

        sleep(self.pause_seconds)

        if df_raw is None or df_raw.empty:
            return pd.DataFrame()

        #DATA LOADER - STEP 3: RESAMPLE MINUTE CANDLES → DAILY CLOSE
        # df_raw index is already UTC-naive DatetimeIndex from get_price_history()
        df_raw = df_raw.set_index('date') if 'date' in df_raw.columns else df_raw
        df_raw.index = pd.to_datetime(df_raw.index).tz_localize(None)
        df_raw.index.name = 'date'

        df_daily = (
            df_raw['price']
            .resample('1D')
            .last()
            .dropna()
            .to_frame(name='yes_price')
        )

        #DATA LOADER - [EXPANDED] DERIVED PROBABILITY METRICS
        # no_price: binary complement of YES for standard binary markets.
        # For perfectly balanced order books yes + no = 1; in practice a small
        # bid-ask spread means yes + no < 1.  Derived here as 1 - yes_price
        # which is a clean daily close approximation sufficient for research.
        df_daily['no_price'] = (1 - df_daily['yes_price']).round(6)

        # spread: how far the market has moved from 50/50 uncertainty.
        # Positive (>0) → market leans YES; Negative (<0) → market leans NO.
        # Useful as a sentiment signal: abs(spread) captures conviction strength.
        df_daily['spread'] = (df_daily['yes_price'] - df_daily['no_price']).round(6)

        #DATA LOADER - [EXPANDED] DAYS TO EXPIRY
        # If the CLOB market record includes end_date_iso, compute the remaining
        # calendar days from each observation to resolution.  This is useful for
        # decaying the signal as the contract approaches expiry.
        if end_date_iso:
            try:
                market_end = pd.Timestamp(end_date_iso).tz_localize(None)
                df_daily['days_to_expiry'] = (
                    (market_end - df_daily.index).days.clip(lower=0)
                )
            except Exception:
                df_daily['days_to_expiry'] = None
        else:
            df_daily['days_to_expiry'] = None

        #DATA LOADER - ADD IDENTIFYING COLUMNS
        df_daily['question']     = question
        df_daily['condition_id'] = condition_id
        df_daily['end_date']     = end_date_iso   # [EXPANDED] resolution date as string column

        return df_daily

    #DATA LOADER - PULLING FINANCIAL DATA FOR A SERIES
    def load_financial_data(
        self,
        symbol,
        api_load = True
    ):
        '''
        [Function]
        Loads financial data into the environment for a symbol
        
        [Paramters]
        - symbol: Selected symbol to pull data for
        - api_load: Boolean for loading from DataStorage
            > True: Pulls from API
            > False: Pull from DataStorage

        [Returns]
        - data: json file with the symbol data
        '''

        #DATA LOADER - LOAD DATA FROM EXITING FILE IF EXISTS
        if self.storage.json_exists(f'{symbol}_financial_data') and api_load == False:
            df = self.storage.json_load(f'{symbol}_financial_data')

        #DATA LOADER - LOAD DATA IF NOT EXISTS
        else:
            cik = self.financial_data.get_cik_from_ticker(ticker=symbol)
            data = self.financial_data.get_company_facts(cik=cik)
            df = self.financial_data.company_facts_df(data=data)
            sleep(self.pause_seconds)

        return df

    #DATA LOADER - PULLING INSIDER DATA FOR A SERIES
    def load_insider_data(
        self,
        symbol,
        form_types: list = None,
        start_date: str = None,
        api_load = True
    ):
        '''
        [Function]
        Loads insider data into the environment for a symbol

        [Parameters]
        - symbol: Selected symbol to pull data for
        - form_types: List of SEC form types to filter for. Forwarded to
          SECEdgar.get_insider_transactions(). Default None -> ['3', '4', '5']
        - start_date: str 'YYYY-MM-DD', forwarded to
          SECEdgar.get_insider_transactions() — [FIX 2026-08-18] None = full
          history (bootstrap/backfill); pass the incremental window on daily
          runs so this isn't an unbounded full re-pull every time.
        - api_load: Boolean for loading from DataStorage
            > True: Pulls from API
            > False: Pull from DataStorage

        [Returns]
        - df: pd.DataFrame containing the series
        '''

        #DATA LOADER - LOAD DATA FROM EXISTING FILE IF EXISTS
        if self.storage.json_exists(f'{symbol}_insider_data') and api_load == False:
            df = self.storage.json_load(f'{symbol}_insider_data')

        #DATA LOADER - LOAD DATA IF NOT EXISTS
        else:
            df = self.financial_data.get_insider_transactions(
                ticker=symbol,
                form_types=form_types,
                start_date=start_date
            )

        return df

    #DATA LOADER - PULLING ECONOMIC DATA FOR A SERIES
    def load_economic_data(
        self,
        series_id,
        source = 'fred',
        api_call_type = 'single',
        frequency = None,
        start_date = None,
        end_date = None,
        transform = None,
        api_load = True,
        api_write = True,
        usda_params: dict = None      # [USDA] commodity/stat/unit params for NASS API
    ):
        '''
        [Function]
        Loads economic data into the environment for a series ID, with
        the option to select which type of source to choose from

        [Parameters]
        - series_dict: Dictionary containing series data
        - source: Source of the provider
            > 'fred': FRED Economic Data
            > 'bls': Bureau of Labor Statistics
            > 'boc': Bank of Canada
            > 'usda': USDA NASS QuickStats  [NEW]
        - type: Boolean for selecting single or multiple datasets
            > single: Single dataset pulls
            > multiple: Multiple dataset pulls
        - frequency: Frequency of the dataset pulls
        - start_date: Start date of series
        - end_date: End date of series
        - api_load: Boolean for loading from DataStorage
            > True: Pulls from API
            > False: Pull from DataStorage
        - api_write: Boolean for writing API call to APIKeyManager
            > Default: True
        - usda_params: dict of NASS API parameters for source='usda'
            > Required keys: commodity_desc, statisticcat_desc, unit_desc
            > Optional keys: agg_level_desc (default 'NATIONAL'),
                             freq_desc       (default 'ANNUAL')

        [Returns]
        - df: pd.DataFrame containing the series
        '''

        #DATA LOADER - LOAD DATA FROM CSV IF EXISTS
        if self.storage.exists(f'{source}_{series_id}') and api_load == False:
            data = self.storage.load_df(f'{source}_{series_id}')

        #DATA LOADER - LOAD DATA IF NOT EXISTS
        else:
            #DATA LOADER - FRED
            if source == 'fred':
                data = self.fred_economic_data.get_fred_data(
                    series_id=series_id,
                    start_date=start_date,
                    end_date=end_date,
                    transform=transform,
                    api_write=api_write
                )

            #DATA LOADER - BLS
            if source == 'bls':

                if api_call_type == 'single':
                    data = self.bls_economic_data.get_bls_data(
                        series_id=series_id,
                        start_date=start_date,
                        end_date=end_date,
                        api_write=api_write
                    )

                else:
                    data = self.bls_economic_data.get_bls_data_multiple(
                        series_id=series_id,
                        start_date=start_date,
                        end_date=end_date,
                        api_write=api_write
                    )

            #DATA LOADER - BOC
            if source == 'boc':
                data = self.boc_economic_data.get_boc_series(
                    series_id=series_id,
                    start_date=start_date,
                    end_date=end_date
                )

            # [USDA] DATA LOADER - USDA NASS QUICKSTATS
            # usda_params carries the commodity/statistic/unit lookup from usda_mapping.
            # Falls back gracefully when the client or params are missing.
            if source == 'usda':
                if self.usda_data is None:
                    raise RuntimeError(
                        'DataLoader: usda_data client is not initialized. '
                        'Add USDAData to DataLoader(usda_data=...) in a10_backtest_research.py.'
                    )
                if not usda_params:
                    raise ValueError(
                        f'DataLoader: usda_params is required for source=usda '
                        f'(series_id={series_id}). Pass commodity_desc, '
                        f'statisticcat_desc, and unit_desc.'
                    )
                data = self.usda_data.get_usda_data(
                    series_id=series_id,
                    commodity_desc=usda_params['commodity_desc'],
                    statisticcat_desc=usda_params['statisticcat_desc'],
                    unit_desc=usda_params['unit_desc'],
                    start_date=start_date,
                    end_date=end_date,
                    agg_level_desc=usda_params.get('agg_level_desc', 'NATIONAL'),
                    freq_desc=usda_params.get('freq_desc', 'ANNUAL'),
                    api_write=api_write
                )

            sleep(self.pause_seconds)

        return data

    # [CFTC CoT] DATA LOADER - COMMITMENTS OF TRADERS
    # cftc_params carries market_code (+ optional report_type) from the series
    # registry entry and is passed through update_series by the caller.
    def load_cftc_data(
        self,
        series_id,
        start_date=None,
        end_date=None,
        cftc_params: dict = None,
        api_write=True
    ):
        '''
        [Function]
        Loads a single CFTC Commitments of Traders market series via CFTCData.

        [Parameters]
        - series_id:  Storage key / CSV filename (e.g. 'cot_gold')
        - start_date: Earliest report date (inclusive); from metadata on updates
        - end_date:   Latest report date (inclusive)
        - cftc_params: dict with 'market_code' (required) and optional 'report_type'
        - api_write:  Whether to register the call with APIKeyManager

        [Returns]
        - df: pd.DataFrame indexed by 'date', or None on an empty pull
        '''
        if self.cftc_data is None:
            raise RuntimeError(
                'DataLoader: cftc_data client is not initialized. '
                'Add CFTCData to DataLoader(cftc_data=...) in the runner.'
            )
        if not cftc_params or not cftc_params.get('market_code'):
            raise ValueError(
                f'DataLoader: cftc_params with a market_code is required for '
                f'source=cftc (series_id={series_id}).'
            )

        data = self.cftc_data.get_cot_data(
            market_code=cftc_params['market_code'],
            start_date=start_date,
            end_date=end_date,
            report_type=cftc_params.get('report_type', 'legacy_fut'),
            api_write=api_write
        )

        sleep(self.pause_seconds)

        return data

    #DATA LOADER - PULLING HISTORICAL DATA FOR A SYMBOL
    def load_symbol(
        self,
        symbol,
        source = None,
        frequency = 'daily',
        api_load = True,

        #IBKR
        duration = None,
        bar_size = None,

        #YAHOO FINANCE
        start_date = None,
        end_date = None
    ):
        
        '''
        [Function]
        Loads ticker data into the environment for a symbol, with the 
        option to select which type of source

        [Parameters]
        - symbol: Ticker symbol to pull
        - source: Source selected for pulling data
            > 'yahoo': Yahoo Finance (yfinance) Library
            > 'ibkr': Interactive Brokers TWS API
        - frequency: Frequency of the data pulls
        - api_load: Boolean for loading from DataStorage
            > True: Pulls from API
            > False: Pull from DataStorage
        - duration: IBKR-only for selected lookback period
        - bar_size: IBKR-only for selected bar size
        - start_date: Yahoo Finance-only for start date of period
        - end_date: Yahoo Finance-only for end date of period

        [Returns]
        - df: pd.DataFrame of Ticker Symbol with OHLCV Data
        '''

        #DATA LOADER - LOAD DATA FROM CSV IF EXISTS
        if self.storage.exists(symbol) and api_load == False:
            df = self.storage.load_df(symbol)

        #DATA LOADER - LOAD DATA IF NOT EXISTS
        else:
            #DATA LOADER - IBKR DATA LOAD
            if source == 'ibkr':
                contract = self.trade_app.create_contract_object(symbol)            
                df = self.trade_app.get_historical_df(
                    contract = contract,
                    duration = duration,
                    bar_size = bar_size,
                    what_to_show = 'ADJUSTED_LAST'
                )

                if df.empty:
                    raise ValueError(f"No historical data retrieved for {symbol}")

            #DATA LOADER - YAHOO FINANCE LOAD
            elif source == 'yahoo':
                df = self.yahoo_api.get_ticker_data(
                    start_date=start_date,
                    end_date=end_date,
                    symbol=symbol
                )

            sleep(self.pause_seconds)

        #DATA LOADER - CONVERT TO DATETIME
        try:
            df['date'] = pd.to_datetime(
                df['date'].astype(str), 
                errors='raise'
            )
        except:
            pass

        return df

    ##########################################################################
    # [OPTIONS CHAIN] DATA LOADER — CURRENT OPTIONS CHAIN SNAPSHOT
    ##########################################################################

    def load_options_chain(
        self,
        symbol: str,
        all_expirations: bool = True,
        api_load: bool = True
    ) -> pd.DataFrame:
        '''
        [Function]
        Fetches a full options chain snapshot for the given ticker via yfinance.
        Each row represents one contract (one strike × expiry × option_type) and
        is stamped with today's date as the index, building up a daily archive
        over successive runs.

        [Parameters]
        - symbol: Ticker symbol — str (e.g. "AAPL")
        - all_expirations: If True, fetch chains for ALL listed expiration dates;
            if False, fetch only the nearest expiration.
            > Default: True (full chain archive)
        - api_load: If False, return from storage only (no API call)
            > Default: True

        [Returns]
        - df: pd.DataFrame with date index (today) and columns:
            ticker, expiration, option_type, strike, last_price, bid, ask,
            implied_volatility, volume, open_interest, in_the_money, contract_symbol
        '''

        if self.storage.exists(symbol) and not api_load:
            return self.storage.load_df(symbol)

        # Fetch chain for one or all expirations
        if all_expirations:
            ticker_obj = yf.Ticker(symbol)
            expirations = ticker_obj.options  # tuple of "YYYY-MM-DD" strings

            # ADDED: raise instead of silently returning empty DataFrame.
            # An empty expirations tuple means the ticker either has no listed options
            # market (not optionable) or is delisted. Raising here lets update_series
            # catch this and write status='no_options' to the registry so the series is
            # permanently skipped on future runs.
            if not expirations:
                raise ValueError(
                    f'no_options_chain: {symbol} returned no expiration dates — '
                    f'ticker may be delisted or not optionable'
                )

            frames = []
            for exp in expirations:
                df_exp = self.yahoo_api.get_options_chain(
                    symbol=symbol,
                    expiration=exp,
                    option_type='both',
                    api_write=False   # key already logged on first call
                )
                if df_exp is not None and not df_exp.empty:
                    frames.append(df_exp)
                sleep(0.3)  # small throttle between expiry requests

            df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        else:
            df = self.yahoo_api.get_options_chain(symbol=symbol, option_type='both')

        if df is not None and not df.empty:
            # Stamp every row with today's date as the time-series index
            today = pd.Timestamp.now().normalize().tz_localize(None)
            df.index = pd.DatetimeIndex([today] * len(df))
            df.index.name = 'date'

        sleep(self.pause_seconds)
        return df

    ##########################################################################
    # [IMPLIED VOLATILITY] DATA LOADER — DAILY IV SCALAR PER TICKER
    ##########################################################################

    def load_implied_volatility(
        self,
        symbol: str,
        api_load: bool = True
    ) -> pd.DataFrame:
        '''
        [Function]
        Fetches the implied volatility for the underlying ticker and returns a
        single-row DataFrame indexed to today's date. Running this daily builds
        a time-series IV archive (one row per trading day).

        [Parameters]
        - symbol: Ticker symbol — str (e.g. "AAPL")
        - api_load: If False, return from storage only (no API call)
            > Default: True

        [Returns]
        - df: pd.DataFrame with date index (today) and columns:
            implied_volatility, source, expiration_used, spot_price
        '''

        if self.storage.exists(symbol) and not api_load:
            return self.storage.load_df(symbol)

        result = self.yahoo_api.get_implied_volatility(symbol=symbol)

        today = pd.Timestamp.now().normalize().tz_localize(None)
        df = pd.DataFrame([{
            'implied_volatility': result.get('implied_volatility'),
            'source':             result.get('source'),
            'expiration_used':    result.get('expiration_used'),
            'spot_price':         result.get('spot_price'),
        }], index=pd.DatetimeIndex([today]))
        df.index.name = 'date'

        sleep(self.pause_seconds)
        return df

#######################################################################################
#DATA UPDATE MANAGER
#######################################################################################

class DataUpdateManager:
    '''
    [Class]
    Orchestrates the DataStorage, DataLoader, and MetadataStorage classes to run 
    scheduled updates to the data

    [Description]
    Checks the MetadataStorage to determine when the last update was made for a series
    If an update is due for an update, pulls the latest data using the DataLoader and
    saves the updated data with the DataStorage class
    '''

    def __init__(
        self,
        loader: DataLoader,
        storage: DataStorage,
        metadata: MetadataStorage,
    ):
        self.loader = loader
        self.storage = storage
        self.metadata = metadata
        self.frequency_deltas = {
            'daily': dt.timedelta(days=1),
            'weekly': dt.timedelta(weeks=1),
            'monthly': pd.DateOffset(months=1),
            'quarterly': pd.DateOffset(months=3),
            'annual': pd.DateOffset(years=1),
            'realtime': dt.timedelta(0),  # [USA SPENDING AWARDS] always eligible for update
        }

    @staticmethod
    def _retry_call(fn, *args, max_retries: int = 3, base_delay: float = 1.0, **kwargs):
        '''
        [Function]
        Executes fn(*args, **kwargs) with up to max_retries attempts and exponential
        backoff for transient failures (network errors, API timeouts, 429s).

        ValueError is re-raised immediately without retry — it is used as a structural
        signal (e.g. no_options_chain) that retrying will not resolve.

        [Parameters]
        - fn: Callable to execute
        - max_retries: Maximum number of attempts (default 3)
        - base_delay: Seconds before first retry; doubles each attempt (1 → 2 → 4s)

        [Returns]
        - Return value of fn on success

        [Raises]
        - Re-raises the last exception after all retries are exhausted
        - Re-raises ValueError immediately (structural errors — no retry)
        '''
        last_exc = None
        for attempt in range(max_retries):
            try:
                return fn(*args, **kwargs)
            except ValueError:
                raise  # structural signal — don't retry
            except Exception as e:
                last_exc = e
                if attempt < max_retries - 1:
                    sleep(base_delay * (2 ** attempt))  # 1s → 2s → 4s
        raise last_exc

    @staticmethod
    def _is_suspiciously_stale(last_obs_ts: pd.Timestamp, now: pd.Timestamp) -> bool:
        '''
        [Function]
        [FIX 2026-07-15, caller moved 2026-08-18] Decides whether a yahoo "no
        new data" result is plausible (weekend/holiday) or suspicious enough
        to warrant a retry before being accepted. Now called from
        a0_data_update.py's orchestration layer (post-batch, low-concurrency
        recheck pass) rather than inline mid-batch — see the [SUPERSEDED
        2026-08-18] note at this method's former call site in update_series().

        Root cause this guards against: a0_data_update.py fetches with 32
        concurrent threads (ThreadPoolExecutor) hitting yfinance simultaneously.
        Observed 2026-07-15: yfinance had 2026-07-14/07-15 data available (
        confirmed via a direct, single-threaded re-fetch) but ~47% of a
        400-ticker sample — including SPY/MSFT/TSLA/QQQ/NVDA/GOOGL/AMZN —
        silently stayed frozen at 2026-07-13 with no exception raised and no
        error logged, while other tickers fetched in the same run at the same
        wall-clock time (e.g. ZM) advanced correctly. A real data-availability
        gap would affect everything queried around the same time equally, so
        this is almost certainly intermittent thread contention in yfinance's
        shared session/cache under 32-way concurrency, not a scheduling or
        upstream-data issue.

        Uses pd.bdate_range (business days, Mon-Fri) rather than a flat day
        count so ordinary weekends don't trigger a retry — a Monday run
        correctly finds Friday's close 3 calendar days back with no gap in
        business-day terms. Real holidays (Thanksgiving, July 4th, etc.) will
        trigger one retry that confirms "still no new data" — a harmless
        extra API call, not a false failure.

        [Parameters]
        - last_obs_ts: tz-naive Timestamp of the last saved observation date
        - now: tz-aware (or naive) Timestamp of the current pipeline run time

        [Returns]
        - bool: True if more than one business day separates last_obs_ts from
          now, i.e. a fresh session should plausibly exist and "no new data"
          deserves a second look before being accepted.
        '''
        now_naive = now.tz_localize(None) if now.tzinfo is not None else now
        business_days = pd.bdate_range(
            start=last_obs_ts.normalize(), end=now_naive.normalize()
        )
        return len(business_days) > 2  # last_obs_ts's own day + >=1 more business day

    def reset_series_state(
        self,
        series_ids: list[str],
        source: str
    ):
        '''
        [Function]
        Hard reset of series state in case there are issues created in the consolidation
        This deletes the stored economic data and clears the metadata run state

        [Parameters]
        - series_ids: List of series IDs to delete and remove
        - source: Source of the listed series IDs
        '''

        for series_id in series_ids:

            if source == 'yahoo':
                type = 'price'

            elif source == 'sec':
                type = 'financial'

            elif source == 'sec_insider':
                type = 'insider'

            elif source in ('bls', 'fred', 'boc', 'usda'):   # [USDA] added usda here
                type = 'economic'

            elif source == 'cnbc':
                type = 'alternative'

            elif source == 'polymarket':                    # [POLYMARKET]
                type = 'prediction_market'

            elif source == 'polymarket_history':           # [POLYMARKET HISTORY]
                type = 'prediction_market_history'

            elif source == 'usas_awards':                  # [USA SPENDING AWARDS]
                type = 'government_award'

            elif source == 'cftc':                         # [CFTC CoT]
                type = 'cot'

            uid = f'{source}_{type}_{series_id}'

            #DATA UPDATE MANAGER - DELETE STORED DATA
            if self.storage.exists(series_id):
                self.storage.delete_df(series_id)

                print(
                    f'DataUpdateManager: {source}_{type}_{series_id} '
                    f'- Deleted stored economic data'
                )

            else:
                print(
                    f'DataUpdateManager: {source}_{type}_{series_id} '
                    f'- No stored data found'
                )

            #DATA UPDATE MANAGER - RESET METADATA STATE
            if uid is not None:
                self.metadata.reset_metadata_run_state(uid=uid)

                print(
                    f'DataUpdateManager: {source}_{type}_{series_id} '
                    f'- Metadata reset'
                )
            
            else:
                print(
                    f'DataUpdateManager: {source}_{type}_{series_id} '
                    f'- UID not found, metadata skipped'
                )

    def compute_start_date(
        self,
        meta: dict,
        default_start_date = '1980-01-01'
    ):
        
        '''
        [Function]
        Calculates the start date based on the earliest date in the default start date
        or the latest date in the repository of data

        [Parameters]
        - meta: dictionary that contains details of the series
        - default_start_date: str format of the earliest start date

        [Returns]
        - start_date: last + start date based on the frequency of the pull in metadata
        '''

        if not meta.get('last_observation_date'):
            return pd.Timestamp(default_start_date)
        
        freq = meta['frequency']
        last_obs = pd.to_datetime(meta['last_observation_date'], utc=True)
        delta = self.frequency_deltas.get(freq)

        if delta is None:
            raise ValueError(f'DataUpdateManager: Error Unsupported Frequency: {freq}')

        start_date = last_obs + delta

        return start_date
        
    def compute_series_start_dates(
        self,
        meta: dict,
        series_ids: list[str],
        default_start_date = '1980-01-01'
    ):
        '''
        [Function]
        Computes the series start dates for a list of series in a multiple API call
        settings

        [Parameters]
        - meta: dict keyed by series_id -> per-series metadata dict (or None per entry
                for brand-new series with no prior pull). Pass {} or None to bootstrap
                every series from default_start_date.
        - series_ids: list of series IDs to pass through and search in the meta
        - default_start_date: str format of the earliest start date

        [Returns]
        - series_start_dates: dictionary containing the series start dates
        '''

        series_start_dates = {}

        for sid in series_ids:

            m = meta.get(sid) if meta else None

            # Brand-new series (no prior metadata): bootstrap from default start date
            # rather than silently dropping it from the queue.
            if not m:
                series_start_dates[sid] = pd.Timestamp(default_start_date)
                continue

            series_start_dates[sid] = self.compute_start_date(m)

        return series_start_dates

    def iterate_series_windows(
        self,
        start_date: pd.Timestamp,
        end_date: pd.Timestamp,
        years: int = 20
    ):
        '''
        [Function]
        Iterates through an execution window in the series batches to capture all of the
        windows between the start_date and the end_date, in the years interval defined

        [Parameters]
        - start_date: pd.Timestamp of the start date of the series
        - end_date: pd.Timestamp of the end date of the series
        - years: int of the years to iterate through (defaults to 20 years)
        '''

        current = start_date
        while current <= end_date:
            yield current, min(
                current + pd.DateOffset(years=20) - pd.DateOffset(days=1),
                end_date
            )

            current += pd.DateOffset(years=20)

    def split_batches(
        self,
        items: list,
        batch_size: int
    ) -> list[list]:
        
        '''
        [Function]
        Obtains the batch size from an iterable list. This is a naive batching based on
        FIFO principles. Batches based on order of the series

        [Parameters]
        - batch_list: List to iterate through
        - batch_size: Size of the batches

        [Returns]
        - list of lists of batches
        '''

        return [
            items[i:i + batch_size]
            for i in range(0, len(items), batch_size)
        ]

    def check_update_due(
        self,
        meta: dict,
        now: pd.Timestamp
    ) -> bool:
        
        '''
        [Function]
        Checks if an update is due based on the metadata frequency provided

        [Parameters]
        - meta: Metadata dictionary for the series
        - now: Current timestamp
        
        [Returns]
        - bool: True if update is due, False otherwise
        '''

        #DATA UPDATE MANAGER - BOOTSTRAP - NO DATA
        if meta is None:
            return True

        # ADDED: terminal lifecycle statuses — never re-attempt these pulls.
        # 'delisted'  → yfinance confirmed no live quote; ticker is dead.
        # 'no_options' → ticker has no listed options chain (not optionable).
        if meta.get('status') in ('delisted', 'no_options'):
            return False

        freq = meta['frequency']
        last_obs = pd.to_datetime(meta['last_observation_date'], utc=True)
        delta = self.frequency_deltas.get(freq)

        #DATA UPDATE MANAGER - UNKNOWN FREQUENCY, THEREFORE SKIP
        if delta is None:
            return False

        next_due = last_obs + delta

        return now >= next_due

    def update_series_multiple(
        self,
        series_ids: list[str],
        source: str,
        frequency: str,
        start_date: str = '1980-01-01',
        transform = None,
        api_write = True
    ):
        '''
        [Function]
        Multiple: Data orchestration layer to determine if updates need to be run on the data,
        then calls the loader to load in the new data, appends the data to the datasets
        if those exist, saves the data, and updates the metadata file with the latest
        pull

        [Parameters]
        - series_id: Series ID. Can be in the format of
            > list[str]: Multiple series IDs, expects the self.api_call_type to be "multiple"
        - start_date: Default start date if there is no data existing
        - source: Source of the data
        - frequency: Frequency of the updated data
        - transform: Economic-data specific for the transformation of data. See DataLoader
        - api_write: Boolean for writing API call to APIKeyManager & MetadataStorage
            > Default: True

        [Returns]
        - SKIPPED: Data refresh was skipped as there was no new update to be pulled
        - ERROR: Data refresh returned an error - check the metadata file for details
        - NO NEW ROWS: Data refresh was completed with no new rows pulled
        - UPDATED: Data refresh was successfully completed with new rows pulled
        '''

        ##########################################################################
        #DATA UPDATE MANAGER - DETERMINE DATE RANGE
        ##########################################################################
        #region

        today = pd.Timestamp.today().normalize()
        now = pd.Timestamp.now(tz='US/Eastern')
        uids = {}
        metas = {}

        #DATA UPDATE MANAGER - GENERATING A UID FOR PASSING
        if source == 'yahoo':
            type = 'price'

        elif source == 'sec':
            type = 'financial'

        elif source in ('bls', 'fred', 'boc'):
            type = 'economic'

        elif source == 'cnbc':
            type = 'alternative'

        #DATA UPDATE MANAGER - CHECK IF UID IS VALID FOR PASSING AND ADD TO LIST
        for i, series_id in enumerate(series_ids):

            uid = f'{source}_{type}_{series_id}'

            try:
                meta = self.metadata.get(uid)

            except PermissionError as e:
                print(f'DataUpdateManager: {source}_{series_id} - PermissionError: Skipped')
                continue

            #DATA UPDATE MANAGER - CREATE A BOOLEAN CHECK FOR METADATA
            has_metadata = meta is not None

            #DATA UPDATE MANAGER - FREQUENCY
            if has_metadata and not self.check_update_due(meta, now):
                print(f'DataUpdateManager: {source}_{series_id} - Skipped (update not due)')
                continue

            uids[series_id] = uid
            # Build per-series metadata dict for compute_series_start_dates so each
            # series resolves its own last_observation_date instead of inheriting
            # whichever meta the loop happened to leak last.
            metas[series_id] = meta

            print(f'DataUpdateManager: [{i+1}] {source}_{series_id} - Series Added to Queue')

        #endregion

        ##########################################################################
        #DATA UPDATE MANAGER - FETCH DATA
        ##########################################################################
        #region

        #BLS
        if source == 'bls':

            window_groups = defaultdict(list)
            dfs = defaultdict(list)
            last_error = None

            ######################################################################
            #DATA UPDATE MANAGER - START DATES AND TRACK - NO INFINITE LOOPS
            ######################################################################
            #region

            series_start_dates = self.compute_series_start_dates(
                meta=metas,
                series_ids=list(uids.keys()),
                default_start_date=start_date
            )

            series_state = {
                series_id: {
                    'exhausted': False,
                    'first_non_empty_found': False
                }
                for series_id in series_start_dates
            }

            #endregion

            ######################################################################
            #DATA UPDATE MANAGER - BUILD MULTI-WINDOW GROUPS
            ######################################################################
            #region

            for series_id, series_start in series_start_dates.items():

                if series_start is None:
                    continue

                #DATA UPDATE MANAGER - RESUME FROM LAST STORED DATE IF EXISTS
                if self.storage.exists(series_id):
                    df_existing = self.storage.load_df(series_id)
                    if df_existing is not None and not df_existing.empty:
                        series_start = df_existing.index.max() + pd.DateOffset(days=1)

                #DATA UPDATE MANAGER - ITERATE 18-YEAR WINDOWS UNTIL TODAY
                # series_start may carry a UTC tz from compute_start_date; today is
                # tz-naive, so strip the tz to keep the comparison legal.
                window_start = series_start
                if hasattr(window_start, 'tz') and window_start.tz is not None:
                    window_start = window_start.tz_localize(None)

                while window_start <= today:
                    window_end = min(
                        window_start + pd.DateOffset(years=18) - pd.DateOffset(days=1),
                        today
                    )

                    #APPEND THE WINDOW SERIES
                    window_groups[(window_start, window_end)].append(series_id)

                    #ADVANCE TO NEXT WINDOW (stride matches window length; no gap)
                    window_start = window_start + pd.DateOffset(years=18)

                '''
                #HISTORICAL RUN FOR CREATING WINDOWS
                for window_start, window_end in self.iterate_series_windows(
                    start_date=series_start,
                    end_date=today
                ):
                    window_groups[(window_start, window_end)].append(series_id)
                '''

            print(f'DataUpdateManager: Total Window Groups: {len(window_groups)}')
            print(f'DataUpdateManager: Total Queued Series: {len(uids)}')

            #endregion

            ######################################################################
            #DATA UPDATE MANAGER - BATCH WITHIN WINDOWS (50 MAX)
            ######################################################################
            #region

            for (window_start, window_end), window_series_ids in window_groups.items():

                series_in_window = list(dict.fromkeys(window_series_ids))
                if not series_in_window:
                    continue

                batches = list(self.split_batches(items=series_in_window, batch_size=40))
                for i, batch in enumerate(batches, start=1):

                    try:

                        #API CALL
                        window_result = self.loader.load_economic_data(
                                series_id=batch,
                                api_call_type='multiple',
                                source=source,
                                frequency=frequency,
                                start_date=window_start.strftime('%Y-%m-%d'),
                                end_date=window_end.strftime('%Y-%m-%d'),
                                transform=transform,
                                api_write=api_write
                            )
                        
                        print(
                            f'DataUpdateManager: Window Pulling Batch {i}/{len(batches)} '
                            f'| Series Count: {len(batch)}'
                        )
                        
                        #ACCUMULATE WINDOW RESULTS PER SERIES
                        for series_id, df in window_result.items():
                            if df is not None and not df.empty:
                                dfs[series_id].append(df)

                    except Exception as e:
                        last_error = str(e)
                        print(
                            f'DataUpdateManager: Error {source} '
                            f'Window {window_start.date()} - {window_end.date()}'
                            f'Batch {batch} - {last_error}'
                        )

                    #DATA UPDATE MANAGER - FORCE SLEEP
                    sleep(2)

            print(f'DataUpdateManager: Series Returned w/ Data: {len(dfs)}')

            #endregion

            ######################################################################
            #DATA UPDATE MANAGER - DETERMINISTIC APPEND AND EXHAUSTION
            ######################################################################
            
            for series_id, df_list in dfs.items():

                uid = uids[series_id]

                #STEP 1A - COMBINE ALL WINDOWS FOR THIS SERIES
                df_new = (
                    pd.concat(df_list)
                        .sort_index()
                        .loc[lambda x: ~x.index.duplicated(keep='last')]
                        if df_list else None
                )

                #STEP 1B - CHECK IF DATA ALREADY EXISTS
                df_existing = (
                    self.storage.load_df(series_id)
                    if self.storage.exists(series_id)
                    else None
                )

                ##################################################################
                #STEP 2A - PULL EXHAUSTION CONDITION
                ##################################################################
                #region

                if df_new is None or df_new.empty:

                    if df_existing is not None:

                        #MARK EXHAUSTION ONLY AFTER FIRST VALID PULL
                        #CASE 1 - SERIES ALREADY HAD DATA & NO NEW - POSSIBLE EXHAUSTION
                        if series_state[series_id]['first_non_empty_found']:
                            series_state[series_id]['exhausted'] = True

                            print(
                                f'DataUpdateManager: {source}_{series_id} '
                                f'- Data skipped (series exhausted or no new data in window)'
                            )

                        #CASE 2 - EXISTING STORAGE BUT NO VALID PULL YET
                        else:
                            print(
                                f'DataUpdateManager: {source}_{series_id} '
                                f'- Data skipped (no new data in this window yet)'
                            )

                        #UPDATE METADATA
                        if api_write:
                            self.metadata.update_metadata_run_state(
                                uid=uid,
                                last_error=None,
                                last_pull_rows=0
                            )

                    else:

                        #CASE 3 - NO EXISTING DATA - WINDOW BEFORE SERIES START
                        print(
                            f'DataUpdateManager: {source}_{series_id} '
                            f'- Data skipped (empty window before series start)'
                        )

                    continue

                #CASE 4 - MARK VALID DATA WAS FOUND AT LEAST ONCE
                if not series_state[series_id]['first_non_empty_found']:
                    print(
                        f'DataUpdateManager: {source}_{series_id} '
                        f'- First valid data window detected'
                    )

                series_state[series_id]['first_non_empty_found'] = True

                #endregion

                ##################################################################
                #STEP 2C - EXISTING DATA & DATA PULLED CONDITION
                ##################################################################
                #region

                if df_existing is not None and not df_existing.empty:
                    last_existing_ts = df_existing.index.max()
                    df_new = df_new[df_new.index > last_existing_ts]

                    df = (
                        pd.concat([df_existing, df_new])
                        .sort_index()
                        .loc[lambda x: ~x.index.duplicated(keep='last')]
                    )

                else:
                    df = df_new
                
                rows_appended = len(df_new)

                #endregion

                ##################################################################
                #STEP 3 - SAVE THE DATAFRAME
                ##################################################################
                #region

                if api_write:
                    self.storage.save_df(
                        uid=uid,
                        symbol=series_id,
                        df=df,
                        source=source,
                        type=type,
                        frequency=frequency,
                        last_pull_rows=rows_appended,
                        last_error=last_error
                    )   
                
                else:
                    self.storage.save_df(
                        update_metadata=False,
                        symbol=series_id,
                        df=df
                    )

                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Data updated with {rows_appended} new rows'
                )

                #endregion

            return 'UPDATED'

        #endregion

    # ──────────────────────────────────────────────────────────────────────────
    # [USA SPENDING AWARDS] Self-contained update path for transactional records
    # ──────────────────────────────────────────────────────────────────────────

    def _update_awards_series(
        self,
        series_id: str,
        frequency: str = 'realtime',
        start_date: str = '2007-10-01',
        usa_spending_params: dict = None,
        api_write: bool = True,
    ) -> pd.DataFrame:
        '''
        [Function]
        Handles the full incremental update cycle for usas_awards series.
        Bypasses DataStorage.load_df / save_df (which expect a date index).
        Deduplicates by Award ID; metadata tracks Last Modified Date.

        [Parameters]
        - series_id:          Storage key (CSV filename without extension)
        - frequency:          Always 'realtime' — check_update_due always True
        - start_date:         Bootstrap start when no existing file. Default: 2007-10-01
        - usa_spending_params: Dict with award_type_codes, agency_name
        - api_write:          Whether to update metadata and API key log

        [Returns]
        - df: Full combined DataFrame (existing + new rows), or None on error
        '''

        source  = 'usas_awards'
        type_   = 'government_award'
        uid     = f'{source}_{type_}_{series_id}'
        params  = usa_spending_params or {}

        # [USA SPENDING AWARDS] File path via storage (consistent naming)
        csv_path = self.storage.selected_file_path(series_id)

        # [USA SPENDING AWARDS] Load existing flat CSV (no date index)
        df_existing = None
        if csv_path.exists():
            try:
                df_existing = pd.read_csv(csv_path, dtype=str)
                if 'Award Amount' in df_existing.columns:
                    df_existing['Award Amount'] = pd.to_numeric(
                        df_existing['Award Amount'], errors='coerce'
                    )
            except Exception as exc:
                print(f'DataUpdateManager: {source}_{series_id} - CSV read error: {exc}')
                df_existing = None

        # [USA SPENDING AWARDS] Determine incremental start date
        # On first run → use start_date (bootstrap). On subsequent runs → latest
        # Last Modified Date in existing CSV minus 1 day overlap.
        award_start = start_date
        if df_existing is not None and not df_existing.empty:
            if 'Last Modified Date' in df_existing.columns:
                max_lmd = pd.to_datetime(
                    df_existing['Last Modified Date'], errors='coerce'
                ).max()
                if pd.notna(max_lmd):
                    award_start = (max_lmd - dt.timedelta(days=1)).strftime('%Y-%m-%d')

        print(
            f'DataUpdateManager: {source}_{series_id} '
            f'- Pulling from {award_start} to {dt.date.today().isoformat()}'
        )

        # [USA SPENDING AWARDS] Resolve params — guard against NaN from Excel
        _raw_codes = params.get('award_type_codes', '')
        if isinstance(_raw_codes, str) and _raw_codes.strip() not in ('', 'nan', 'None'):
            award_type_codes = [c.strip() for c in _raw_codes.split(',') if c.strip()]
        elif isinstance(_raw_codes, list):
            award_type_codes = _raw_codes
        else:
            award_type_codes = ['A', 'B', 'C', 'D']

        _raw_agency = params.get('agency_name', '')
        agency_name = (
            str(_raw_agency).strip()
            if _raw_agency and str(_raw_agency).strip() not in ('', 'nan', 'None')
            else None
        )

        # [USA SPENDING AWARDS] Fetch via get_awards()
        try:
            df_new = self.loader.usa_spending_data.get_awards(
                series_id=series_id,
                award_type_codes=award_type_codes,
                start_date=award_start,
                end_date=dt.date.today().isoformat(),
                date_type='last_modified_date',
                sort_field='Last Modified Date',
                sort_order='desc',
                page_size=100,
                max_pages=20,
                agency_name=agency_name,
                api_write=api_write,
            )
            last_error = None
        except Exception as exc:
            last_error = str(exc)
            df_new = None

        # [USA SPENDING AWARDS] Handle fetch error
        if last_error is not None:
            print(
                f'DataUpdateManager: {source}_{series_id} '
                f'- Error: {last_error}'
            )
            if api_write:
                self.metadata.update_metadata_run_state(
                    uid=uid, last_error=last_error, last_pull_rows=0
                )
            return df_existing

        # [USA SPENDING AWARDS] Handle empty pull
        if df_new is None or df_new.empty:
            print(
                f'DataUpdateManager: {source}_{series_id} '
                f'- No new data - Data Loaded from Existing'
            )
            if api_write:
                self.metadata.update_metadata_run_state(
                    uid=uid, last_error=None, last_pull_rows=0
                )
            return df_existing

        last_pull_rows = len(df_new)

        # [USA SPENDING AWARDS] Combine existing + new; deduplicate by Award ID
        if df_existing is not None and not df_existing.empty:
            df_combined = pd.concat(
                [df_existing, df_new.astype(str)], ignore_index=True
            )
        else:
            df_combined = df_new.copy()

        if 'Award ID' in df_combined.columns:
            df_combined.drop_duplicates(
                subset=['Award ID'], keep='last', inplace=True
            )

        df_combined.reset_index(drop=True, inplace=True)

        # [USA SPENDING AWARDS] Always save flat CSV — data persistence is not
        # gated on api_write (api_write only controls registry/key-log updates).
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        df_combined.to_csv(csv_path, index=False)

        # [USA SPENDING AWARDS] Update series_registry metadata + patch params
        if api_write:
            lmd_series = pd.to_datetime(
                df_combined.get('Last Modified Date', pd.Series(dtype=str)),
                errors='coerce'
            )
            last_obs  = lmd_series.max()
            first_obs = lmd_series.min()
            last_obs_str  = last_obs.strftime('%Y-%m-%d')  if pd.notna(last_obs)  else dt.date.today().isoformat()
            first_obs_str = first_obs.strftime('%Y-%m-%d') if pd.notna(first_obs) else start_date

            self.metadata.update_metadata(
                data=df_combined,
                uid=uid,
                series_id=series_id,
                source=source,
                type=type_,
                frequency=frequency,
                first_observation_date=first_obs_str,
                last_observation_date=last_obs_str,
                last_pull_rows=last_pull_rows,
                last_error=None,
                storage_path=str(csv_path),
            )

            # [USA SPENDING AWARDS] Persist routing params (award_type_codes,
            # agency_name) into the registry so a0_data_update.py can read them
            # without needing inputs.xlsx at runtime.
            with self.metadata._lock:
                _reg = self.metadata.json_io_manager._read(path=self.metadata.path)
                if uid in _reg:
                    _reg[uid]['award_type_codes'] = str(_raw_codes).strip()
                    _reg[uid]['agency_name'] = (
                        str(_raw_agency).strip()
                        if _raw_agency and str(_raw_agency).strip() not in ('', 'nan', 'None')
                        else ''
                    )
                self.metadata.json_io_manager._write(path=self.metadata.path, data=_reg)

        print(
            f'DataUpdateManager: {source}_{series_id} '
            f'- Updated with {last_pull_rows} new rows '
            f'(total on file: {len(df_combined)})'
        )
        return df_combined

    def update_series(
        self,
        series_id: str,
        source: str,
        frequency: str,
        start_date: str = '1980-01-01',
        transform = None,
        form_types: list = None,
        usda_params: dict = None,                  # [USDA] commodity/stat/unit params for NASS API
        usa_spending_params: dict = None,          # [USA SPENDING] spending_group/award_type_codes/agency_name/value_field
        cftc_params: dict = None,                  # [CFTC CoT] market_code/report_type routing params
        api_write = True
    ):

        '''
        [Function]
        Single: Data orchestration layer to determine if updates need to be run on the data,
        then calls the loader to load in the new data, appends the data to the datasets
        if those exist, saves the data, and updates the metadata file with the latest
        pull

        [Parameters]
        - series_id: Series ID. Can be in the format of
            > str: Single series ID, expects the self.api_call_type to be "single"
        - start_date: Default start date if there is no data existing
        - source: Source of the data
        - frequency: Frequency of the updated data
        - transform: Economic-data specific for the transformation of data. See DataLoader
        - api_write: Boolean for writing API call to APIKeyManager & MetadataStorage
            > Default: True

        [Returns]
        - SKIPPED: Data refresh was skipped as there was no new update to be pulled
        - ERROR: Data refresh returned an error - check the metadata file for details
        - NO NEW ROWS: Data refresh was completed with no new rows pulled
        - UPDATED: Data refresh was successfully completed with new rows pulled
        '''

        # [USA SPENDING AWARDS] Award-level data uses a flat (non-date-indexed) CSV.
        # Bypass the standard date-index load/save path entirely.
        if source == 'usas_awards':
            return self._update_awards_series(
                series_id=series_id,
                frequency=frequency,
                start_date=start_date,
                usa_spending_params=usa_spending_params,
                api_write=api_write,
            )

        ##########################################################################
        #DATA UPDATE MANAGER - LOAD EXISTING DATA (IF ANY)
        ##########################################################################
        #region

        if self.storage.exists(series_id):
            df_existing = self.storage.load_df(series_id)
            force_refresh = df_existing.empty  # Empty file → force full pull from inception
            if force_refresh:
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Empty CSV detected - forcing full refresh'
                )
        else:
            df_existing = None
            force_refresh = False

        #endregion

        ##########################################################################
        #DATA UPDATE MANAGER - DETERMINE DATE RANGE
        ##########################################################################
        #region
        now = pd.Timestamp.now(tz='US/Eastern')

        #DATA UPDATE MANAGER - GENERATING A UID FOR PASSING
        if source == 'yahoo':
            type = 'price'

        elif source == 'sec':
            type = 'financial'

        elif source == 'sec_insider':
            type = 'insider'

        elif source in ('bls', 'fred', 'boc', 'usda'):   # [USDA] added usda here
            type = 'economic'

        elif source == 'cnbc':
            type = 'alternative'

        elif source == 'polymarket':              # [POLYMARKET]
            type = 'prediction_market'

        elif source == 'polymarket_history':     # [POLYMARKET HISTORY]
            type = 'prediction_market_history'

        elif source == 'options_chain':          # [OPTIONS CHAIN]
            type = 'options_chain'

        elif source == 'implied_volatility':     # [IMPLIED VOLATILITY]
            type = 'implied_volatility'

        elif source == 'usas_awards':            # [USA SPENDING AWARDS]
            type = 'government_award'

        elif source == 'cftc':                   # [CFTC CoT]
            type = 'cot'

        uid = f'{source}_{type}_{series_id}'

        try:
            meta = self.metadata.get(uid)

        except PermissionError as e:

            if df_existing is not None and not df_existing.empty:
                df = df_existing
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- PermissionError: Update Skipped '
                    f'- Data Loaded from Existing'
                )
            
            else:
                df = None
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- PermissionError: Update Skipped '
                    f'- Data Not Loaded'
                )

            return df

        has_metadata = meta is not None

        #DATA UPDATE MANAGER - FREQUENCY
        if has_metadata and not self.check_update_due(meta, now) and not force_refresh:

            if df_existing is not None and not df_existing.empty:
                df = df_existing
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Update not due '
                    f'- Data Loaded from Existing'
                )
            
            else:
                df = None
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Update not due '
                    f'- Data Not Loaded'
                )

            return df

        if has_metadata and not force_refresh:
            last_obs_ts = pd.to_datetime(meta['last_observation_date']).tz_localize(None)
            start_date = last_obs_ts.strftime('%Y-%m-%d')

        else:
            last_obs_ts = None
            start_date = start_date
        
        end_date = now.strftime('%Y-%m-%d')

        #endregion

        ##########################################################################
        #DATA UPDATE MANAGER - FETCH DATA
        ##########################################################################
        #region

        if source == 'yahoo':

            # [FIX 2026-07-04] yfinance treats `end` as EXCLUSIVE: end=today drops
            # the most recent completed session whenever a run happens after that
            # day's close. Use tomorrow as the exclusive bound so the fetch always
            # includes today's bar once it exists.
            _yahoo_end = (now + pd.Timedelta(days=1)).strftime('%Y-%m-%d')

            # [FIX 2026-07-04] Re-fetch a small overlap window before the last saved
            # observation so the final bar is refreshed on each pull. This heals
            # partial intraday bars and rows damaged by interrupted writes; the
            # keep='last' dedup in the combine step prefers the freshly fetched rows.
            _yahoo_start = (
                (last_obs_ts - pd.Timedelta(days=5)).strftime('%Y-%m-%d')
                if last_obs_ts is not None else start_date
            )

            try:
                # ADDED: _retry_call wraps the fetch with up to 3 in-run attempts
                # (1s → 2s → 4s backoff) for transient network/API errors. Empty returns
                # (df_new = None) are not exceptions and fall through to the counter logic below.
                df_new = self._retry_call(
                    self.loader.load_symbol,
                    symbol=series_id,
                    source=source,
                    frequency=frequency,
                    start_date=_yahoo_start,
                    end_date=_yahoo_end
                )

                last_error = None

            except Exception as e:
                last_error = str(e)

        elif source == 'sec':
            try:
                df_new = self.loader.load_financial_data(
                    symbol=series_id
                )

                last_error = None
            
            except Exception as e:
                last_error = str(e)
        
        elif source == 'sec_insider':
            try:
                # [FIX 2026-08-18] Was not forwarding start_date at all, so every
                # call — daily incremental or not — re-fetched and re-parsed a
                # ticker's ENTIRE filing history. start_date here is already the
                # incremental window computed above (last_observation_date) once
                # metadata exists, or the full-history default on a fresh/reset
                # series (e.g. right after a bootstrap reset) — same pattern every
                # other source in this method already follows.
                df_new = self.loader.load_insider_data(
                    symbol=series_id,
                    form_types=form_types,
                    start_date=start_date,
                )

                last_error = None

            except Exception as e:
                last_error = str(e)

        #DATA UPDATE MANAGER - SINGLE SERIES (FRED / BLS / BOC)
        elif source in ('bls', 'fred', 'boc'):

            try:
                df_new = self.loader.load_economic_data(
                    series_id=series_id,
                    source=source,
                    frequency=frequency,
                    start_date=start_date,
                    end_date=end_date,
                    transform=transform,
                    api_write=api_write
                )

                last_error = None

            except Exception as e:
                last_error = str(e)

        # [USDA] DATA UPDATE MANAGER - USDA NASS QUICKSTATS
        # usda_params carries commodity_desc / statisticcat_desc / unit_desc from
        # the usda_mapping sheet and is passed through update_series by the caller.
        elif source == 'usda':

            try:
                df_new = self.loader.load_economic_data(
                    series_id=series_id,
                    source=source,
                    frequency=frequency,
                    start_date=start_date,
                    end_date=end_date,
                    usda_params=usda_params,
                    api_write=api_write
                )

                last_error = None

            except Exception as e:
                last_error = str(e)
              
        elif source == 'cnbc':

            try:
                df_new = self.loader.load_alternative_data(
                    series_id=series_id,
                    source=source,
                    frequency=frequency,
                    start_date=start_date
                )

                last_error = None

            except Exception as e:
                last_error = str(e)

        ##########################################################################
        # [POLYMARKET] FETCH - SNAPSHOT BRANCH
        # Polymarket is a fresh snapshot, not an incremental time series.
        # We bypass the append/concat logic below by fetching, saving, and
        # returning early so the generic "combine existing + new" block is
        # never reached.  Each call overwrites the stored CSV with the latest
        # market state, preserving only the most recent snapshot.
        ##########################################################################
        elif source == 'polymarket':

            try:
                df_new = self.loader.load_polymarket_data(
                    series_id=series_id       # treated as keyword filter
                )
                last_error = None

            except Exception as e:
                last_error = str(e)
                df_new = None

            # [POLYMARKET SNAPSHOT] SHORT-CIRCUIT: SAVE AND RETURN IMMEDIATELY
            if last_error is None and df_new is not None and not df_new.empty:
                last_pull_rows = len(df_new)
                if api_write:
                    self.storage.save_df(
                        uid=uid,
                        symbol=series_id,
                        df=df_new,
                        source=source,
                        type=type,
                        frequency=frequency,
                        last_pull_rows=last_pull_rows,
                        last_error=None
                    )
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Snapshot saved with {last_pull_rows} markets'
                )
                return df_new

            else:
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Error or empty snapshot - {last_error}'
                )
                return df_existing if df_existing is not None else None

        ##########################################################################
        # [POLYMARKET HISTORY] FETCH - INCREMENTAL TIME-SERIES BRANCH
        # Unlike the snapshot branch above, history IS a genuine time series.
        # We let it flow through the standard append + deduplicate + save logic
        # below (no early return), so each run only fetches the delta since
        # the last observation date stored in metadata.
        ##########################################################################
        elif source == 'polymarket_history':

            try:
                df_new = self.loader.load_polymarket_history(
                    condition_id=series_id,
                    # start_date is set from metadata last_observation_date
                    # above, so only new candles are fetched on each run
                    start_date=start_date if has_metadata else None,
                    end_date=end_date
                )
                last_error = None

            except Exception as e:
                last_error = str(e)
                df_new = None

        ##########################################################################
        # [OPTIONS CHAIN] FETCH — DAILY SNAPSHOT, APPEND-BY-DATE ARCHIVE
        # Each run stamps today's chain with today's date as the index.
        # De-duplication uses (date, expiration, option_type, strike) as the
        # composite key so multiple strikes/expirations per day are preserved
        # while repeat pulls on the same day do not create duplicate rows.
        ##########################################################################
        elif source == 'options_chain':

            try:
                # ADDED: _retry_call retries on transient network errors only.
                # ValueError('no_options_chain: ...') is re-raised immediately — it is a
                # structural signal that retrying within the same run will not resolve.
                df_new = self._retry_call(
                    self.loader.load_options_chain,
                    symbol=series_id,
                    all_expirations=True
                )
                last_error = None

            except ValueError as e:
                last_error = str(e)
                df_new = None

                # 'no_options_chain' is raised by load_options_chain when ticker.options
                # returns an empty tuple (ticker delisted or not optionable).
                # Strategy: 3-strike rule across daily runs before marking terminal.
                # On the 3rd strike, cross-check the underlying price series and/or
                # fast_info to distinguish 'delisted' from 'no_options'.
                if 'no_options_chain' in last_error:
                    prev_strikes = (meta.get('consecutive_empty_pulls', 0) if meta else 0)
                    new_strikes  = prev_strikes + 1

                    if new_strikes >= 3:
                        # ── Step 1: check price-series registry for the same ticker ──
                        # If the corresponding yahoo_price entry is already marked
                        # 'delisted', inherit that status — saves an extra API call.
                        price_uid  = f'yahoo_price_{series_id}'
                        price_meta = self.metadata.get(price_uid)
                        _terminal  = 'delisted' if (
                            price_meta and price_meta.get('status') == 'delisted'
                        ) else None

                        # ── Step 2: fast_info probe if registry didn't resolve it ──
                        if _terminal is None:
                            try:
                                fi = yf.Ticker(series_id).fast_info
                                lp = getattr(fi, 'last_price', None)
                                mc = getattr(fi, 'market_cap', None)
                                _terminal = 'delisted' if (lp is None and mc is None) else 'no_options'
                            except Exception:
                                _terminal = 'no_options'  # can't confirm dead → assume not optionable

                        if has_metadata and api_write:
                            self.metadata.update_metadata_run_state(
                                uid=uid,
                                last_error=last_error,
                                last_pull_rows=0,
                                status=_terminal,
                                consecutive_empty_pulls=new_strikes
                            )
                        print(
                            f'DataUpdateManager: {source}_{series_id} '
                            f'- {new_strikes} consecutive empty chains — marked {_terminal}'
                        )
                    else:
                        # Under threshold — increment counter, retry tomorrow
                        if has_metadata and api_write:
                            self.metadata.update_metadata_run_state(
                                uid=uid,
                                last_error=last_error,
                                last_pull_rows=0,
                                consecutive_empty_pulls=new_strikes
                            )
                        print(
                            f'DataUpdateManager: {source}_{series_id} '
                            f'- No options chain ({new_strikes}/3 strikes) — will retry'
                        )
                    return df_existing if df_existing is not None else None

            except Exception as e:
                last_error = str(e)
                df_new = None

            if last_error is None and df_new is not None and not df_new.empty:
                # Combine with existing archive and de-duplicate on composite key
                if df_existing is not None and not df_existing.empty:
                    df_combined = pd.concat([df_existing, df_new])
                    df_combined = df_combined.reset_index()
                    df_combined = df_combined.drop_duplicates(
                        subset=['date', 'expiration', 'option_type', 'strike'],
                        keep='last'
                    )
                    df_combined = df_combined.set_index('date').sort_index()
                    # [BUG FIX #2] Cap the index to today's pull date. If df_existing
                    # was saved with expiry dates as the index (rather than pull dates),
                    # df_combined.index.max() would be a far-future expiry date.
                    # That corrupts last_observation_date in metadata and permanently
                    # blocks check_update_due. Only pull dates (≤ today) are valid rows.
                    pull_date_cap = pd.Timestamp.now().normalize().tz_localize(None)
                    df_combined = df_combined.loc[df_combined.index <= pull_date_cap]
                else:
                    df_combined = df_new

                last_pull_rows = len(df_new)
                if api_write:
                    self.storage.save_df(
                        uid=uid,
                        symbol=series_id,
                        df=df_combined,
                        source=source,
                        type=type,
                        frequency=frequency,
                        last_pull_rows=last_pull_rows,
                        last_error=None
                    )
                else:
                    # [BUG FIX #1] Save CSV without updating metadata when api_write=False.
                    # The daily a0_data_update.py worker defaults api_write=False, so without
                    # this branch the options chain is fetched every run but never written to
                    # disk. All other sources have this fallback in the shared tail; the
                    # options chain early-return path was missing it.
                    self.storage.save_df(
                        update_metadata=False,
                        symbol=series_id,
                        df=df_combined
                    )
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Snapshot saved: {last_pull_rows} new contracts '
                    f'({len(df_combined)} total rows)'
                )
                return df_combined

            else:
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Error or empty snapshot — {last_error}'
                )
                return df_existing if df_existing is not None else None

        ##########################################################################
        # [IMPLIED VOLATILITY] FETCH — DAILY SCALAR, STANDARD APPEND LOGIC
        # One row per date; flows through the standard concat + dedup path below.
        ##########################################################################
        elif source == 'implied_volatility':

            try:
                df_new = self.loader.load_implied_volatility(symbol=series_id)
                last_error = None

            except Exception as e:
                last_error = str(e)
                df_new = None

        ##########################################################################
        # [USA SPENDING] FETCH — ANNUAL FISCAL-YEAR TIME-SERIES
        # Returns one row per fiscal year (index = Sep 30 of that FY).
        # Flows through the standard append + dedup path below.
        ##########################################################################
        elif source == 'usas':

            try:
                df_new = self.loader.load_alternative_data(
                    series_id=series_id,
                    source=source,
                    frequency=frequency,
                    start_date=start_date,
                    usa_spending_params=usa_spending_params,
                )
                last_error = None

            except Exception as e:
                last_error = str(e)
                df_new = None

        ##########################################################################
        # [CFTC CoT] FETCH — WEEKLY TIME-SERIES
        # One row per report week (Tuesday-dated). Flows through the standard
        # append + dedup + save tail below (no early return). market_code and
        # report_type are read from the registry entry and passed via cftc_params.
        ##########################################################################
        elif source == 'cftc':

            try:
                df_new = self.loader.load_cftc_data(
                    series_id=series_id,
                    start_date=start_date,
                    end_date=end_date,
                    cftc_params=cftc_params,
                    api_write=api_write
                )
                last_error = None

            except Exception as e:
                last_error = str(e)
                df_new = None

        else:
            last_error = f'Unknown data_type: {source}'

        #endregion

        ##########################################################################
        #DATA UPDATE MANAGER - HANDLE EMPTY PULLS
        ##########################################################################
        #region

        if last_error is not None:
            last_pull_rows = 0

            if has_metadata:

                if api_write:
                    self.metadata.update_metadata_run_state(
                        uid=uid,
                        last_error=last_error,
                        last_pull_rows=last_pull_rows
                    )

            if df_existing is not None and not df_existing.empty:
                df = df_existing
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Error fetching - {last_error} '
                    f'- Data Loaded from Existing'
                )

            else:
                df = None
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- Error fetching - {last_error} '
                    f'- Data Not Loaded'
                )

            return df

        #DATA UPDATE MANAGER - FILTER ROWS STRICTLY AFTER LAST OBSERVATION
        if has_metadata and df_new is not None and not df_new.empty:

            #DATA UPDATE MANAGER - CONVERT TO DATETIME INDEX
            if source == 'sec_insider':
                if 'transaction_date' in df_new.columns:
                    df_new['transaction_date'] = pd.to_datetime(
                        df_new['transaction_date'], errors='coerce')
                    df_new = df_new.dropna(subset=['transaction_date'])
                    df_new = df_new.set_index('transaction_date')
                elif 'filing_date' in df_new.columns:
                    df_new['filing_date'] = pd.to_datetime(
                        df_new['filing_date'], errors='coerce')
                    df_new = df_new.dropna(subset=['filing_date'])
                    df_new = df_new.set_index('filing_date')

                df_new.index = df_new.index.tz_localize(None)
                df_new.index.name = 'date'
            else:
                df_new.index = pd.to_datetime(df_new.index).tz_localize(None)

            if last_obs_ts is not None:
                if source == 'yahoo':
                    # [FIX 2026-07-04] When new sessions exist, keep the overlap rows
                    # (index >= last_obs) as well: the combine step's keep='last' dedup
                    # then REPLACES the last saved bar with the freshly fetched one,
                    # healing partial/corrupted final rows. When nothing new exists
                    # (weekend/holiday), fall through empty — no CSV rewrite churn.
                    strictly_new = df_new.loc[df_new.index > last_obs_ts]

                    # [SUPERSEDED 2026-08-18] The 2026-07-15 fix retried inline, right
                    # here, inside the same worker thread — but the contention this is
                    # meant to escape comes from the OTHER ~31 threads still hammering
                    # yfinance's shared session at that exact moment. An inline retry
                    # never actually leaves the contention window, so it rarely helped
                    # (confirmed 2026-08-18: SPY stayed stuck 3 trading days despite
                    # this condition firing on every run). The real fix now lives in
                    # a0_data_update.py's orchestration: it flags series exactly like
                    # this one (see _is_suspiciously_stale below) and re-runs them in a
                    # low-concurrency pass AFTER the main pool has fully drained, which
                    # actually escapes the contention instead of retrying inside it.

                    if strictly_new.empty:
                        df_new = strictly_new
                    else:
                        df_new = df_new.loc[df_new.index >= last_obs_ts]
                else:
                    df_new = df_new.loc[df_new.index > last_obs_ts]

        if df_new is None or df_new.empty:
            last_pull_rows = 0

            # ── YAHOO: 3-strike delisting detection ──────────────────────────────
            # yfinance returns None (not an exception) for delisted / no-data tickers.
            # We only probe when there is existing data (confirms the ticker was once live).
            # Counter tracks consecutive empty runs across daily jobs; resets to 0 on
            # any successful pull (via update_metadata). The fast_info probe on strike 3
            # distinguishes a genuinely dead ticker from a prolonged no-data period.
            if source == 'yahoo' and df_new is None and df_existing is not None:
                prev_strikes = (meta.get('consecutive_empty_pulls', 0) if meta else 0)
                new_strikes  = prev_strikes + 1

                if new_strikes >= 3:
                    try:
                        fi = yf.Ticker(series_id).fast_info
                        lp = getattr(fi, 'last_price', None)
                        mc = getattr(fi, 'market_cap', None)
                        if lp is None and mc is None:
                            # Confirmed dead — mark delisted permanently
                            _msg = (
                                'delisted: yfinance returned no history and '
                                'fast_info shows no live quote'
                            )
                            if has_metadata and api_write:
                                self.metadata.update_metadata_run_state(
                                    uid=uid,
                                    last_error=_msg,
                                    last_pull_rows=0,
                                    status='delisted',
                                    consecutive_empty_pulls=new_strikes
                                )
                            print(
                                f'DataUpdateManager: {source}_{series_id} '
                                f'- Confirmed delisted ({new_strikes} strikes) — marked delisted'
                            )
                        else:
                            # Ticker still alive — reset counter so fresh 3-strike window begins
                            if has_metadata and api_write:
                                self.metadata.update_metadata_run_state(
                                    uid=uid,
                                    last_error=None,
                                    last_pull_rows=0,
                                    consecutive_empty_pulls=0
                                )
                            print(
                                f'DataUpdateManager: {source}_{series_id} '
                                f'- No new data (confirmed active — counter reset)'
                            )
                    except Exception:
                        # fast_info unavailable — increment counter, don't mark terminal
                        if has_metadata and api_write:
                            self.metadata.update_metadata_run_state(
                                uid=uid,
                                last_error=None,
                                last_pull_rows=0,
                                consecutive_empty_pulls=new_strikes
                            )
                        print(
                            f'DataUpdateManager: {source}_{series_id} '
                            f'- No new data ({new_strikes} strikes, fast_info unavailable)'
                        )
                else:
                    # Under 3 strikes — increment, retry next run
                    if has_metadata and api_write:
                        self.metadata.update_metadata_run_state(
                            uid=uid,
                            last_error=None,
                            last_pull_rows=0,
                            consecutive_empty_pulls=new_strikes
                        )
                    print(
                        f'DataUpdateManager: {source}_{series_id} '
                        f'- No new data ({new_strikes}/3 strikes) '
                        f'- Data Loaded from Existing'
                    )
                # Yahoo empty path always returns here — the general handler below is
                # for non-yahoo sources (or first-time yahoo pulls with no existing data)
                return df_existing if df_existing is not None else None
            # ─────────────────────────────────────────────────────────────────────

            if has_metadata:

                if api_write:
                    self.metadata.update_metadata_run_state(
                        uid=uid,
                        last_error=None,
                        last_pull_rows=last_pull_rows
                    )

            if df_existing is not None and not df_existing.empty:
                df = df_existing
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- No new data '
                    f'- Data Loaded from Existing'
                )

            else:
                df = None
                print(
                    f'DataUpdateManager: {source}_{series_id} '
                    f'- No new data '
                    f'- Data Not Loaded'
                )

            return df
        
        #endregion

        ##########################################################################
        #DATA UPDATE MANAGER - COMBINE EXISTING AND NEW DATA
        ##########################################################################
        #region

        if df_existing is not None:

            combined = pd.concat([df_existing, df_new]).sort_index()
            df = combined.loc[~combined.index.duplicated(keep='last')]

            last_pull_rows = len(df_new)

        else:
            df = df_new
            last_pull_rows = len(df_new)

        #DATA UPDATE MANAGER - PERSIST & UPDATE METADATA
        if api_write:
            self.storage.save_df(
                uid=uid,
                symbol=series_id,
                df=df,
                source=source,
                type=type,
                frequency=frequency,
                last_pull_rows=last_pull_rows,
                last_error=last_error
            )
        
        else:
            self.storage.save_df(
                update_metadata=False,
                symbol=series_id,
                df=df
            )

        print(
            f'DataUpdateManager: {source}_{series_id} '
            f'- Data updated with {last_pull_rows} new rows '
            f'- Data Loaded from Existing'
        )
        
        return df
    
        #endregion
