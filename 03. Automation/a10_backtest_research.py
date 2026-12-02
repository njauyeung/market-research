from _config import *
from a1_backtest_data import *
from a2_backtest_engine import *
from a3_backtest_strategies import *
from a5_backtest_analytics import *
from a6_research_screeners import *
import datetime as dt
import pandas as pd
from pathlib import Path
from threading import Thread, Lock
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import count

#######################################################################################
#MAIN CODE EXECUTION
#######################################################################################

if __name__ == "__main__":

    ##########################################################################
    #UNIT TEST LOGGER
    ##########################################################################

    _log_path = Path(__file__).parent.parent / '02. Outputs' / '00. Logs' / 'unit_test.txt'
    _log_path.parent.mkdir(parents=True, exist_ok=True)
    _log_file = open(_log_path, 'w', buffering=1)
    _log_lock = Lock()

    def log(msg: str):
        ts = dt.datetime.now().strftime('%H:%M:%S')
        line = f'[{ts}] {msg}'
        with _log_lock:
            print(line)
            _log_file.write(line + '\n')
            _log_file.flush()

    def _run_threaded(items, worker, max_workers, label):
        '''Run worker(item) over items with a thread pool. Returns dict of results.'''
        results = {}
        total = len(items)
        counter = count(1)
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(worker, item): item for item in items}
            for future in as_completed(futures):
                item = futures[future]
                done = next(counter)
                try:
                    key, value = future.result()
                    if key is not None:
                        results[key] = value
                    log(f'{label} ({done}/{total}) done')
                except Exception as e:
                    log(f'{label} ({done}/{total}) ERROR on {item}: {e}')
        return results

    log('START — a10_backtest_research.py')

    ###################################h#######################################
    #BACKTEST - CONFIGURATION
    ##########################################################################
    #region

    log('STEP 1 — Loading configuration')

    #CONFIGURATION
    backtest_config = get_backtest_config()
    log('STEP 1 — Configuration loaded')

    #BACKTEST - INITIALIZE APP AND DATA FUNCTIONS (IBKR — optional, connect only when needed)
    #  Controlled via inputs.xlsx 'pull_symbol_data' == 'IBKR' or set ibkr_run = True below
    ibkr_run = False   # Override to True if a live IBKR feed is required for this run
    trade_app = None
    if ibkr_run:
        try:
            trade_app = TradeApp()
            trade_app.connect(host, port, client_id)
            app_thread = Thread(target=trade_app.run, daemon=True).start()
            sleep(2)
        except Exception as e:
            print(f'[WARN] IBKR connection failed (continuing without live feed): {e}')
            trade_app = None

    #INITIALIZE LOAD & METADATA CLASSES
    json_io_manager = JSONIOManager()
    metadata = MetadataStorage(
        json_io_manager=json_io_manager,
        path=backtest_config['metadata_file_path']
    )
    yahoo_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='yahoo',
        key_ids=yfinance_api_keys,
        daily_limit=100000,
        minute_limit=50
    )
    fred_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='fred',
        key_ids=fred_api_keys,
        daily_limit=1000,
        minute_limit=100
    )
    bls_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='bls',
        key_ids=bls_api_keys,
        daily_limit=500,
        minute_limit=50
    )
    boc_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='boc',
        key_ids=boc_api_keys,
        daily_limit=500,
        minute_limit=50
    )
    sec_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='sec',
        key_ids=sec_api_keys,
        daily_limit=1000000,
        minute_limit=150
    )
    cnbc_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='cnbc',
        key_ids=cnbc_api_keys,
        daily_limit=500,
        minute_limit=50
    )
    gemini_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='google_gemini',
        key_ids=gemini_api_keys,
        daily_limit=10,
        minute_limit=10
    )
    # [POLYMARKET] No auth required for Polymarket read endpoints.
    # key_ids=['public'] is a dummy placeholder so APIKeyManager initialises
    # its rate-limit slots; no actual API key is sent in any request.
    # Add polymarket_api_keys = ['public'] to _config.py if you want to
    # reference it from config; hardcoded here for now to avoid modifying
    # the protected _config.py file.
    polymarket_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='polymarket',
        key_ids=['public'],
        daily_limit=10000,
        minute_limit=100
    )

    #API CLIENTS
    yahoo_api = YahooFinanceTickers(
        api_key_manager=yahoo_api_key_manager
    )
    fred_economic_data = FREDEconomicData(
        api_key_manager=fred_api_key_manager
    )
    boc_economic_data = BOCEconomicData(
        api_key_manager=boc_api_key_manager
    )
    bls_economic_data = BLSEconomicData(
        api_key_manager=bls_api_key_manager
    )
    financial_data = SECEdgar(
        sec_headers=sec_headers,
        api_key_manager=sec_api_key_manager
    )
    alternative_data = AlternativeData(
        api_key_manager=cnbc_api_key_manager
    )
    gemini_client = GeminiAI(
        api_key_manager=gemini_api_key_manager
    )
    # [POLYMARKET] Prediction market client — wraps Gamma + CLOB APIs
    polymarket_client = Polymarket(
        api_key_manager=polymarket_api_key_manager
    )

    # [USDA] NASS QuickStats API key manager.
    # Requires usda_api_keys list in _config.py — register at:
    # https://quickstats.nass.usda.gov/api/register/
    # Falls back gracefully with an empty key list when not yet configured.
    usda_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='usda',
        # [USDA] globals().get() safely reads usda_api_keys from the top-level
        # "from _config import *" without a secondary import. Falls back to a
        # placeholder key until usda_api_keys is added to _config.py.
        key_ids=globals().get('usda_api_keys', ['placeholder']),
        daily_limit=5000,
        minute_limit=50
    )
    # [USDA] NASS API client
    usda_data_client = USDAData(
        api_key_manager=usda_api_key_manager
    )

    # [USA SPENDING] No auth required for USASpending.gov endpoints.
    # key_ids=['public'] is a dummy placeholder so APIKeyManager initialises
    # its rate-limit slots; no actual API key is sent in any request.
    # Rate limit: 1 000 requests/hour.
    usa_spending_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='usa_spending',
        key_ids=['public'],
        daily_limit=1000,
        minute_limit=20
    )
    # [USA SPENDING] Federal spending API client
    usa_spending_client = USASpendingData(
        api_key_manager=usa_spending_api_key_manager
    )

    #SYMBOLS - STORAGE & LOADER
    symbol_storage = DataStorage(
        base_path=backtest_config['symbol_save_file_path'],
        metadata_storage=metadata
    )
    symbol_loader = DataLoader(
        yahoo_api=yahoo_api, 
        storage=symbol_storage, 
        pause_seconds=2
    )
    symbol_update_manager = DataUpdateManager(
        loader=symbol_loader,
        storage=symbol_storage,
        metadata=metadata
    )

    #ECONOMIC DATA - STORAGE & LOADER
    economic_data_storage = DataStorage(
        base_path=backtest_config['economic_save_file_path'],
        metadata_storage=metadata
    )
    fred_economic_data_loader = DataLoader(
        fred_economic_data=fred_economic_data,
        storage=economic_data_storage, 
        pause_seconds=5
    )
    fred_economic_update_manager = DataUpdateManager(
        loader=fred_economic_data_loader,
        storage=economic_data_storage,
        metadata=metadata
    )
    bls_economic_data_loader = DataLoader(
        bls_economic_data=bls_economic_data,
        storage=economic_data_storage, 
        pause_seconds=5
    )
    bls_economic_update_manager = DataUpdateManager(
        loader=bls_economic_data_loader,
        storage=economic_data_storage,
        metadata=metadata
    )
    boc_economic_data_loader = DataLoader(
        boc_economic_data=boc_economic_data,
        storage=economic_data_storage, 
        pause_seconds=5
    )
    boc_economic_update_manager = DataUpdateManager(
        loader=boc_economic_data_loader,
        storage=economic_data_storage,
        metadata=metadata
    )

    #AI API - STORAGE
    ai_api_storage = DataStorage(
        base_path=backtest_config['ai_api_output_path'],
    )

    #FINANCIAL DATA - STORAGE & LOADER
    financial_data_storage = DataStorage(
        base_path=backtest_config['financial_save_file_path'],
        metadata_storage=metadata
    )
    financial_data_loader = DataLoader(
        yahoo_api=yahoo_api, 
        financial_data=financial_data,
        storage=financial_data_storage, 
        pause_seconds=1
    )
    financial_update_manager = DataUpdateManager(
        loader=financial_data_loader,
        storage=financial_data_storage,
        metadata=metadata
    )

    #INSIDER DATA - STORAGE & LOADER
    insider_data_storage = DataStorage(
        base_path=backtest_config['insider_save_file_path'],
        metadata_storage=metadata
    )
    insider_data_loader = DataLoader(
        yahoo_api=yahoo_api, 
        financial_data=financial_data,
        storage=insider_data_storage, 
        pause_seconds=1
    )
    insider_update_manager = DataUpdateManager(
        loader=insider_data_loader,
        storage=insider_data_storage,
        metadata=metadata
    )

    #ALTERNATIVE DATA - STORAGE & LOADER
    alternative_data_storage = DataStorage(
        base_path=backtest_config['alternative_save_file_path'],
        metadata_storage=metadata
    )
    alternative_data_loader = DataLoader(
        yahoo_api=yahoo_api,
        alternative_data=alternative_data,
        storage=alternative_data_storage,
        pause_seconds=5
    )
    alternative_update_manager = DataUpdateManager(
        loader=alternative_data_loader,
        storage=alternative_data_storage,
        metadata=metadata
    )

    # [USA SPENDING] STORAGE & LOADER — annual fiscal-year time-series
    # usa_spending_save_file_path = 02. Inputs/D. Alternative Data/00. USA Spending/
    usa_spending_storage = DataStorage(
        base_path=backtest_config['usa_spending_save_file_path'],
        metadata_storage=metadata
    )
    usa_spending_loader = DataLoader(
        usa_spending_data=usa_spending_client,
        storage=usa_spending_storage,
        pause_seconds=3
    )
    usa_spending_update_manager = DataUpdateManager(
        loader=usa_spending_loader,
        storage=usa_spending_storage,
        metadata=metadata
    )

    # [POLYMARKET] STORAGE & LOADER — snapshot (one CSV per keyword)
    # polymarket_save_file_path = 02. Inputs/E. Polymarket/
    polymarket_data_storage = DataStorage(
        base_path=backtest_config['polymarket_save_file_path'],
        metadata_storage=metadata
    )
    polymarket_data_loader = DataLoader(
        polymarket_data=polymarket_client,
        storage=polymarket_data_storage,
        pause_seconds=2
    )
    polymarket_update_manager = DataUpdateManager(
        loader=polymarket_data_loader,
        storage=polymarket_data_storage,
        metadata=metadata
    )

    # [POLYMARKET HISTORY] STORAGE & LOADER — daily time-series (one CSV per condition_id)
    # polymarket_history_save_file_path = 02. Inputs/E. Polymarket/history/
    polymarket_history_storage = DataStorage(
        base_path=backtest_config['polymarket_history_save_file_path'],
        metadata_storage=metadata
    )
    polymarket_history_loader = DataLoader(
        polymarket_data=polymarket_client,
        storage=polymarket_history_storage,
        pause_seconds=2
    )
    polymarket_history_update_manager = DataUpdateManager(
        loader=polymarket_history_loader,
        storage=polymarket_history_storage,
        metadata=metadata
    )

    # [OPTIONS CHAIN] STORAGE & LOADER — daily snapshot archive (one CSV per ticker)
    # options_chain_save_file_path = 02. Inputs/A.1. Options/18. 1-Day Bars/
    options_chain_storage = DataStorage(
        base_path=backtest_config['options_chain_save_file_path'],
        metadata_storage=metadata
    )
    options_chain_loader = DataLoader(
        yahoo_api=yahoo_api,
        storage=options_chain_storage,
        pause_seconds=3
    )
    options_chain_update_manager = DataUpdateManager(
        loader=options_chain_loader,
        storage=options_chain_storage,
        metadata=metadata
    )

    # [IMPLIED VOLATILITY] STORAGE & LOADER — daily IV time-series (one CSV per ticker)
    # implied_volatility_save_file_path = 02. Inputs/A.2. Volatility/18. 1-Day Bars/
    implied_volatility_storage = DataStorage(
        base_path=backtest_config['implied_volatility_save_file_path'],
        metadata_storage=metadata
    )
    implied_volatility_loader = DataLoader(
        yahoo_api=yahoo_api,
        storage=implied_volatility_storage,
        pause_seconds=2
    )
    implied_volatility_update_manager = DataUpdateManager(
        loader=implied_volatility_loader,
        storage=implied_volatility_storage,
        metadata=metadata
    )

    # [USDA] STORAGE & LOADER — NASS QuickStats time-series (one CSV per series_id)
    # usda_save_file_path = 02. Inputs/B. Economic Data/00. USDA/
    usda_data_storage = DataStorage(
        base_path=backtest_config['usda_save_file_path'],
        metadata_storage=metadata
    )
    usda_data_loader = DataLoader(
        usda_data=usda_data_client,
        storage=usda_data_storage,
        pause_seconds=3
    )
    usda_update_manager = DataUpdateManager(
        loader=usda_data_loader,
        storage=usda_data_storage,
        metadata=metadata
    )

    log('STEP 1 — API clients and storage managers initialized')

    #BACKTEST - PORTFOLIO
    portfolio = Portfolio(initial_capital=backtest_config['initial_capital'])

    #RESEARCH - SCREENERS   
    momentum_data_storage = DataStorage(
        base_path=backtest_config['momentum_screeners_output_file_path'],
        metadata_storage=metadata
    )
    momentum_screener = Screeners(
        data_loader = symbol_loader,
        input_data_storage = symbol_storage,
        output_data_storage = momentum_data_storage,
        metadata = metadata
    )

    gainers_losers_data_storage = DataStorage(
        base_path=backtest_config['gainers_losers_screeners_output_file_path'],
        metadata_storage=metadata
    )
    gainers_losers_screener = Screeners(
        data_loader = symbol_loader,
        input_data_storage = symbol_storage,
        output_data_storage = gainers_losers_data_storage,
        metadata = metadata
    )

    #endregion

    ##########################################################################
    #BACKTEST - GET DATA
    ##########################################################################
    #region

    price_data = {}
    series_data = {}
    financial_data = {}
    insider_data = {}
    alternative_data = {}
    usda_data = {}

    if backtest_config['pull_symbol_data'] == 'Yes':

        _sym_items = list(backtest_config['requested_symbols'].items())
        log(f'STEP 2 — Symbol data: pulling {len(_sym_items)} tickers (max_workers=6)')

        def _symbol_worker(item):
            symbol, frequency = item
            df = symbol_update_manager.update_series(
                series_id=symbol,
                start_date=backtest_config['period_start_date'],
                source='yahoo',
                frequency=frequency
            )
            return symbol, df

        price_data = _run_threaded(_sym_items, _symbol_worker, max_workers=6, label='STEP 2 — Symbol')

    if backtest_config['pull_economic_data'] == 'Yes':

        #BACKTEST - HISTORICAL DATA - FRED
        _fred_items = list(backtest_config['requested_fred_series'].items())
        log(f'STEP 3 — FRED: pulling {len(_fred_items)} series (max_workers=8)')

        def _fred_worker(item):
            series_id, meta = item
            df = fred_economic_update_manager.update_series(
                series_id=series_id,
                start_date=backtest_config['period_start_date'],
                source='fred',
                frequency=meta['frequency']
            )
            return series_id, df

        series_data.update(_run_threaded(_fred_items, _fred_worker, max_workers=8, label='STEP 3 — FRED'))

        #BACKTEST - HISTORICAL DATA - BLS
        _bls_items = list(backtest_config['requested_bls_series'].items())
        log(f'STEP 3 — BLS: pulling {len(_bls_items)} series (max_workers=4)')

        def _bls_worker(item):
            series_id, meta = item
            df = bls_economic_update_manager.update_series(
                series_id=series_id,
                start_date=backtest_config['period_start_date'],
                source='bls',
                frequency=meta['frequency']
            )
            return series_id, df

        series_data.update(_run_threaded(_bls_items, _bls_worker, max_workers=4, label='STEP 3 — BLS'))

        #BACKTEST - HISTORICAL DATA - BOC
        _boc_items = list(backtest_config['requested_boc_series'].items())
        log(f'STEP 3 — BOC: pulling {len(_boc_items)} series (max_workers=8)')

        def _boc_worker(item):
            series_id, meta = item
            df = boc_economic_update_manager.update_series(
                series_id=series_id,
                start_date=backtest_config['period_start_date'],
                source='boc',
                frequency=meta['frequency']
            )
            return series_id, df

        series_data.update(_run_threaded(_boc_items, _boc_worker, max_workers=8, label='STEP 3 — BOC'))

        #BACKTEST - HISTORICAL DATA - USDA NASS QUICKSTATS
        # NOTE: USDA NASS is intentionally kept SEQUENTIAL — concurrent requests trigger
        # the API's aggressive rate-limiting (returns 401 then drops connections).
        _usda_total = len(backtest_config.get('requested_usda_series', {}))
        log(f'STEP 3 — USDA: pulling {_usda_total} series (sequential — NASS rate limits)')

        for _i, (series_id, meta) in enumerate(backtest_config.get('requested_usda_series', {}).items(), 1):

            log(f'STEP 3 — USDA ({_i}/{_usda_total}): {series_id}')

            df = usda_update_manager.update_series(
                series_id=series_id,
                start_date=backtest_config['period_start_date'],
                source='usda',
                frequency=meta['frequency'],
                usda_params={
                    'commodity_desc':    meta['commodity_desc'],
                    'statisticcat_desc': meta['statisticcat_desc'],
                    'unit_desc':         meta['unit_desc'],
                    'agg_level_desc':    meta.get('agg_level_desc', 'NATIONAL'),
                    'freq_desc':         meta.get('freq_desc', 'ANNUAL'),
                }
            )

            usda_data[series_id] = df

    if backtest_config['pull_financial_data'] == 'Yes':

        _fin_items = [s for s, _ in backtest_config['requested_symbols'].items()]
        log(f'STEP 4 — Financials: pulling SEC statements for {len(_fin_items)} tickers (max_workers=5)')

        def _fin_worker(symbol):
            df = financial_update_manager.update_series(
                series_id=symbol,
                start_date=backtest_config['period_start_date'],
                source='sec',
                frequency='quarterly'
            )
            return symbol, df

        financial_data = _run_threaded(_fin_items, _fin_worker, max_workers=5, label='STEP 4 — Financials')

    if backtest_config['pull_insider_data'] == 'Yes':

        _ins_items = [s for s, _ in backtest_config['requested_symbols'].items()]
        log(f'STEP 5 — Insider: pulling SEC Form 4 for {len(_ins_items)} tickers (max_workers=5)')

        def _ins_worker(symbol):
            # [FIX 2026-08-18] Was requesting form_types=SC 13D/13G (beneficial
            # ownership filings) despite this step's own log line above claiming
            # "pulling SEC Form 4" — every insider CSV ever bootstrapped by this
            # step was the wrong filing type. Omit form_types so it falls through
            # to load_insider_data()'s own default (['3','4','5'] = actual
            # insider trades).
            df = insider_update_manager.update_series(
                series_id=symbol,
                start_date=backtest_config['period_start_date'],
                source='sec_insider',
                frequency='daily',
            )
            return symbol, df

        _run_threaded(_ins_items, _ins_worker, max_workers=5, label='STEP 5 — Insider')

    if backtest_config['pull_alternative_data'] == 'Yes':

        # [STEP 6] Route non-usas and non-usas_awards series through the standard alternative manager
        _alt_items = [
            (sid, meta)
            for sid, meta in backtest_config['requested_alternative_data'].items()
            if meta.get('source') not in ('usas', 'usas_awards')
        ]
        log(f'STEP 6 — Alternative data: pulling {len(_alt_items)} series (max_workers=4)')

        def _alt_worker(item):
            series_id, meta = item
            df = alternative_update_manager.update_series(
                series_id=series_id,
                start_date=backtest_config['period_start_date'],
                source=meta['source'],
                frequency=meta['frequency']
            )
            return series_id, df

        alternative_data = _run_threaded(_alt_items, _alt_worker, max_workers=4, label='STEP 6 — Alt data')

    ##########################################################################
    # [USA SPENDING] STEP 6B — FEDERAL SPENDING ANNUAL TIME-SERIES
    #
    # HOW THIS WORKS
    # ---------------
    # Series are defined in the alternative_series sheet with source == 'usas'.
    # Each series maps to one POST /api/v2/search/spending_over_time/ call with
    # award_type_codes and/or agency_name filters read from the sheet columns.
    # Results are annual (fiscal year end = Sep 30); incremental updates append
    # only years newer than the last observation stored in metadata.
    #
    # ACTIVATION
    # -----------
    # Set pull_usa_spending_data = Yes in inputs.xlsx inputs sheet.
    # The pull_alternative_data flag is NOT required — this step runs independently.
    ##########################################################################

    if backtest_config.get('pull_usa_spending_data', 'No') == 'Yes':

        _usas_items = [
            (sid, meta)
            for sid, meta in backtest_config['requested_alternative_data'].items()
            if meta.get('source') == 'usas'
        ]
        log(f'STEP 6B — USA Spending: pulling {len(_usas_items)} series (sequential)')

        for series_id, meta in _usas_items:
            usa_spending_params = {
                'spending_group':   meta.get('spending_group', 'fiscal_year'),
                'award_type_codes': meta.get('award_type_codes', ''),
                'agency_name':      meta.get('agency_name', ''),
                'value_field':      meta.get('value_field', 'aggregated_amount'),
            }
            usa_spending_update_manager.update_series(
                series_id=series_id,
                start_date=backtest_config['period_start_date'],
                source='usas',
                frequency=meta['frequency'],
                usa_spending_params=usa_spending_params,
            )
            log(f'STEP 6B — {series_id}: done')

    ##########################################################################
    # [USA SPENDING AWARDS] STEP 6C — AWARD-LEVEL CONTRACT/GRANT SCREENER
    #
    # HOW THIS WORKS
    # ---------------
    # Calls POST /api/v2/search/spending_by_award/ for each usas_awards series
    # defined in the alternative_series sheet (source == 'usas_awards').
    # Each series maps to one agency + award_type_codes combination.
    # Results are flat transactional CSVs — one row per award.
    #
    # INCREMENTAL UPDATES
    # --------------------
    # On first run: bootstraps from _AWARDS_BOOTSTRAP_START (default 2025-01-01).
    # On subsequent runs: reads the latest Last Modified Date in the existing CSV
    # and pulls only records modified since (date - 1 day overlap).
    # Deduplication is by Award ID (keep last = most recent modification).
    #
    # DATE RANGE
    # ----------
    # API earliest date: 2007-10-01. Adjust _AWARDS_BOOTSTRAP_START to control
    # how far back the first run pulls.
    #
    # ACTIVATION
    # -----------
    # Set pull_usa_spending_awards = Yes in inputs.xlsx inputs sheet.
    ##########################################################################

    _AWARDS_BOOTSTRAP_START = '2025-01-01'

    if backtest_config.get('pull_usa_spending_awards', 'No') == 'Yes':

        _awards_items = [
            (sid, meta)
            for sid, meta in backtest_config['requested_alternative_data'].items()
            if meta.get('source') == 'usas_awards'
        ]
        log(f'STEP 6C — USA Spending Awards: pulling {len(_awards_items)} series')

        for series_id, meta in _awards_items:

            usa_spending_params = {
                'award_type_codes': meta.get('award_type_codes', 'A,B,C,D'),
                'agency_name':      meta.get('agency_name', ''),
            }
            usa_spending_update_manager.update_series(
                series_id=series_id,
                start_date=_AWARDS_BOOTSTRAP_START,
                source='usas_awards',
                frequency='realtime',
                usa_spending_params=usa_spending_params,
            )
            log(f'STEP 6C — {series_id}: done')

    ##########################################################################
    # [OPTIONS CHAIN] DAILY SNAPSHOT ARCHIVE
    #
    # HOW THIS WORKS
    # ---------------
    # Tickers are defined in the options_series sheet of inputs.xlsx.
    # Each run stamps today's full chain (all expirations × all strikes) with
    # today's date and appends it to the ticker's CSV.
    # De-duplication is on (date, expiration, option_type, strike) so the same
    # contract pulled twice on the same day is not double-counted.
    #
    # RATE NOTES
    # -----------
    # yfinance options calls are unauthenticated — each expiry is a separate
    # HTTP request. pause_seconds=3 is set in options_chain_loader to avoid
    # hammering Yahoo's endpoints. A ticker with 20 expirations takes ~60s.
    ##########################################################################

    options_chain_data = {}

    if backtest_config.get('pull_options_data', 'No') == 'Yes':

        # Skip-if-current is already enforced by check_update_due() in update_series:
        # a daily-frequency series pulled today returns from existing CSV without an
        # API call. The 'Update not due - Data Loaded from Existing' line in stdout
        # confirms each cache hit. yfinance is rate-limited unofficially at ~60 req/min
        # and each ticker's load_options_chain has its own sleep(0.3) per expiration,
        # so max_workers=6 is safe.
        _opt_items = list(backtest_config.get('requested_options_tickers', []))
        log(f'STEP 7 — Options chain: pulling {len(_opt_items)} tickers (max_workers=6)')

        def _opt_worker(symbol):
            df = options_chain_update_manager.update_series(
                series_id=symbol,
                source='options_chain',
                frequency='daily'
            )
            if df is not None and not df.empty:
                n_exps = df['expiration'].nunique() if 'expiration' in df.columns else 0
                n_rows = len(df)
                latest_date = df.index.max().strftime('%Y-%m-%d')
                log(
                    f'STEP 7 — Options {symbol}: {n_rows:,} rows | '
                    f'{n_exps} expirations | latest={latest_date}'
                )
            return symbol, df

        options_chain_data = _run_threaded(_opt_items, _opt_worker, max_workers=6, label='STEP 7 — Options')

    ##########################################################################
    # [IMPLIED VOLATILITY] DAILY IV ARCHIVE
    #
    # HOW THIS WORKS
    # ---------------
    # Same ticker list as the options chain (options_series sheet).
    # Each run appends one row (today's IV scalar) to the ticker's CSV,
    # building a clean daily IV time-series.
    # Source field records whether the IV came from ticker.info or the
    # ATM chain fallback, so you can audit the provenance of each reading.
    ##########################################################################

    implied_volatility_data = {}

    if backtest_config.get('pull_volatility_data', 'No') == 'Yes':

        _iv_items = list(backtest_config.get('requested_options_tickers', []))
        log(f'STEP 8 — Implied volatility: pulling {len(_iv_items)} tickers (max_workers=6)')

        def _iv_worker(symbol):
            df = implied_volatility_update_manager.update_series(
                series_id=symbol,
                source='implied_volatility',
                frequency='daily'
            )
            if df is not None and not df.empty:
                latest_iv = df['implied_volatility'].iloc[-1]
                iv_source = df['source'].iloc[-1] if 'source' in df.columns else 'N/A'
                log(f'STEP 8 — IV {symbol}: IV={latest_iv:.2%} | source={iv_source} | rows={len(df)}')
            return symbol, df

        implied_volatility_data = _run_threaded(_iv_items, _iv_worker, max_workers=6, label='STEP 8 — IV')

    ##########################################################################
    # [POLYMARKET] SNAPSHOT + HISTORY
    #
    # HOW THIS WORKS
    # --------------
    # condition_id is Polymarket's permanent unique key for every contract.
    # It never changes once a market is created, so it is safe to use as a
    # CSV filename.  Running the pipeline daily builds up a complete archive:
    #
    #   First run  → fetches all history since market creation
    #   Each run   → fetches only the delta since last observation (metadata-
    #                tracked by DataUpdateManager)  — fast, low API usage
    #
    # SNAPSHOT SECTION  (source='polymarket')
    # ----------------------------------------
    # Saves one CSV per keyword in 02. Inputs/E. Polymarket/
    # Each CSV is a liquidity-sorted snapshot of all matching active markets.
    # Updated at most once per day (daily frequency gate in DataUpdateManager).
    #
    # HISTORY SECTION  (source='polymarket_history')
    # ------------------------------------------------
    # Saves one CSV per condition_id in 02. Inputs/E. Polymarket/history/
    # Each CSV is a daily YES-side probability time-series since market open.
    # On every run:
    #   1. Fresh keyword searches supply new condition_ids to track
    #   2. Existing history files are also updated — markets don't fall off
    #      the list just because their liquidity rank changed
    #
    # KEYWORDS
    # ---------
    # Keywords are case-insensitive substring matches against question text,
    # applied AFTER fetching top-500 markets sorted by liquidity descending.
    # Zero matches → term is absent from top-500; revisit when liquidity grows.
    #
    # Verified matches in top-500 (2026-04-17):
    #   Keyword         Matches  Top liquidity  Sample
    #   'all'           100      $15.7M         full liquidity feed
    #   'Fed'             4      $10.4M         FOMC cut/hold/hike decisions
    #   'ceasefire'       2      $11.4M         Israel + Russia-Ukraine
    #   'Iran'            5      $ 7.3M         Iran geopolitical / US-Iran
    #   'Trump'          11      $ 7.3M         Trump policy/action markets
    #   'China'           1      $ 0.8M         China/Taiwan invasion risk
    #   'Ukraine'         1      $ 0.5M         Russia-Ukraine ceasefire
    #   'Bitcoin'         3      $ 1.5M         BTC price level contracts
    #   'election'       31      $ 1.8M         2028 US presidential election
    #   'oil'             1      $ 0.6M         WTI crude price targets
    #   Absent: recession, tariff, inflation, CPI, GDP, yield (< top-500)
    ##########################################################################

    polymarket_data    = {}
    polymarket_history_data = {}

    if backtest_config['pull_polymarket_data'] == 'Yes':

        log('STEP 9 — Polymarket: starting snapshot + history pull')

        ######################################################################
        # SNAPSHOT PULL
        # One CSV per keyword.  Refreshed at most once per day.
        ######################################################################

        # POLYMARKET - KEYWORD → (max_snapshot_markets, max_history_markets)
        # max_snapshot_markets : rows saved in the keyword snapshot CSV
        # max_history_markets  : top-N by liquidity tracked historically
        #   Set max_history_markets = 0 to snapshot-only (no history pull)
        polymarket_keyword_config = {
            'all':       (100, 10),  # full feed overview; track top-10 historically
            'Fed':       (  4,  4),  # all 4 FOMC contracts
            'ceasefire': (  2,  2),  # Israel + Russia-Ukraine ceasefire
            'Iran':      (  5,  5),  # Iran geopolitical contracts
            'Trump':     ( 10,  8),  # Trump policy / executive action markets
            'China':     (  2,  2),  # China / Taiwan geopolitical
            'Ukraine':   (  2,  2),  # Russia-Ukraine war/ceasefire
            'Bitcoin':   (  3,  3),  # Bitcoin price level targets
            'election':  ( 15, 10),  # 2028 US presidential candidates
            'oil':       (  2,  2),  # WTI crude oil price contracts
        }

        _pm_items = list(polymarket_keyword_config.items())
        log(f'STEP 9 — Polymarket snapshot: {len(_pm_items)} keywords (max_workers=4)')

        def _pm_snap_worker(item):
            keyword, _spec = item
            df = polymarket_update_manager.update_series(
                series_id=keyword,
                source='polymarket',
                frequency='daily'
            )
            if df is not None and not df.empty:
                top_row = df.sort_values('liquidity', ascending=False).iloc[0]
                avg_yes  = df['yes_price'].mean()
                avg_sprd = df['spread'].mean() if 'spread' in df.columns else float('nan')
                vol_24h  = df['volume_24hr'].sum() if 'volume_24hr' in df.columns else float('nan')
                log(
                    f'STEP 9 — PM snap {keyword}: {len(df)} markets | '
                    f'top_liq=${top_row["liquidity"]:,.0f} | avg_YES={avg_yes:.1%} | '
                    f'avg_spread={avg_sprd:+.3f} | 24h_vol=${vol_24h:,.0f}'
                )
            return keyword, df

        polymarket_data = _run_threaded(_pm_items, _pm_snap_worker, max_workers=4, label='STEP 9 — PM snap')

        ######################################################################
        # HISTORY PULL
        # Strategy:
        #   Step 1 — collect condition_ids from all fresh keyword snapshots
        #            (top-N per keyword, by liquidity)
        #   Step 2 — collect condition_ids already in history/ folder so that
        #            previously-tracked markets keep updating even if their
        #            liquidity rank falls out of the current keyword results
        #   Step 3 — update history for every condition_id in the union
        ######################################################################

        # STEP 1 — CONDITION_IDS FROM KEYWORD SNAPSHOTS
        # Use fresh API calls (not snapshot cache) so condition_ids are always
        # current on first run or after a cache reset.
        candidate_markets = {}   # {condition_id: question}

        for keyword, (_, max_hist) in polymarket_keyword_config.items():
            if max_hist == 0:
                continue

            df_fresh = polymarket_data_loader.load_polymarket_data(
                series_id=keyword,
                limit=100,
                api_load=True
            )

            if df_fresh is None or df_fresh.empty:
                continue

            top = df_fresh.sort_values('liquidity', ascending=False).head(max_hist)
            for _, row in top.iterrows():
                candidate_markets[row['condition_id']] = row['question']

        # STEP 2 — CONDITION_IDS FROM EXISTING HISTORY FILES
        # Any market that was tracked in a previous run gets updated, even if
        # it is no longer in the top-N for its keyword (resolved markets,
        # illiquid markets, or manually added markets all stay tracked).
        hist_path = backtest_config['polymarket_history_save_file_path']
        for csv_file in Path(hist_path).glob('*.csv'):
            cid = csv_file.stem   # filename = condition_id (no extension)
            if cid not in candidate_markets:
                try:
                    df_ex = pd.read_csv(csv_file, index_col=0, nrows=1)
                    question = df_ex['question'].iloc[0] if 'question' in df_ex.columns else ''
                except Exception:
                    question = ''
                candidate_markets[cid] = question

        print(
            f'\n[POLYMARKET HISTORY] Updating {len(candidate_markets)} markets '
            f'({sum(1 for f in hist_path.glob("*.csv"))} existing + '
            f'{len(candidate_markets) - sum(1 for f in hist_path.glob("*.csv"))} new)'
        )

        # STEP 3 — UPDATE ALL HISTORY FILES INCREMENTALLY
        _hist_items = list(candidate_markets.items())
        log(f'STEP 9 — Polymarket history: updating {len(_hist_items)} markets (max_workers=5)')

        def _pm_hist_worker(item):
            condition_id, question = item
            df_hist = polymarket_history_update_manager.update_series(
                series_id=condition_id,
                source='polymarket_history',
                frequency='daily',
                start_date='2020-01-01'   # Polymarket launched ~2020
            )
            if df_hist is not None and not df_hist.empty:
                latest_yes  = df_hist['yes_price'].iloc[-1]
                latest_no   = df_hist['no_price'].iloc[-1]   if 'no_price'        in df_hist.columns else float('nan')
                latest_sprd = df_hist['spread'].iloc[-1]     if 'spread'          in df_hist.columns else float('nan')
                dte         = df_hist['days_to_expiry'].iloc[-1] if 'days_to_expiry' in df_hist.columns else float('nan')
                n_days      = len(df_hist)
                chg_30d = (
                    df_hist['yes_price'].iloc[-1] - df_hist['yes_price'].iloc[-min(30, n_days)]
                ) if n_days >= 2 else float('nan')
                q_display = (question or df_hist['question'].iloc[0])[:50]
                log(
                    f'STEP 9 — PM hist {q_display}: {n_days}d | '
                    f'YES={latest_yes:.0%} NO={latest_no:.0%} sprd={latest_sprd:+.3f} | '
                    f'30d_chg={chg_30d:+.0%} | DTE={dte:.0f}d'
                )
            return condition_id, df_hist

        polymarket_history_data = _run_threaded(_hist_items, _pm_hist_worker, max_workers=5, label='STEP 9 — PM hist')

    #endregion

    ##########################################################################
    #BACKTEST - STRATEGY
    ##########################################################################
    #region

    if backtest_config['strategy_selected'] == 'basic':
        
        strategy = BasicStrategy()

    elif backtest_config['strategy_selected'] == 'bollinger':

        strategy = BollingerStrategy(
            window=14,
            band_multiplier=1.5
        )

    elif backtest_config['strategy_selected'] == 'momentum':
        
        strategy = MomentumStrategy()

    #endregion

    ##########################################################################
    #BACKTEST - ENGINE
    ##########################################################################
    #region

    if backtest_config['backtest_run'] == 'Yes':

        log(f'STEP 10 — Backtest: running strategy {backtest_config["strategy_selected"]}')

        bt = Backtest(
            portfolio=portfolio,
            strategy=strategy,
            price_data=price_data,
            ext_data=series_data
        )

        bt.run()

        #BACKTEST - PORTFOLIO LEDGER
        run_id = dt.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')

        portfolio_ledger = portfolio.trade_ledger_df()

        backtest_output = Path(backtest_config['backtest_output_file_path'])
        backtest_output.mkdir(parents=True, exist_ok=True)

        portfolio_ledger_file_path = (
            f"{backtest_output}/"
            f"{run_id}_{backtest_config['strategy_selected']}_"
            "strategy_trade_ledger.csv"
        )


        portfolio_ledger.to_csv(
            portfolio_ledger_file_path,
            index=False
        )

    #endregion

    ##########################################################################
    #RESEARCH - SCREENERS
    ##########################################################################  
    #region

    if backtest_config['momentum_screener_run'] == 'Yes':

        metadata_data = metadata.json_io_manager.get_all(path=metadata.path)
        series_ids = [
            meta['series_id'] for _, meta in metadata_data.items()
            if meta['source'] == 'yahoo' and meta['type'] == 'price'
        ]

        log(f'STEP 11 — Momentum screener: {len(series_ids)} series')

        momentum_screeners = momentum_screener.momentum_screener(
            series_ids=series_ids
        )

    if backtest_config['gainers_losers_screener_run'] == 'Yes':

        metadata_data = metadata.json_io_manager.get_all(path=metadata.path)
        series_ids = [
            meta['series_id'] for _, meta in metadata_data.items()
            if meta['source'] == 'yahoo' and meta['type'] == 'price'
        ]

        log(f'STEP 11 — Gainers/losers screener: {len(series_ids)} series')

        gainers_losers_screeners = gainers_losers_screener.gainers_losers_screener(
            series_ids=series_ids
        )

    #endregion

    ##########################################################################
    #RESEARCH - AI API PROMPT & RESPONSE
    ##########################################################################
    #region

    if backtest_config['gemini_prompt_run'] == 'Yes':

        log('STEP 12 — Gemini AI prompt: starting')

        #RESEARCH - AI - PROMPT & CONTEXT WINDOW
        prompt_mapping = backtest_config['prompt_mapping']
        context_mapping = backtest_config['context_mapping']
        model = backtest_config['model_selected']
        today = dt.datetime.now().strftime('%Y-%m-%d')
        company_ticker = 'DHI'
        prompt_name = f'{today}_{company_ticker}_analysis'

        temperature = backtest_config['model_temperature']
        
        system_instruction = (
            context_mapping.loc[
                context_mapping['input_options'] == 'financial_context',
                'context'
            ].iloc[0]
        )

        prompt = (
            prompt_mapping.loc[
                prompt_mapping['input_options'] == 'research_prompt_equities',
                'prompt'
            ].iloc[0]
        )

        company_prompt = f'Company: {company_ticker}\n{prompt}'

        #RESEARCH - AI RESPONSE
        response = gemini_client.prompt(
            prompt=company_prompt,
            model=model,
            temperature=temperature,
            system_instruction=system_instruction
        )

        print("Response:", response)

        #RESEARCH - AI SAVE RESPONSE
        ai_api_storage.save_word_file(
            name=prompt_name,
            prompt=company_prompt,
            response=response,
            model=model
        )
        
        print(f"AI API response saved")
        log('STEP 12 — Gemini AI prompt: complete')

    #endregion

    log('DONE — a10_backtest_research.py completed successfully')
    _log_file.close()