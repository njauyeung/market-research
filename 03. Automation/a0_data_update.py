from _config import *
from concurrent.futures import ThreadPoolExecutor, as_completed
from queue import Queue
from threading import Thread, Lock
from a1_backtest_data import *
import datetime as dt
import os
import shutil
import logging
import sys

sys.path.insert(0, str(Path(__file__).parent.parent / ".claude" / "tools"))
from futures_roll_window import ensure_roll_window, ROLL_WINDOW_ROOTS   # noqa: E402  (6-month calendar-strip maintenance)

#######################################################################################
#DESCRIPTION & SETUP
#######################################################################################
#region

'''
[Purpose]
This file is intended to automatically and continuously update the existing files and
metadata files based on scheduled run. This file is intended to be run using the Task
Scheduler in Windows, to periodically collect, transform, and update data in the ETL
pipeline, so that analysis may be performed on the data that has been selected

[Setup]
To setup this file to run, follow these steps to set up the Windows Task Scheduler
1. Search Task Scheduler from the Start Menu
2. Right click the "Task Scheduler Library" and click "Create Task"
3. General tab
    > Add Name for Task
    > Add Description for Task (Optional)
    > Toggle "Run whether user is logged on or not"
    > Toggle "Run with highest privileges"
    > Select "Windows 10" in "Configure for"

4. Triggers tab
    > Select New
    > Select "On a Schedule" in "Begin the task"
    > Select "Daily" in Settings
    > Select "1" in "Recur every"
    > Select Start Date and Time
    > Toggle "Enabled" under Advanced Settings if not already

5. Actions tab
    > Select New
    > Select "Start a program" under "Action"
    > Under "Program/script", select the python executable on the local machine
        - Note that this is NOT the code to execute, but the python program to run
        - C:/Users/njauy/AppData/Local/Programs/Python/Python313/python.exe
    > Add the file path to the code in the "Add arguments (optional)" section
        - "C:/Users/njauy/OneDrive/Work/0. Financial Research/03. Automation/a0_data_update.py"
    > Add the file path to the folder in the "Start in (optional)" section
        - C:/Users/njauy/OneDrive/Work/0. Financial Research/01. Automation

6. Conditions tab
    > Toggle "Wake the computer to run this task"

7. Settings tab
    > Toggle "Allow task to be run on demand"
    > Select "3 days" under "Stop the task if it runs longer than"
    > Toggle "If the running task does not end when requested, force it to stop"

8. Save and close the task
9. Quality Assurance - Right click the task under Task Scheduler Library and hit run to test
'''
#endregion

#######################################################################################
#SCHEDULED UPDATE SCRIPT
#######################################################################################

