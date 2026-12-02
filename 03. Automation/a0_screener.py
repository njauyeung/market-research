import pandas as pd
from _config import *
from a1_backtest_data import *
from a6_research_screeners import *
import logging

#######################################################################################
#SCREENER
#######################################################################################

if __name__ == "__main__":

    #LOGGING
    log_path = Path(__file__).parent.parent / '02. Outputs' / '00. Logs' / '_task_screener.txt'
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=log_path,
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
    logging.info('Screener: Pipeline Started')

    try:
        #CONFIGURATION - DATA
        backtest_config = get_backtest_config()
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
        yahoo_api = YahooFinanceTickers(
            api_key_manager=yahoo_api_key_manager
        )
        symbol_storage = DataStorage(
            base_path=backtest_config['symbol_save_file_path'],
            metadata_storage=metadata
        )
        symbol_loader = DataLoader(
            yahoo_api=yahoo_api,
            storage=symbol_storage,
            pause_seconds=2
        )

        #CONFIGURATION - STORAGE & SCREENERS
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
        atr_data_storage = DataStorage(
            base_path=backtest_config['atr_screeners_output_file_path'],
            metadata_storage=metadata
        )
        atr_screener = ATRScreener(
            data_loader = symbol_loader,
            input_data_storage = symbol_storage,
            output_data_storage = atr_data_storage,
            metadata = metadata
        )
        ma_50_data_storage = DataStorage(
            base_path=backtest_config['ma_50_screeners_output_file_path'],
            metadata_storage=metadata
        )
        ma_50_screener = MAScreener(
            data_loader = symbol_loader,
            input_data_storage = symbol_storage,
            output_data_storage = ma_50_data_storage,
            metadata = metadata
        )
        ma_200_data_storage = DataStorage(
            base_path=backtest_config['ma_200_screeners_output_file_path'],
            metadata_storage=metadata
        )
        ma_200_screener = MAScreener(
            data_loader = symbol_loader,
            input_data_storage = symbol_storage,
            output_data_storage = ma_200_data_storage,
            metadata = metadata
        )
        momentum_report_data_storage = DataStorage(
            base_path=backtest_config.get(
                'momentum_report_screeners_output_file_path',
                backtest_config['screeners_output_file_path'] / '06. Momentum Report'
            ),
            metadata_storage=metadata
        )
        momentum_report_screener = MomentumReportScreener(
            input_data_storage = symbol_storage,
            output_data_storage = momentum_report_data_storage,
            metadata = metadata
        )

        # [IV/ATR + IV HIGH SCREENERS] Shared options chain storage
        options_chain_storage = DataStorage(
            base_path=backtest_config['options_chain_save_file_path'],
            metadata_storage=metadata
        )
        iv_atr_data_storage = DataStorage(
            base_path=backtest_config.get(
                'iv_atr_screener_output_file_path',
                backtest_config['screeners_output_file_path'] / '07. IV ATR'
            ),
            metadata_storage=metadata
        )
        iv_atr_screener = IVAtrScreener(
            input_data_storage   = symbol_storage,
            options_data_storage = options_chain_storage,
            output_data_storage  = iv_atr_data_storage,
            metadata             = metadata
        )
        iv_high_data_storage = DataStorage(
            base_path=backtest_config.get(
                'iv_high_screener_output_file_path',
                backtest_config['screeners_output_file_path'] / '08. IV High'
            ),
            metadata_storage=metadata
        )
        iv_high_screener = IVHighScreener(
            input_data_storage   = symbol_storage,
            options_data_storage = options_chain_storage,
            output_data_storage  = iv_high_data_storage,
            metadata             = metadata
        )

        metadata_data = metadata.json_io_manager.get_all(path=metadata.path)
        series_ids = [
            meta['series_id'] for _, meta in metadata_data.items()
            if meta['source'] == 'yahoo' and meta['type'] == 'price'
        ]

        # [IV/ATR SCREENER] Tickers with options chain data, excluding terminal statuses
        options_series_ids = [
            meta['series_id'] for _, meta in metadata_data.items()
            if meta.get('source') == 'options_chain'
            and meta.get('status') not in ('delisted', 'no_options')
        ]

        ###############################################################################
        #MOMENTUM
        ###############################################################################
        #region

        try:
            logging.info('Screener: Momentum Pipeline Started')

            momentum_screener.momentum_screener(
                series_ids=series_ids
            )

            logging.info('Screener: Momentum Pipeline Complete')

        except Exception as e:
            logging.exception(f'Screener: Momentum Pipeline Failed {e}')

        #endregion

        ###############################################################################
        #GAINERS & LOSERS SCREENER
        ###############################################################################
        #region

        try:
            logging.info('Screener: Gainers & Losers Pipeline Started')

            gainers_losers_screener.gainers_losers_screener(
                series_ids=series_ids
            )

            logging.info('Screener: Gainers & Losers Pipeline Complete')

        except Exception as e:
            logging.exception(f'Screener: Gainers & Losers Pipeline Failed {e}')

        #endregion

        ###############################################################################
        #ATR SCREENER
        ###############################################################################
        #region

        try:
            logging.info('Screener: ATR Pipeline Started')

            atr_screener.atr_screener(
                series_ids=series_ids
            )

            logging.info('Screener: ATR Pipeline Complete')

        except Exception as e:
            logging.exception(f'Screener: ATR Pipeline Failed {e}')

        #endregion

        ###############################################################################
        #MA 50 SCREENER
        ###############################################################################
        #region

        try:
            logging.info('Screener: MA50 Pipeline Started')

            ma_50_screener.ma_screener(
                series_ids=series_ids,
                period=50
            )

            logging.info('Screener: MA50 Pipeline Complete')

        except Exception as e:
            logging.exception(f'Screener: MA50 Pipeline Failed {e}')

        #endregion

        ###############################################################################
        #MA 200 SCREENER
        ###############################################################################
        #region

        try:
            logging.info('Screener: MA200 Pipeline Started')

            ma_200_screener.ma_screener(
                series_ids=series_ids,
                period=200
            )

            logging.info('Screener: MA200 Pipeline Complete')

        except Exception as e:
            logging.exception(f'Screener: MA200 Pipeline Failed {e}')

        #endregion

        ###############################################################################
        #MOMENTUM REPORT SCREENER
        ###############################################################################
        #region

        try:
            logging.info('Screener: Momentum Report Pipeline Started')

            momentum_report_screener.run(
                series_ids=series_ids
            )

            logging.info('Screener: Momentum Report Pipeline Complete')

        except Exception as e:
            logging.exception(f'Screener: Momentum Report Pipeline Failed {e}')

        #endregion

        ###############################################################################
        #IV / ATR SCREENER
        ###############################################################################
        #region

        try:
            logging.info('Screener: IV/ATR Pipeline Started')

            iv_atr_screener.iv_atr_screener(
                series_ids=options_series_ids,
                iv_threshold=1.00
            )

            logging.info('Screener: IV/ATR Pipeline Complete')

        except Exception as e:
            logging.exception(f'Screener: IV/ATR Pipeline Failed {e}')

        #endregion

        ###############################################################################
        #IV HIGH SCREENER
        ###############################################################################
        #region

        try:
            logging.info('Screener: IV High Pipeline Started')

            # 2026-07-23: lowered from 1.00 (100%) to 0.80 (80%) per user request —
            # feeds the daily report's new "purely IV > 80%" section.
            iv_high_screener.iv_high_screener(
                series_ids=options_series_ids,
                iv_threshold=0.80
            )

            logging.info('Screener: IV High Pipeline Complete')

        except Exception as e:
            logging.exception(f'Screener: IV High Pipeline Failed {e}')

        #endregion

    except Exception as e:
        logging.exception(f'Screener: Pipeline Failed {e}')