if __name__ == "__main__":

    _root = Path(__file__).parent.parent

    #LOGGING
    log_path = _root / '02. Outputs' / '00. Logs' / '_task_data_pipeline.txt'
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=log_path,
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
    logging.info('Data: Pipeline Started')

    ###################################################################################
    #PRE-RUN - SERIES REGISTRY & API KEY MANAGER COPIES
    ###################################################################################
    #region

    timestamp = dt.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    destination_folder = str(_root / '02. Inputs' / '0. Metadata' / 'History')

    #PRE-RUN - API KEY MANAGER
    source_api = str(_root / '02. Inputs' / '0. Metadata' / 'api_key_manager.json')
    api_file_name = os.path.basename(source_api)
    api_name, api_ext = os.path.splitext(api_file_name)
    new_api_file_name = f'{timestamp}_{api_name}{api_ext}'
    api_destination_file = os.path.join(destination_folder, new_api_file_name)

    #PRE-RUN - SERIES REGISTRY
    source_registry = str(_root / '02. Inputs' / '0. Metadata' / 'series_registry.json')
    registry_file_name = os.path.basename(source_registry)
    registry_name, registry_ext = os.path.splitext(registry_file_name)
    new_registry_file_name = f'{timestamp}_{registry_name}{registry_ext}'
    registry_destination_file = os.path.join(destination_folder, new_registry_file_name)

    #PRE-RUN - ENSURE DESTINATION FOLDER EXISTS
    os.makedirs(destination_folder, exist_ok=True)

    #PRE-RUN - COPY AND RENAME
    shutil.copy2(source_api, api_destination_file)
    logging.info(f'Data: API Manager version history saved -> {new_api_file_name}')

    shutil.copy2(source_registry, registry_destination_file)
    logging.info(f'Data: Series Registry version history saved -> {new_registry_file_name}')

    #endregion

    try:
        ###################################h#######################################
        #CONFIGURATION - FILE PATHS
        ###########################################################################
        #region

        #FILE PATHS
        base_url_path = _root
        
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
            / '18. 1-Day Bars'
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

        options_chain_save_file_path = (
            base_url_path
            / '02. Inputs'
            / 'A.1. Options'
            / '18. 1-Day Bars'
        )

        implied_volatility_save_file_path = (
            base_url_path
            / '02. Inputs'
            / 'A.2. Volatility'
            / '18. 1-Day Bars'
        )

        # [USA SPENDING AWARDS] Flat transactional CSVs — one per award series
        usa_spending_save_file_path = (
            base_url_path
            / '02. Inputs'
            / 'D. Alternative Data'
            / '00. USA Spending'
        )

        # [CFTC CoT] Weekly time-series CSVs — one per futures market
        cftc_save_file_path = (
            base_url_path
            / '02. Inputs'
            / 'D. Alternative Data'
            / '01. CFTC CoT'
        )

        #endregion

        ###################################h#######################################
        #CONFIGURATION - INITIALIZATION
        ###########################################################################
        #region

        #INITIALIZE LOAD & METADATA CLASSES
        json_io_manager = JSONIOManager()
        yahoo_api_key_manager = APIKeyManager(
            json_io_manager=json_io_manager,
            service='yahoo',
            key_ids=yfinance_api_keys,
            daily_limit=100000,
            minute_limit=100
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
            daily_limit=475,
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

        # [USA SPENDING AWARDS] No auth required; 'public' is a dummy placeholder
        # Rate limit: 1,000 req/hr. Endpoint: POST /api/v2/search/spending_by_award/
        usa_spending_api_key_manager = APIKeyManager(
            json_io_manager=json_io_manager,
            service='usa_spending',
            key_ids=['public'],
            daily_limit=1000,
            minute_limit=20
        )
        usa_spending_client = USASpendingData(
            api_key_manager=usa_spending_api_key_manager
        )

        metadata = MetadataStorage(
            json_io_manager=json_io_manager,
            path=metadata_file_path
        )

        #SYMBOLS - STORAGE & LOADER
        symbol_storage = DataStorage(
            base_path=symbol_save_file_path,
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
            base_path=economic_save_file_path,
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

        #FINANCIAL DATA - STORAGE & LOADER
        financial_data_storage = DataStorage(
            base_path=financial_save_file_path,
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
            base_path=insider_save_file_path,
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
            base_path=alternative_save_file_path,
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

        #OPTIONS CHAIN - STORAGE & LOADER
        options_chain_storage = DataStorage(
            base_path=options_chain_save_file_path,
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

        #IMPLIED VOLATILITY - STORAGE & LOADER
        implied_volatility_storage = DataStorage(
            base_path=implied_volatility_save_file_path,
            metadata_storage=metadata
        )
        implied_volatility_loader = DataLoader(
            yahoo_api=yahoo_api,
            storage=implied_volatility_storage,
            pause_seconds=3
        )
        implied_volatility_update_manager = DataUpdateManager(
            loader=implied_volatility_loader,
            storage=implied_volatility_storage,
            metadata=metadata
        )

        # [USA SPENDING AWARDS] STORAGE & LOADER
        usa_spending_storage = DataStorage(
            base_path=usa_spending_save_file_path,
            metadata_storage=metadata
        )
        usa_spending_loader = DataLoader(
            usa_spending_data=usa_spending_client,
            storage=usa_spending_storage,
            pause_seconds=2
        )
        usa_spending_update_manager = DataUpdateManager(
            loader=usa_spending_loader,
            storage=usa_spending_storage,
            metadata=metadata
        )

        # [CFTC CoT] No auth required; 'public' is a dummy placeholder key.
        # Rate limit: Socrata public tier ~1,000 req/hr unauthenticated.
        # Endpoint: GET publicreporting.cftc.gov/resource/6dca-aqww.json
        cftc_api_key_manager = APIKeyManager(
            json_io_manager=json_io_manager,
            service='cftc',
            key_ids=['public'],
            daily_limit=1000,
            minute_limit=20
        )
        cftc_data = CFTCData(
            api_key_manager=cftc_api_key_manager
        )
        cftc_storage = DataStorage(
            base_path=cftc_save_file_path,
            metadata_storage=metadata
        )
        cftc_loader = DataLoader(
            cftc_data=cftc_data,
            storage=cftc_storage,
            pause_seconds=2
        )
        cftc_update_manager = DataUpdateManager(
            loader=cftc_loader,
            storage=cftc_storage,
            metadata=metadata
        )

        #FUTURES ROLL WINDOW - MAINTAIN THE 6-MONTH DATED-CONTRACT STRIP PER COMMODITY
        #Seed-only (no price pull here) — must run BEFORE metadata_data is loaded
        #below so any newly-seeded contract is included in THIS run's per-series
        #loop instead of waiting until tomorrow. Piloted on WTI alone 2026-07-14,
        #then extended same-day to every commodity confirmed to have reachable
        #dated contracts on Yahoo (see ROLL_WINDOW_ROOTS in futures_roll_window.py
        #for the full list + which commodities were checked and found NOT
        #reachable - don't add a root here without verifying it the same way).
        for _root, _exchange in ROLL_WINDOW_ROOTS:
            try:
                new_contracts = ensure_roll_window(root=_root, exchange=_exchange,
                                                   months_forward=6, apply=True)
                if new_contracts:
                    logging.info(f'Data: {_root}.{_exchange} roll window - seeded new contracts: {new_contracts}')
            except Exception as e:
                logging.error(f'Data: {_root}.{_exchange} roll window - ensure_roll_window failed: {e}')

        write_queue = Queue()
        metadata_data = metadata.json_io_manager.get_all(path=metadata.path)
        time.sleep(2)

        #endregion

        ##########################################################################
        #DATA ETL PIPELINE - SINGLE SERIES
        ##########################################################################
        #region

        #DATA ETL PIPELINE - WORKER (PROCESS)
        def process_series(
            series_uid,
            series_metadata,
            api_write = False
        ):

            source = series_metadata.get('source')
            type = series_metadata.get('type')
            series_id = series_metadata.get('series_id')
            frequency = series_metadata.get('frequency')

            try:

                #PRICE
                if source == 'yahoo' and type == 'price':
                    df = symbol_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        api_write=api_write
                    )
            
                #ECONOMIC - FRED
                elif source == 'fred' and type == 'economic':
                    df = fred_economic_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        api_write=api_write
                    )

                #ECONOMIC - BOC
                elif source == 'boc' and type == 'economic':
                    df = boc_economic_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        api_write=api_write
                    )

                #FINANCIAL - SEC
                elif source == 'sec' and type == 'financial':
                    df = financial_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        api_write=api_write
                    )

                #INSIDER - SEC
                # [FIX 2026-08-18] Was `source == 'sec'` — every registry entry for
                # this actually stores source='sec_insider' (uid prefix
                # sec_insider_insider_...), so this condition never matched and the
                # daily job silently skipped all 5,909 insider series since
                # onboarding (status stayed None forever). Also was requesting
                # form_types=SC 13D/13G (beneficial-ownership filings) instead of
                # Form 3/4/5 (actual insider TRADES) — same bug present in the
                # original a10_backtest_research.py bootstrap despite its own log
                # line claiming "pulling SEC Form 4". Omit form_types entirely so
                # it falls through to load_insider_data()'s own correct default
                # (['3','4','5']) instead of re-hardcoding a list here.
                elif source == 'sec_insider' and type == 'insider':
                    df = insider_update_manager.update_series(
                        series_id=series_id,
                        source='sec_insider',
                        frequency=frequency,
                    )
                
                #ALTERNATIVE - CNBC
                elif source == 'cnbc' and type == 'alternative':
                    df = alternative_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        api_write=api_write
                    )

                #OPTIONS CHAIN
                elif source == 'options_chain' and type == 'options_chain':
                    df = options_chain_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        api_write=api_write
                    )

                #IMPLIED VOLATILITY
                elif source == 'implied_volatility' and type == 'implied_volatility':
                    df = implied_volatility_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        api_write=api_write
                    )

                # [USA SPENDING] Annual time-series from /api/v2/search/spending_over_time/
                # spending_group, award_type_codes, agency_name, value_field stored in
                # series_registry at bootstrap time (via bootstrap_usas_registry.py).
                elif source == 'usas' and type == 'alternative':
                    usa_spending_params = {
                        'spending_group':   series_metadata.get('spending_group', 'fiscal_year'),
                        'award_type_codes': series_metadata.get('award_type_codes', ''),
                        'agency_name':      series_metadata.get('agency_name', ''),
                        'value_field':      series_metadata.get('value_field', 'aggregated_amount'),
                    }
                    df = usa_spending_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        usa_spending_params=usa_spending_params,
                        api_write=api_write
                    )

                # [USA SPENDING AWARDS] Incremental daily pull of award-level
                # contract/grant records. award_type_codes and agency_name are
                # stored in the series_registry entry at bootstrap time.
                elif source == 'usas_awards' and type == 'government_award':
                    usa_spending_params = {
                        'award_type_codes': series_metadata.get('award_type_codes', 'A,B,C,D'),
                        'agency_name':      series_metadata.get('agency_name', ''),
                    }
                    df = usa_spending_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        usa_spending_params=usa_spending_params,
                        api_write=api_write
                    )

                # [CFTC CoT] Weekly Commitments of Traders positioning.
                # market_code (+ optional report_type) are stored in the
                # series_registry entry at bootstrap time and read from there.
                elif source == 'cftc' and type == 'cot':
                    cftc_params = {
                        'market_code': series_metadata.get('market_code'),
                        'report_type': series_metadata.get('report_type', 'legacy_fut'),
                    }
                    df = cftc_update_manager.update_series(
                        series_id=series_id,
                        source=source,
                        frequency=frequency,
                        cftc_params=cftc_params,
                        api_write=api_write
                    )

                else:
                    logging.info(f'Data: {source.upper()} - {series_id} Skipped')
                    return None
            
                # CHANGED: 'Processed' vs the old 'Updated' — this line runs whenever the
                # worker completes without raising an exception, which includes the case
                # where no new rows were fetched (no-data, delisted, no_options). Using
                # 'Processed' avoids the false signal that new data was written.
                logging.info(f'Data: {source.upper()} - {series_id} Processed')

                # [FIX 2026-07-04] REGISTRY FRESHNESS WRITE-BACK. With api_write=False,
                # update_series saves CSVs but never advances last_observation_date in
                # the registry — 7,187 of 7,786 yahoo entries were frozen at 2026-03-04,
                # so every daily run re-downloaded ~4 months of bars per ticker and
                # rewrote every CSV in full (slow runs, throttled pulls, and the
                # truncated-tail corruption window). Route the freshness fields through
                # the existing merge-writer queue: df returned by update_series always
                # mirrors what is on disk, so its max index date IS the CSV's last bar.
                _freshness = {}
                try:
                    if (
                        df is not None
                        and len(df) > 0
                        and isinstance(df.index, pd.DatetimeIndex)
                        and pd.notna(df.index.max())
                    ):
                        _freshness['last_observation_date'] = (
                            df.index.max().strftime('%Y-%m-%d')
                        )
                        _freshness['last_updated'] = dt.datetime.now(
                            dt.timezone.utc
                        ).strftime('%Y-%m-%d %H:%M:%S')
                except Exception:
                    pass  # freshness is best-effort — never fail the series over it

                write_queue.put({
                    'series_uid': series_uid,
                    # CHANGED: 'processed' instead of 'success' — the actual lifecycle
                    # status (active / delisted / no_options) is written by update_series
                    # via update_metadata_run_state. This marker only indicates the series
                    # ran without an unhandled exception; writer_worker will not let it
                    # overwrite a terminal status already set on the entry.
                    'metadata': {'status': 'processed', **_freshness}
                })

                # [FIX 2026-08-18] Flag for the post-pool low-concurrency recheck pass
                # (see the main yahoo ThreadPoolExecutor block below) when this run
                # produced no new rows for a yahoo/price series that is plausibly
                # overdue — i.e. the exact "silently stale under concurrency" symptom
                # root-caused 2026-08-18. Compares the ORIGINAL last_observation_date
                # this worker started with against what it's about to write back;
                # doesn't wait on/read the async writer queue, which hasn't
                # necessarily flushed yet at this point in a concurrent run.
                if source == 'yahoo' and type == 'price':
                    _orig_last_obs = series_metadata.get('last_observation_date')
                    _new_last_obs = _freshness.get('last_observation_date')
                    if _orig_last_obs and _new_last_obs and _new_last_obs <= _orig_last_obs:
                        try:
                            _orig_ts = pd.to_datetime(_orig_last_obs).tz_localize(None)
                            _now_et = pd.Timestamp.now(tz='US/Eastern')
                            if symbol_update_manager._is_suspiciously_stale(_orig_ts, _now_et):
                                return (series_uid, series_metadata)
                        except Exception:
                            pass

                return None

            except Exception as e:

                write_queue.put({
                    'series_uid': series_uid,
                    'metadata': {
                        'status': 'error',
                        'error': str(e)
                    }
                })
                return None

        #DATA ETL PIPELINE - WRITER (QUEUE)
        # REWRITTEN: previously held a stale in-memory snapshot of metadata_data and
        # flushed it with write_all, which silently overwrote any status fields
        # ('delisted', 'no_options') that update_metadata_run_state wrote directly to
        # disk during the concurrent worker threads.
        #
        # New behaviour: the worker keeps only a local dict of queue-sourced deltas
        # (pending), then on each flush it READs the current registry from disk, MERGEs
        # only the queued deltas, and WRITEs back — preserving every direct write.
        # Terminal statuses ('delisted', 'no_options') are never overwritten by a
        # generic 'processed' marker from the success path.
        def writer_worker(
            write_queue,
            metadata_path
        ):
            _TERMINAL = {'delisted', 'no_options'}
            pending = {}     # uid -> update_dict (queue-sourced deltas only)
            batch_size = 100

            def _flush():
                if not pending:
                    return
                # READ current state — captures any direct writes by update_metadata_run_state
                current = metadata.json_io_manager.get_all(path=metadata_path) or {}
                for uid, updates in pending.items():
                    if uid in current:
                        # Preserve terminal statuses: don't let 'processed' overwrite 'delisted'
                        current_status = current[uid].get('status')
                        if current_status in _TERMINAL and updates.get('status') not in ('error',):
                            updates = {k: v for k, v in updates.items() if k != 'status'}
                        current[uid].update(updates)
                    else:
                        current[uid] = dict(updates)
                metadata.json_io_manager.write_all(path=metadata_path, data=current)
                pending.clear()

            while True:

                item = write_queue.get()

                #STOP SIGNAL
                if item is None:
                    write_queue.task_done()
                    break

                series_uid = item['series_uid']
                update_data = item['metadata']

                # Accumulate per-uid deltas (later messages override earlier ones)
                if series_uid in pending:
                    pending[series_uid].update(update_data)
                else:
                    pending[series_uid] = dict(update_data)

                if len(pending) >= batch_size:
                    _flush()

                write_queue.task_done()

            _flush()  # drain any remaining items before thread exits

        #START WRITER THREAD
        writer_thread = Thread(
            target=writer_worker,
            args=(write_queue, metadata.path),  # CHANGED: removed stale metadata_data arg
            daemon=True
        )

        writer_thread.start()

        #RUN PARALLEL WORKERS
        # [FIX 2026-08-18] Yahoo gets its own, smaller pool instead of sharing the
        # 32-worker pool with every other source. Root cause (confirmed 2026-08-18):
        # yfinance 1.3.0 shares one module-level cookie/crumb + HTTP session (YfData,
        # guarded by a single threading.Lock) across every yf.Ticker() call. At
        # 32-way concurrency that shared layer intermittently hands a subset of
        # threads a stale/empty result with NO exception raised — SPY logged
        # "Processed" for 3 consecutive trading days with zero new rows, while a
        # solo single-threaded call for the identical window succeeded immediately.
        # FRED/SEC/options pulls use separate HTTP clients unaffected by this, so
        # only yahoo needs throttling down.
        series_list = list(metadata_data.items())
        yahoo_series = [(uid, s) for uid, s in series_list if s.get('source') == 'yahoo']
        other_series = [(uid, s) for uid, s in series_list if s.get('source') != 'yahoo']

        YAHOO_MAX_WORKERS = 8

        stale_recheck = []
        with ThreadPoolExecutor(max_workers=YAHOO_MAX_WORKERS) as executor:

            futures = [
                executor.submit(process_series, uid, series)
                for uid, series in yahoo_series
            ]

            for future in as_completed(futures):
                try:
                    result = future.result()
                    if result:
                        stale_recheck.append(result)
                except Exception as e:
                    print('Worker Error:', e)

        # [FIX 2026-08-18] SECOND PASS — genuine verify-before-accepting-stale.
        # process_series() flags a yahoo series above when it returned no new rows
        # despite being plausibly overdue (_is_suspiciously_stale). The prior fix
        # (2026-07-15) retried inline, inside the same contended worker thread, so
        # it rarely escaped the concurrency window causing the problem in the first
        # place. This pass runs sequentially/low-concurrency AFTER the main yahoo
        # pool has fully drained, so it genuinely runs outside that contention.
        if stale_recheck:
            logging.info(
                f'Data: YAHOO - {len(stale_recheck)} series flagged suspiciously '
                f'stale after main pass — running low-concurrency recheck'
            )
            with ThreadPoolExecutor(max_workers=2) as recheck_executor:
                recheck_futures = [
                    recheck_executor.submit(process_series, uid, series)
                    for uid, series in stale_recheck
                ]
                for future in as_completed(recheck_futures):
                    try:
                        future.result()
                    except Exception as e:
                        print('Recheck Worker Error:', e)

        with ThreadPoolExecutor(max_workers=32) as executor:

            futures = [
                executor.submit(process_series, uid, series)
                for uid, series in other_series
            ]

            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as e:
                    print('Worker Error:', e)

        #WAIT FOR QUEUE COMPLETION
        write_queue.join()

        #SHUTDOWN WRITER THREAD
        write_queue.put(None)
        writer_thread.join()

        #endregion

        ##########################################################################
        #DATA ETL PIPELINE - MULTI SERIES
        ##########################################################################
        #region

        bls_series = []

        for series_uid, metadata in metadata_data.items():
            source = metadata.get('source')
            type = metadata.get('type')
            series_id = metadata.get('series_id')
            frequency = metadata.get('frequency')

            if source == 'bls' and type == 'economic':
                bls_series.append(series_id)

        if bls_series:
            df = bls_economic_update_manager.update_series_multiple(
                series_ids=bls_series,
                source='bls',
                frequency='monthly'
            )

            logging.info(f'Data: {source.upper()} - Series Updated')

        #endregion
    
    except Exception as e:
        logging.info(f'Data: Pipeline Failed {e}')
    
    logging.info('Data: Pipeline Complete')