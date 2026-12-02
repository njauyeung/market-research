from a1_backtest_data import *
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
import pandas as pd
import numpy as np

#######################################################################################
#SCREENERS
#######################################################################################

class Screeners:
    '''
    [Class]
    '''

    def __init__(
        self,
        data_loader: DataLoader,
        input_data_storage: DataStorage,
        output_data_storage: DataStorage,
        metadata: MetadataStorage
    ):
        
        self.loader = data_loader
        self.input_storage = input_data_storage
        self.output_storage = output_data_storage
        self.metadata = metadata

    ###################################################################################
    #SCREENERS - MOMENTUM SCREENER
    ###################################################################################

    def momentum_screener(
        self,
        series_ids: list[str],
        benchmark: str = 'SPY',
        lookback_period: int = 252,
        skip_recent_days: int = 30,
        average_volume_period: int = 50,
        soft_breakout_pct: float = 0.005,
        volume_threshold: float = 1.2,
        proximity_threshold: float = 0.05
    ):

        '''
        [Function]
        Momentum Screener Using the 52-Week High List

        [Parameters]
        - series_ids: List of stock tickers to screen (e.g. ['AAPL', 'MSFT', 'GOOG'])
        - benchmark: Benchmark ticker for Relative Strength Calculation
        - lookback_period: Lookback period for rolling highs/lows
        - skip_recent_days: Skips # of Days for RSI Calculation
        - average_volume_period: Period for Calculating Average Volume
        - soft_breakout_pct: Within 0.5% of 52-Week High/Low = Breakout
        - volume_threshold: Volume Ratio Threshold
        - proximity_threshold: Within 5% of 52-Week High/Low = Near Breakout

        [Returns]
        - high_breakout_df: DataFrame of Stocks Near 52-Week High Breakouts
        - near_high_breakout_df: DataFrame of Stocks Near 52-Week Highs
        - low_breakout_df: DataFrame of Stocks Near 52-Week Low Breakouts
        - near_low_breakout_df: DataFrame of Stocks Near 52-Week Lows
        '''

        ###############################################################################
        #MOMENTUM SCREENER - LOAD DATA
        ###############################################################################
        #region

        current_date = pd.Timestamp.now().strftime('%Y-%m-%d')

        #MOMENTUM SCREENER - CREATES DICTIONARY & FILTERS FOR NONE DATA
        series_ids = list(set(series_ids) | {benchmark})
        data_dict = {}
        
        for i, sid in enumerate(series_ids):
            df = self.input_storage.load_df(sid)
            data_dict[sid] = df
            print(f'Screener (Momentum): {i+1}/{len(series_ids)} Loaded Data for {sid}')

        data_dict = {k: v for k, v in data_dict.items() if v is not None}

        if not data_dict:
            print('Screener (Momentum): No Valid Data Loaded')
            return None

        #endregion

        ###############################################################################
        #MOMENTUM SCREENER - PRICE AND VOLUME
        ###############################################################################
        #region

        master_index = pd.Index(
            sorted(set().union(*[df.index for df in data_dict.values()]))
        )

        # [FIX 2026-07-04] MEMORY-EFFICIENT REWRITE. The previous implementation
        # materialised full (n_dates x n_tickers) frames for close/high/low/volume
        # plus three .rolling() copies — ~712 MiB EACH at 7,786 tickers x ~12,000
        # dates (~5 GB peak), failing daily since June with numpy ArrayMemoryError.
        # Only the trailing windows and three close rows are ever consumed
        # (.iloc[-1] of each rolling frame; RS rows [0] and [-skip_recent_days]),
        # so build exactly those slices per ticker. Results are identical:
        #   tail(w).max()  == rolling(w, min_periods=1).max().iloc[-1]
        #   tail(w).mean() == rolling(w).mean().iloc[-1]   (len >= w)
        # Peak memory drops from ~5 GB to ~50 MB.

        n_dates = len(master_index)
        rs_positions = [0, n_dates - skip_recent_days, n_dates - 1]

        close_rows_d, high_d, low_d, volume_ratio_d = {}, {}, {}, {}
        for k, v in data_dict.items():
            dfr = v.reindex(master_index)
            close_s = dfr['close'].ffill()
            close_rows_d[k] = close_s.iloc[rs_positions].reset_index(drop=True)
            high_d[k] = dfr['high'].ffill().tail(lookback_period)
            low_d[k] = dfr['low'].ffill().tail(lookback_period)

            # [FIX 2026-07-11] Volume ratio computed on the ticker's OWN trailing
            # rows, not reindexed to master_index. master_index is the union of
            # dates across the whole screened universe, which mixes equities
            # (whose "today" bar only lands after the 4pm close) with FX/futures
            # (near-24h sessions, already posting a bar for the pull day at 7am).
            # Reindexing equities to that union + fillna(0) on volume forced
            # every equity's most recent day to 0 volume (price columns masked
            # this via .ffill(), volume didn't), zeroing VolRatio workspace-wide
            # and silently blocking every breakout. Using each ticker's own last
            # valid trading day sidesteps the cross-asset calendar mismatch.
            vol_tail = v['volume'].dropna().tail(average_volume_period)
            volume_ratio_d[k] = (vol_tail.iloc[-1] / vol_tail.mean()) if len(vol_tail) > 0 else np.nan

        close_rows = pd.concat(close_rows_d, axis=1)   # rows: [first, -skip, last]
        high_tail = pd.concat(high_d, axis=1)
        low_tail = pd.concat(low_d, axis=1)
        volume_ratio = pd.Series(volume_ratio_d)

        #endregion

        ###############################################################################
        #MOMENTUM SCREENER - ROLLING METRICS
        ###############################################################################
        #region

        current_close = close_rows.iloc[-1]
        rolling_high_today = high_tail.max()
        rolling_low_today = low_tail.min()

        #endregion

        ###############################################################################
        #MOMENTUM SCREENER - VOLUME RATIO
        ###############################################################################
        #region

        # volume_ratio computed above in the per-ticker load loop (see [FIX 2026-07-11])

        #endregion

        ###############################################################################
        #MOMENTUM SCREENER - RELATIVE STRENGTH
        ###############################################################################
        #region

        # RS momentum = (close/benchmark at t-skip) / (close/benchmark at t0) - 1
        # — identical to the prior full-frame division, computed on two rows only.
        rs_momentum = (
            (close_rows.iloc[1] / close_rows[benchmark].iloc[1]) /
            (close_rows.iloc[0] / close_rows[benchmark].iloc[0])
        ) - 1

        rs_momentum = rs_momentum.drop(benchmark, errors='ignore').sort_values(ascending=False)

        #endregion

        ###############################################################################
        #MOMENTUM SCREENER - PROXIMITY TO ROLLING HIGH/LOW
        ###############################################################################
        #region

        proximity_high = (rolling_high_today - current_close) / rolling_high_today
        proximity_low = (current_close - rolling_low_today) / rolling_low_today

        #endregion

        ###############################################################################
        #MOMENTUM SCREENER - BREAKOUTS & NEAR BREAKOUTS
        ###############################################################################
        #region

        snapshot = pd.DataFrame({
            "Price": current_close,
            "52W_High": rolling_high_today,
            "52W_Low": rolling_low_today,
            "ProxHigh": proximity_high,
            "ProxLow": proximity_low,
            "VolRatio": volume_ratio,
            "RS": rs_momentum
        })

        # Drop benchmark once, safely
        snapshot = snapshot.drop(index=benchmark, errors='ignore')

        high_breakers = (snapshot["ProxHigh"] <= soft_breakout_pct) & (snapshot["VolRatio"] > volume_threshold)
        near_highs = (snapshot["ProxHigh"] <= proximity_threshold) & (~high_breakers) & (snapshot["52W_High"] > 0)
        low_breakers = (snapshot["ProxLow"] <= soft_breakout_pct) & (snapshot["VolRatio"] > volume_threshold)
        near_lows = (snapshot["ProxLow"] <= proximity_threshold) & (~low_breakers) & (snapshot["52W_Low"] > 0)

        #endregion

        ###############################################################################
        #MOMENTUM SCREENER - RESULTS
        ###############################################################################
        #region
        
        # [FIX 2026-07-04] Compute the distance columns on the FILTERED frame via
        # lambda. Passing the full-index snapshot Series to .assign() ENLARGES the
        # filtered frame under pandas 3.x, injecting one phantom all-NaN row per
        # non-matching ticker into every screener output.
        high_breakout_df = snapshot.loc[high_breakers].assign(**{"Distance to High (%)": lambda d: (d["ProxHigh"]*100).round(2)})
        near_high_breakout_df = snapshot.loc[near_highs].assign(**{"Distance to High (%)": lambda d: (d["ProxHigh"]*100).round(2)})
        low_breakout_df = snapshot.loc[low_breakers].assign(**{"Distance to Low (%)": lambda d: (d["ProxLow"]*100).round(2)})
        near_low_breakout_df = snapshot.loc[near_lows].assign(**{"Distance to Low (%)": lambda d: (d["ProxLow"]*100).round(2)})

        #endregion

        ###############################################################################
        #MOMENTUM SCREENER - RESULTS
        ###############################################################################
        #region

        #MOMENTUM SCREENER - HIGH BREAKOUTS
        self.output_storage.save_df(
            symbol=f'{current_date}_momentum_screener_high_breakouts',
            df=high_breakout_df,
            update_metadata=False
        )

        print(f'Screener (Momentum): High Breakouts Found: {len(high_breakout_df)}')

        #MOMENTUM SCREENER - NEAR HIGH BREAKOUTS
        self.output_storage.save_df(
            symbol=f'{current_date}_momentum_screener_near_high_breakouts',
            df=near_high_breakout_df,
            update_metadata=False
        )

        print(f'Screener (Momentum): Near High Breakouts Found: {len(near_high_breakout_df)}')

        #MOMENTUM SCREENER - LOW BREAKOUTS
        self.output_storage.save_df(
            symbol=f'{current_date}_momentum_screener_low_breakouts',
            df=low_breakout_df,
            update_metadata=False
        )

        print(f'Screener (Momentum): Low Breakouts Found: {len(low_breakout_df)}')

        #MOMENTUM SCREENER - NEAR LOW BREAKOUTS
        self.output_storage.save_df(
            symbol=f'{current_date}_momentum_screener_near_low_breakouts',
            df=near_low_breakout_df,
            update_metadata=False
        )
                        
        print(f'Screener (Momentum): Near Low Breakouts Found: {len(near_low_breakout_df)}')

        return {
            'high_breakouts': high_breakout_df,
            'near_high_breakouts': near_high_breakout_df,
            'low_breakouts': low_breakout_df,
            'near_low_breakouts': near_low_breakout_df
        }

        #endregion

    ###################################################################################
    #SCREENERS - DAILY MOVER SCREENER
    ###################################################################################

    def gainers_losers_screener(
        self,
        series_ids: list[str],
        n_results: int = 25,
        movement_threshold = 0.05,
        volume_threshold = 1000000
    ):
        
        '''
        [Function]
        Gainers & Losers Screener Using the 52-Week High List

        [Parameters]
        - series_ids: List of stock tickers to screen (e.g. ['AAPL', 'MSFT', 'GOOG'])
        - n_results: # of results to include and filter for top_gainers and top_losers
            > Default: Top and Bottom 25
        - movement_threshold: Minimum threshold for screener to pick up results
            > Default: 5%
        - volume_threshold: Minimum volume threshold for screener to pick up results
            > Default: 1,000,000

        [Returns]
        - top_gainers: pd.DataFrame containing the top n_results gainers of the day
        - top_losers: pd.DataFrame containing the top n_results losers of the day
        '''

        ###############################################################################
        #GAINERS & LOSERS SCREENER - LOAD DATA
        ###############################################################################
        #region

        current_date = pd.Timestamp.now().strftime('%Y-%m-%d')

        #GAINERS & LOSERS SCREENER - CREATES DICTIONARY & FILTERS FOR NONE DATA
        data_dict = {}
        
        for i, sid in enumerate(series_ids):
            df = self.input_storage.load_df(sid)
            data_dict[sid] = df
            print(f'Screener (Gainers & Losers): {i+1}/{len(series_ids)} Loaded Data for {sid}')

        data_dict = {k: v for k, v in data_dict.items() if v is not None}

        if not data_dict:
            print('Screener (Gainers & Losers): No Valid Data Loaded')
            return None

        #endregion

        ###############################################################################
        #GAINERS & LOSERS SCREENER - CALCULATE DAILY MOVES
        ###############################################################################
        #region

        results = []

        for sid, df in data_dict.items():

            try:
                
                df = df.sort_index()

                if len(df) < 2:
                    continue

                prev_close = df['close'].iloc[-2]
                current_close = df['close'].iloc[-1]
                
                prev_volume = df['volume'].iloc[-2]
                current_volume = df['volume'].iloc[-1]

                #GAINERS & LOSERS SCREENER - FILTER OUT PENNY STOCKS
                if current_close < 5:
                    continue

                #GAINERS & LOSERS SCREENER - FILTER OUT 0 STOCKS
                if prev_close == 0:
                    continue

                #GAINERS & LOSERS SCREENER - FILTER FOR VOLUME
                if (prev_volume < volume_threshold) or (current_volume < volume_threshold):
                    continue

                pct_change = (current_close - prev_close) / prev_close
                volume_ratio = current_volume / prev_volume

                results.append({
                    'ticker': sid,
                    'prev_close': prev_close,
                    'current_close': current_close,
                    'prev_volume': prev_volume,
                    'current_volume': current_volume,
                    'volume_ratio': volume_ratio,
                    'pct_change': pct_change
                })

            except Exception as e:
                print(f'Screener (Gainers & Losers): Error Processing {sid}. {e}')

        if not results:
            print(f'Screener (Gainers & Losers): No Valid Results')
            return None
        
        results_df = pd.DataFrame(results)

        #endregion

        ###############################################################################
        #GAINERS & LOSERS SCREENER - IDENTIFY TOP GAINERS & LOSERS
        ###############################################################################
        #region

        results_df = results_df.sort_values('pct_change', ascending=False)

        #GAINERS & LOSERS SCREENER - TOP GAINERS & TOP LOSERS
        top_gainers = results_df.nlargest(n_results, 'pct_change').reset_index(drop=True)
        top_losers = results_df.nsmallest(n_results, 'pct_change').reset_index(drop=True)

        #GAINERS & LOSERS SCREENER - MOVEMENT FILTER
        top_gainers = top_gainers[top_gainers['pct_change'] >= movement_threshold]
        top_losers = top_losers[top_losers['pct_change'] <= -movement_threshold]

        #endregion

        ###############################################################################
        #GAINERS & LOSERS SCREENER - RESULTS
        ###############################################################################
        #region

        #GAINERS & LOSERS SCREENER - TOP GAINERS
        self.output_storage.save_df(
            symbol=f'{current_date}_screener_top_gainers',
            df=top_gainers,
            update_metadata=False
        )

        print(f'Screener (Gainers & Losers): Top Gainers Complete')

        #GAINERS & LOSERS SCREENER - TOP LOSERS
        self.output_storage.save_df(
            symbol=f'{current_date}_screener_top_losers',
            df=top_losers,
            update_metadata=False
        )

        print(f'Screener (Gainers & Losers): Top Losers Complete')

        return {
            'top_gainers': top_gainers,
            'top_losers': top_losers
        }

        #endregion


#######################################################################################
#ATR SCREENER
#######################################################################################

class ATRScreener:
    '''
    [Class]
    Average True Range (ATR) Screener.

    Calculates ATR for each ticker in the universe and ranks by ATR% (ATR / Price),
    which measures volatility relative to price. High ATR% = high relative volatility.

    [Parameters]
    - data_loader: DataLoader instance for fetching fresh price data
    - input_data_storage: DataStorage pointing to price bar CSVs (source data)
    - output_data_storage: DataStorage pointing to ATR screener output folder
    - metadata: MetadataStorage instance
    '''

    def __init__(
        self,
        data_loader: DataLoader,
        input_data_storage: DataStorage,
        output_data_storage: DataStorage,
        metadata: MetadataStorage
    ):

        self.loader = data_loader
        self.input_storage = input_data_storage
        self.output_storage = output_data_storage
        self.metadata = metadata

    ###################################################################################
    #ATR SCREENER - ATR SCREENER
    ###################################################################################

    def atr_screener(
        self,
        series_ids: list[str],
        period: int = 14,
        n_results: int = 25,
        min_price: float = 1.0,
        min_volume: int = 500000,
        volume_avg_period: int = 50
    ):

        '''
        [Function]
        ATR Screener — ranks stocks by Average True Range as a % of price.

        ATR measures average daily price range (high-to-low + gap). ATR% normalises
        this by the closing price so results are comparable across price levels.

        [Parameters]
        - series_ids: List of tickers to screen
        - period: ATR rolling window (default 14 days, Wilder convention)
        - n_results: Number of top results to return and save (default 25)
        - min_price: Minimum closing price filter — excludes penny stocks
        - min_volume: Minimum current-day volume filter
        - volume_avg_period: Lookback for average volume used in VolRatio

        [Returns]
        - dict with key 'top_atr': pd.DataFrame of top n_results ranked by ATR%
        '''

        ###############################################################################
        #ATR SCREENER - LOAD DATA
        ###############################################################################
        #region

        current_date = pd.Timestamp.now().strftime('%Y-%m-%d')

        data_dict = {}

        for i, sid in enumerate(series_ids):
            df = self.input_storage.load_df(sid)
            data_dict[sid] = df
            print(f'Screener (ATR): {i+1}/{len(series_ids)} Loaded Data for {sid}')

        data_dict = {k: v for k, v in data_dict.items() if v is not None}

        if not data_dict:
            print('Screener (ATR): No Valid Data Loaded')
            return None

        #endregion

        ###############################################################################
        #ATR SCREENER - CALCULATE ATR PER TICKER
        ###############################################################################
        #region

        results = []

        for sid, df in data_dict.items():

            try:

                df = df.sort_index()

                # ATR SCREENER - NEED AT LEAST period + 1 ROWS FOR TRUE RANGE
                if len(df) < period + 1:
                    continue

                current_close = df['close'].iloc[-1]
                current_volume = df['volume'].iloc[-1]

                # ATR SCREENER - PRICE FILTER
                if current_close < min_price:
                    continue

                # ATR SCREENER - VOLUME FILTER
                if current_volume < min_volume:
                    continue

                # ATR SCREENER - TRUE RANGE COMPONENTS
                # TR = max(H-L, |H-PrevC|, |L-PrevC|)
                high = df['high']
                low = df['low']
                prev_close = df['close'].shift(1)

                tr = pd.concat([
                    (high - low),
                    (high - prev_close).abs(),
                    (low - prev_close).abs()
                ], axis=1).max(axis=1)

                # ATR SCREENER - ROLLING ATR (Wilder: simple rolling mean over period)
                atr = tr.rolling(window=period, min_periods=period).mean().iloc[-1]

                if pd.isna(atr) or atr <= 0:
                    continue

                atr_pct = (atr / current_close) * 100

                # ATR SCREENER - VOLUME RATIO
                avg_volume = df['volume'].rolling(window=volume_avg_period, min_periods=1).mean().iloc[-1]
                volume_ratio = (current_volume / avg_volume) if avg_volume > 0 else 0.0

                # ATR SCREENER - PRICE RANGE (TODAY'S HIGH - LOW)
                day_range = df['high'].iloc[-1] - df['low'].iloc[-1]
                day_range_pct = (day_range / current_close) * 100

                results.append({
                    'ticker':        sid,
                    'price':         round(current_close, 2),
                    'atr':           round(atr, 4),
                    'atr_pct':       round(atr_pct, 2),
                    'day_range_pct': round(day_range_pct, 2),
                    'volume_ratio':  round(volume_ratio, 2),
                    'avg_volume':    int(avg_volume) if not np.isnan(avg_volume) else 0,
                    'current_volume': int(current_volume)
                })

            except Exception as e:
                print(f'Screener (ATR): Error Processing {sid}. {e}')

        #endregion

        ###############################################################################
        #ATR SCREENER - RANK AND SAVE
        ###############################################################################
        #region

        if not results:
            print('Screener (ATR): No Valid Results')
            return None

        results_df = pd.DataFrame(results)

        top_atr = results_df.nlargest(n_results, 'atr_pct').reset_index(drop=True)

        self.output_storage.save_df(
            symbol=f'{current_date}_atr_screener',
            df=top_atr,
            update_metadata=False
        )

        print(f'Screener (ATR): Top ATR Results Saved: {len(top_atr)}')

        return {'top_atr': top_atr}

        #endregion


#######################################################################################
#MA SCREENER
#######################################################################################

class MAScreener:
    '''
    [Class]
    Moving Average (MA) Screener.

    Screens a ticker universe against a simple moving average (default 50-day or 200-day).
    Produces four output lists per run:
      - above_ma:      price currently above the MA (bullish bias), ranked by distance
      - below_ma:      price currently below the MA (bearish bias), ranked by distance
      - crossed_above: crossed above the MA within the last `lookback_cross` sessions
      - crossed_below: crossed below the MA within the last `lookback_cross` sessions

    [Parameters]
    - data_loader: DataLoader instance for fetching fresh price data
    - input_data_storage: DataStorage pointing to price bar CSVs (source data)
    - output_data_storage: DataStorage pointing to MA screener output folder
    - metadata: MetadataStorage instance
    '''

    def __init__(
        self,
        data_loader: DataLoader,
        input_data_storage: DataStorage,
        output_data_storage: DataStorage,
        metadata: MetadataStorage
    ):

        self.loader = data_loader
        self.input_storage = input_data_storage
        self.output_storage = output_data_storage
        self.metadata = metadata

    ###################################################################################
    #MA SCREENER - MA SCREENER
    ###################################################################################

    def ma_screener(
        self,
        series_ids: list[str],
        period: int = 50,
        lookback_cross: int = 5,
        n_results: int = 25,
        min_price: float = 1.0,
        min_volume: int = 500000,
        volume_avg_period: int = 50
    ):

        '''
        [Function]
        Moving Average Screener — ranks stocks by proximity to their {period}-day MA
        and identifies recent crossovers.

        [Parameters]
        - series_ids: List of tickers to screen
        - period: MA window in days (default 50; use 200 for long-term trend)
        - lookback_cross: Sessions to look back when detecting crossovers (default 5)
        - n_results: Maximum rows in each output table (default 25)
        - min_price: Minimum closing price — penny stock filter
        - min_volume: Minimum current-day volume filter
        - volume_avg_period: Lookback for average volume used in VolRatio

        [Returns]
        - dict with keys: above_ma, below_ma, crossed_above, crossed_below
          Each is a pd.DataFrame; value is None if no qualifying results.
        '''

        ###############################################################################
        #MA SCREENER - LOAD DATA
        ###############################################################################
        #region

        current_date = pd.Timestamp.now().strftime('%Y-%m-%d')

        data_dict = {}

        for i, sid in enumerate(series_ids):
            df = self.input_storage.load_df(sid)
            data_dict[sid] = df
            print(f'Screener (MA{period}): {i+1}/{len(series_ids)} Loaded Data for {sid}')

        data_dict = {k: v for k, v in data_dict.items() if v is not None}

        if not data_dict:
            print(f'Screener (MA{period}): No Valid Data Loaded')
            return None

        #endregion

        ###############################################################################
        #MA SCREENER - CALCULATE METRICS PER TICKER
        ###############################################################################
        #region

        above_ma_rows      = []
        below_ma_rows      = []
        crossed_above_rows = []
        crossed_below_rows = []

        for sid, df in data_dict.items():

            try:

                df = df.sort_index()

                # MA SCREENER - MINIMUM ROWS: period + lookback_cross
                if len(df) < period + lookback_cross:
                    continue

                current_close = df['close'].iloc[-1]
                current_volume = df['volume'].iloc[-1]

                # MA SCREENER - PRICE & VOLUME FILTERS
                if current_close < min_price:
                    continue
                if current_volume < min_volume:
                    continue

                # MA SCREENER - SIMPLE MOVING AVERAGE
                ma_series = df['close'].rolling(window=period, min_periods=period).mean()
                current_ma = ma_series.iloc[-1]

                if pd.isna(current_ma) or current_ma <= 0:
                    continue

                distance_pct = ((current_close - current_ma) / current_ma) * 100

                # MA SCREENER - VOLUME RATIO
                avg_volume = df['volume'].rolling(
                    window=volume_avg_period, min_periods=1
                ).mean().iloc[-1]
                volume_ratio = (current_volume / avg_volume) if avg_volume > 0 else 0.0

                row = {
                    'ticker':         sid,
                    'price':          round(current_close, 2),
                    f'ma_{period}':   round(current_ma, 2),
                    'distance_pct':   round(distance_pct, 2),
                    'volume_ratio':   round(volume_ratio, 2),
                    'avg_volume':     int(avg_volume) if not np.isnan(avg_volume) else 0,
                    'current_volume': int(current_volume)
                }

                # MA SCREENER - ABOVE / BELOW CLASSIFICATION
                if distance_pct >= 0:
                    above_ma_rows.append(row)
                else:
                    below_ma_rows.append(row)

                # MA SCREENER - CROSSOVER DETECTION
                # Cross ABOVE: price was below the MA at some point in the lookback window
                # and is now above it.
                window_close = df['close'].iloc[-(lookback_cross + 1):-1]
                window_ma    = ma_series.iloc[-(lookback_cross + 1):-1]

                was_below = (window_close < window_ma).any()
                was_above = (window_close > window_ma).any()

                if current_close > current_ma and was_below:
                    crossed_above_rows.append(row)
                elif current_close < current_ma and was_above:
                    crossed_below_rows.append(row)

            except Exception as e:
                print(f'Screener (MA{period}): Error Processing {sid}. {e}')

        #endregion

        ###############################################################################
        #MA SCREENER - RANK AND SAVE
        ###############################################################################
        #region

        def _to_df_top(rows: list, sort_col: str, ascending: bool):
            if not rows:
                return None
            df_out = pd.DataFrame(rows).sort_values(sort_col, ascending=ascending)
            return df_out.head(n_results).reset_index(drop=True)

        above_ma_df      = _to_df_top(above_ma_rows,      'distance_pct', ascending=False)
        below_ma_df      = _to_df_top(below_ma_rows,      'distance_pct', ascending=True)
        crossed_above_df = _to_df_top(crossed_above_rows, 'volume_ratio', ascending=False)
        crossed_below_df = _to_df_top(crossed_below_rows, 'volume_ratio', ascending=False)

        for label, df_out in [
            (f'above_ma{period}',         above_ma_df),
            (f'below_ma{period}',         below_ma_df),
            (f'crossed_above_ma{period}', crossed_above_df),
            (f'crossed_below_ma{period}', crossed_below_df),
        ]:
            if df_out is not None:
                self.output_storage.save_df(
                    symbol=f'{current_date}_ma{period}_screener_{label}',
                    df=df_out,
                    update_metadata=False
                )
                print(f'Screener (MA{period}): {label} — {len(df_out)} results saved')
            else:
                print(f'Screener (MA{period}): {label} — no results')

        return {
            'above_ma':      above_ma_df,
            'below_ma':      below_ma_df,
            'crossed_above': crossed_above_df,
            'crossed_below': crossed_below_df
        }

        #endregion


#######################################################################################
# MOMENTUM REPORT SCREENER
#######################################################################################

class MomentumReportScreener:
    '''
    [Class]
    Multi-Timeframe Momentum Report Screener.

    Screens a ticker universe across three consensus timeframes (13w / 26w / 52w) and
    produces a tiered report that mirrors the MM Momentum Report format:

      Tier 1 — Highest Consensus: qualifying in ALL 3 timeframes
      Tier 2 — Strong Consensus:  qualifying in 2/3 timeframes

    A ticker "qualifies" in a timeframe when its price return over that window is
    positive (> 0%).  Results within each tier are sorted by composite_score descending.

    [Metrics computed per ticker]
    - composite_score     Weighted momentum score (see _compute_composite)
    - timeframes          Qualifying windows formatted as "13w · 26w · 52w"
    - timeframe_count     Count of qualifying windows (2 or 3)
    - new_highs_7d        Trading sessions in the past 7 days where the intraday high
                          exceeded all prior 252-session highs (count of new 52w highs)
    - best_20d_return     Maximum rolling 20-day return over the past 252 sessions (%)
    - best_timeframe      Window label with the highest raw return (e.g. "52w (252d)")
    - ret_5d              5-session price return (%)
    - ret_13w             13-week (65-day) price return (%)
    - ret_26w             26-week (126-day) price return (%)
    - ret_52w             52-week (252-day) price return (%)
    - pct_from_52w_high   % distance from the 252-session high (negative = below peak)
    - above_sma50         % above 50-day simple moving average
    - above_sma200        % above 200-day simple moving average
    - price               Last closing price
    - avg_volume_50d      50-session average volume

    [Parameters — __init__]
    - input_data_storage:  DataStorage pointing to daily price bar CSVs
    - output_data_storage: DataStorage pointing to the momentum report output folder
    - metadata:            MetadataStorage instance

    [Usage]
    screener = MomentumReportScreener(
        input_data_storage=symbol_storage,
        output_data_storage=momentum_report_storage,
        metadata=metadata
    )
    results = screener.run(series_ids=['AAPL', 'MSFT', ...])
    tier1_df = results['tier1']  # 3/3 timeframe stocks
    tier2_df = results['tier2']  # 2/3 timeframe stocks
    '''

    # Timeframe windows in calendar trading days
    TF_WINDOWS = {'13w': 65, '26w': 126, '52w': 252}

    def __init__(
        self,
        input_data_storage: DataStorage,
        output_data_storage: DataStorage,
        metadata: MetadataStorage
    ):
        self.input_storage  = input_data_storage
        self.output_storage = output_data_storage
        self.metadata       = metadata

    ####################################################################################
    # MOMENTUM REPORT SCREENER — COMPOSITE SCORE
    ####################################################################################

    @staticmethod
    def _compute_composite(
        timeframe_count:    int,
        ret_5d:             float,
        best_20d_return:    float,
        best_tf_return:     float,
        new_highs_7d:       int,
        pct_from_52w_high:  float,
        above_sma50:        float,
        above_sma200:       float
    ) -> float:
        '''
        [Function]
        Weighted composite momentum score.  Component breakdown:

        Component               Weight / Cap        Rationale
        ─────────────────────── ─────────────────── ──────────────────────────────────
        Tier bonus              +15 per timeframe   Rewards multi-timeframe consensus
        5d return               ×0.22, cap 200%     Captures short-term momentum burst
        Best 20d rolling return ×0.05, cap 500%     Penalises stale momentum
        Best timeframe return   ×0.10, cap 300%     Primary trend signal
        New 52w highs (7d)      ×3.0 per day        Frequency of new-high prints
        Proximity to 52w high   up to +15 pts       Recency of price strength
        Above SMA50/200         ×0.04 each          Confirms trend structure

        Negative SMA distances are floored to zero — we do not penalise trend weakness
        beyond the existing discount from a lower timeframe_count.
        '''

        tier_bonus   = timeframe_count * 15
        mom_5d       = min(max(ret_5d, 0), 200)       * 0.22
        mom_20d      = min(max(best_20d_return, 0), 500) * 0.05
        mom_tf       = min(max(best_tf_return, 0), 300)  * 0.10
        highs_bonus  = new_highs_7d * 3.0
        # pct_from_52w_high is 0 at the exact high and negative below it;
        # adding 10 gives a max proximity bonus of 15 (at the high) and zero below -10%
        prox_bonus   = max(0.0, 10.0 + pct_from_52w_high) * 1.5
        sma_bonus    = max(0.0, above_sma50) * 0.04 + max(0.0, above_sma200) * 0.04

        return round(tier_bonus + mom_5d + mom_20d + mom_tf + highs_bonus + prox_bonus + sma_bonus, 1)

    ####################################################################################
    # MOMENTUM REPORT SCREENER — EXCEL EXPORT
    ####################################################################################

    def _export_excel(self, tier1: pd.DataFrame, tier2: pd.DataFrame, all_df: pd.DataFrame, output_path: str) -> None:
        '''
        [Function]
        Exports momentum report results to a branded multi-sheet Excel workbook.

        [Parameters]
        - tier1:       DataFrame of Tier 1 (3/3 timeframe) stocks
        - tier2:       DataFrame of Tier 2 (2/3 timeframe) stocks
        - all_df:      DataFrame of all qualifying stocks
        - output_path: Full file path for the .xlsx output
        '''

        # Brand colours
        GRAPE_SODA_FILL  = PatternFill(fill_type='solid', fgColor='8A4F7D')
        GRAPHITE_FILL    = PatternFill(fill_type='solid', fgColor='333232')
        SOFT_LINEN_FILL  = PatternFill(fill_type='solid', fgColor='E6EBE0')
        SUNFLOWER_FILL   = PatternFill(fill_type='solid', fgColor='F5B841')
        WHITE_FONT       = Font(name='Arial', size=10, bold=True, color='FFFFFF')
        HEADER_FONT      = Font(name='Arial', size=10, bold=True, color='FFFFFF')
        BODY_FONT        = Font(name='Arial', size=10, color='04080F')
        DUSK_FONT        = Font(name='Arial', size=10, color='36558F')
        TOMATO_FONT      = Font(name='Arial', size=10, color='BB4430')
        TITLE_FONT       = Font(name='Arial', size=14, bold=True, color='FFFFFF')
        SUBTITLE_FONT    = Font(name='Arial', size=11, bold=True, color='FFFFFF')
        THIN_BORDER      = Border(
            left=Side(style='thin', color='9BC1BC'),
            right=Side(style='thin', color='9BC1BC'),
            top=Side(style='thin', color='9BC1BC'),
            bottom=Side(style='thin', color='9BC1BC')
        )

        # Column definitions: (header_label, data_key, width, number_format)
        COLUMNS = [
            ('Rank',                 None,                6,  '0'),
            ('Ticker',               'ticker',           10,  '@'),
            ('Price',                'price',            10,  '#,##0.00'),
            ('Composite Score',      'composite_score',  16,  '0.0'),
            ('Timeframes',           'timeframes',       18,  '@'),
            ('New Highs (7d)',       'new_highs_7d',     14,  '0'),
            ('Best 20d Ret (%)',     'best_20d_return',  16,  '0.00'),
            ('Best Timeframe',       'best_timeframe',   16,  '@'),
            ('5d Ret (%)',           'ret_5d',           12,  '0.00'),
            ('% From 52w High',      'pct_from_52w_high',16,  '0.00'),
            ('Above SMA50 (%)',      'above_sma50',      16,  '0.00'),
            ('Above SMA200 (%)',     'above_sma200',     16,  '0.00'),
            ('13w Ret (%)',          'ret_13w',          12,  '0.00'),
            ('26w Ret (%)',          'ret_26w',          12,  '0.00'),
            ('52w Ret (%)',          'ret_52w',          12,  '0.00'),
            ('Avg Vol (50d)',        'avg_volume_50d',   14,  '#,##0'),
        ]

        wb = openpyxl.Workbook()
        # Remove default sheet
        wb.remove(wb.active)

        sheets = [
            ('Tier 1 — 3 of 3', tier1),
            ('Tier 2 — 2 of 3', tier2),
            ('All Qualifying',   all_df),
        ]

        for sheet_name, df in sheets:
            ws = wb.create_sheet(title=sheet_name)
            ws.sheet_properties.tabColor = '8A4F7D'

            # ── Title row (row 1) — merged across all columns ─────────────────
            ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(COLUMNS))
            title_cell = ws.cell(row=1, column=1)
            title_cell.value = f'Momentum Report — {sheet_name}'
            title_cell.font = TITLE_FONT
            title_cell.fill = GRAPE_SODA_FILL
            title_cell.alignment = Alignment(horizontal='left', vertical='center')
            ws.row_dimensions[1].height = 30

            # ── Subtitle row (row 2) — date and count ─────────────────────────
            ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(COLUMNS))
            sub_cell = ws.cell(row=2, column=1)
            count = len(df) if df is not None and not df.empty else 0
            sub_cell.value = f'Generated {pd.Timestamp.now().strftime("%Y-%m-%d")}  |  {count} tickers'
            sub_cell.font = SUBTITLE_FONT
            sub_cell.fill = GRAPHITE_FILL
            sub_cell.alignment = Alignment(horizontal='left', vertical='center')
            ws.row_dimensions[2].height = 22

            # ── Header row (row 3) ────────────────────────────────────────────
            for col_idx, (label, _, width, _) in enumerate(COLUMNS, start=1):
                cell = ws.cell(row=3, column=col_idx, value=label)
                cell.font = HEADER_FONT
                cell.fill = GRAPE_SODA_FILL
                cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                cell.border = THIN_BORDER
                ws.column_dimensions[get_column_letter(col_idx)].width = width
            ws.row_dimensions[3].height = 28

            # ── Data rows (row 4+) ────────────────────────────────────────────
            if df is not None and not df.empty:
                for row_idx, (_, row_data) in enumerate(df.iterrows(), start=4):
                    # Alternating row fill
                    row_fill = SOFT_LINEN_FILL if (row_idx % 2 == 0) else None

                    for col_idx, (_, key, _, num_fmt) in enumerate(COLUMNS, start=1):
                        if key is None:
                            # Rank column
                            value = row_idx - 3
                        else:
                            value = row_data.get(key, '')

                        cell = ws.cell(row=row_idx, column=col_idx, value=value)
                        cell.number_format = num_fmt
                        cell.border = THIN_BORDER
                        cell.alignment = Alignment(horizontal='center', vertical='center')

                        # Font colouring
                        if key in ('ret_5d', 'ret_13w', 'ret_26w', 'ret_52w',
                                   'pct_from_52w_high', 'best_20d_return'):
                            if isinstance(value, (int, float)) and value < 0:
                                cell.font = TOMATO_FONT
                            else:
                                cell.font = DUSK_FONT
                        elif key == 'composite_score':
                            cell.font = Font(name='Arial', size=10, bold=True, color='04080F')
                        elif key == 'ticker':
                            cell.font = Font(name='Arial', size=10, bold=True, color='36558F')
                        else:
                            cell.font = BODY_FONT

                        # Row fill
                        if row_fill:
                            cell.fill = row_fill

            # Freeze panes below header
            ws.freeze_panes = 'A4'

            # Auto-filter on header row
            ws.auto_filter.ref = f'A3:{get_column_letter(len(COLUMNS))}{max(4, 3 + count)}'

        wb.save(output_path)
        print(f'Screener (Momentum Report): Excel saved -- {output_path}')

    ####################################################################################
    # MOMENTUM REPORT SCREENER — MAIN RUN
    ####################################################################################

    def run(
        self,
        series_ids:        list,
        min_price:         float = 5.0,
        min_avg_volume:    int   = 100_000,
        volume_avg_period: int   = 50,
        min_timeframes:    int   = 2,
        n_results:         int   = 100
    ) -> dict:
        '''
        [Function]
        Screens series_ids and returns tiered momentum results.

        [Parameters]
        - series_ids:        List of ticker symbols (must have CSVs in input_data_storage)
        - min_price:         Minimum closing price filter — excludes micro/nano caps
            > Default: $5.00
        - min_avg_volume:    Minimum 50-day average volume filter
            > Default: 100,000 shares
        - volume_avg_period: Rolling window for average volume
            > Default: 50 sessions
        - min_timeframes:    Minimum qualifying timeframes to appear in any output
            > Default: 2 (Tier 2 and above)
        - n_results:         Maximum rows saved per output tier (all, tier1, tier2)
            > Default: 100

        [Returns]
        dict with keys:
        - "tier1": pd.DataFrame — 3/3 timeframes, sorted by composite_score desc
        - "tier2": pd.DataFrame — 2/3 timeframes, sorted by composite_score desc
        - "all":   pd.DataFrame — all qualifying tickers, sorted by composite_score desc
        Each DataFrame has None value if no qualifying stocks in that tier.
        '''

        current_date = pd.Timestamp.now().strftime('%Y-%m-%d')
        # Minimum rows needed to compute all metrics (252d window + small buffer)
        min_rows = max(self.TF_WINDOWS.values()) + 15

        results = []

        ################################################################################
        # MOMENTUM REPORT — LOAD & COMPUTE PER TICKER
        ################################################################################

        for i, sid in enumerate(series_ids):

            # Progress every 500 tickers or at the end
            if (i + 1) % 500 == 0 or (i + 1) == len(series_ids):
                print(f'Screener (Momentum Report): {i+1}/{len(series_ids)} processed')

            try:
                df = self.input_storage.load_df(sid)
            except Exception as e:
                print(f'  {sid}: load error — {e}')
                continue

            if df is None or df.empty or len(df) < min_rows:
                continue

            try:

                df = df.sort_index()
                close  = df['close']
                high   = df['high']
                volume = df['volume']

                current_close = close.iloc[-1]

                # PRICE FILTER
                if current_close < min_price:
                    continue

                # VOLUME FILTER — use rolling avg, not single-day volume
                avg_volume = volume.rolling(volume_avg_period, min_periods=1).mean().iloc[-1]
                if avg_volume < min_avg_volume:
                    continue

                # ── 52W HIGH AND PROXIMITY ─────────────────────────────────────────
                # Rolling 252-session max of the intraday high
                high_252 = high.rolling(252, min_periods=1).max()
                high_52w = high_252.iloc[-1]
                pct_from_52w_high = (current_close - high_52w) / high_52w * 100

                # ── NEW 52W HIGHS IN LAST 7 SESSIONS ──────────────────────────────
                # A session counts when today's intraday high exceeds all prior
                # 252-session highs (shift(1) to exclude the day itself)
                prev_max = high.shift(1).rolling(252, min_periods=1).max()
                new_highs_7d = int((high.iloc[-7:] >= prev_max.iloc[-7:]).sum())

                # ── TIMEFRAME RETURNS ──────────────────────────────────────────────
                tf_returns = {}
                for tf, window in self.TF_WINDOWS.items():
                    if len(df) > window + 1:
                        tf_returns[tf] = (current_close / close.iloc[-(window + 1)] - 1) * 100
                    else:
                        tf_returns[tf] = None

                # Qualifying timeframes: positive return
                qualifying = [tf for tf, r in tf_returns.items() if r is not None and r > 0]
                timeframe_count = len(qualifying)

                if timeframe_count < min_timeframes:
                    continue

                # Best timeframe by raw return
                valid_returns = {tf: r for tf, r in tf_returns.items() if r is not None}
                best_tf       = max(valid_returns, key=lambda k: valid_returns[k])
                best_tf_label = f'{best_tf} ({self.TF_WINDOWS[best_tf]}d)'

                # ── 5D RETURN ──────────────────────────────────────────────────────
                ret_5d = (current_close / close.iloc[-6] - 1) * 100 if len(df) >= 6 else 0.0

                # ── BEST ROLLING 20D RETURN (past 252 sessions) ───────────────────
                # Captures the strongest 20-day surge in the past year
                rolling_20d = (close / close.shift(20) - 1) * 100
                best_20d    = rolling_20d.iloc[-252:].max()
                best_20d    = float(best_20d) if not pd.isna(best_20d) else 0.0

                # ── SMA METRICS ────────────────────────────────────────────────────
                sma50  = close.rolling(50,  min_periods=1).mean().iloc[-1]
                sma200 = close.rolling(200, min_periods=1).mean().iloc[-1]
                above_sma50  = (current_close - sma50)  / sma50  * 100
                above_sma200 = (current_close - sma200) / sma200 * 100

                # ── COMPOSITE SCORE ────────────────────────────────────────────────
                composite = self._compute_composite(
                    timeframe_count   = timeframe_count,
                    ret_5d            = ret_5d,
                    best_20d_return   = best_20d,
                    best_tf_return    = valid_returns.get(best_tf, 0.0),
                    new_highs_7d      = new_highs_7d,
                    pct_from_52w_high = pct_from_52w_high,
                    above_sma50       = above_sma50,
                    above_sma200      = above_sma200
                )

                results.append({
                    'ticker':            sid,
                    'price':             round(current_close, 2),
                    'composite_score':   composite,
                    'timeframes':        ' · '.join(qualifying),
                    'timeframe_count':   timeframe_count,
                    'new_highs_7d':      new_highs_7d,
                    'best_20d_return':   round(best_20d, 2),
                    'best_timeframe':    best_tf_label,
                    'ret_5d':            round(ret_5d, 2),
                    'ret_13w':           round(tf_returns.get('13w') or 0.0, 2),
                    'ret_26w':           round(tf_returns.get('26w') or 0.0, 2),
                    'ret_52w':           round(tf_returns.get('52w') or 0.0, 2),
                    'pct_from_52w_high': round(pct_from_52w_high, 2),
                    'above_sma50':       round(above_sma50, 2),
                    'above_sma200':      round(above_sma200, 2),
                    'avg_volume_50d':    int(avg_volume)
                })

            except Exception as e:
                print(f'  {sid}: compute error — {e}')
                continue

        ################################################################################
        # MOMENTUM REPORT — TIER AND SAVE
        ################################################################################

        if not results:
            print('Screener (Momentum Report): No qualifying results')
            return {'tier1': None, 'tier2': None, 'all': None}

        all_df = (
            pd.DataFrame(results)
            .sort_values('composite_score', ascending=False)
            .reset_index(drop=True)
        )

        tier1 = all_df[all_df['timeframe_count'] == 3].head(n_results).reset_index(drop=True)
        tier2 = all_df[all_df['timeframe_count'] == 2].head(n_results).reset_index(drop=True)

        save_map = {
            f'{current_date}_momentum_report_tier1_3of3': tier1,
            f'{current_date}_momentum_report_tier2_2of3': tier2,
            f'{current_date}_momentum_report_all':        all_df.head(n_results)
        }

        for label, df_out in save_map.items():
            if df_out is not None and not df_out.empty:
                self.output_storage.save_df(
                    symbol=label,
                    df=df_out,
                    update_metadata=False
                )
                print(f'Screener (Momentum Report): saved {label} — {len(df_out)} tickers')

        # ── Excel export ──────────────────────────────────────────────────────
        excel_path = os.path.join(
            self.output_storage.base_path,
            f'{current_date}_momentum_report.xlsx'
        )
        self._export_excel(
            tier1=tier1 if not tier1.empty else None,
            tier2=tier2 if not tier2.empty else None,
            all_df=all_df.head(n_results),
            output_path=excel_path
        )

        return {
            'tier1': tier1 if not tier1.empty else None,
            'tier2': tier2 if not tier2.empty else None,
            'all':   all_df.head(n_results)
        }


#######################################################################################
# IV / ATR SCREENER
#######################################################################################

# [DATA QUALITY / MULTI-EXPIRY] Shared by IVAtrScreener and IVHighScreener.
MAX_EXPIRY_DAYS_OUT = 180  # ~6 months — excludes far-dated LEAPS from the median


def _has_live_quote(df: pd.DataFrame) -> bool:
    '''
    [Function]
    Data-quality gate — Yahoo/yfinance intermittently returns a fully zeroed
    options snapshot (bid=ask=open_interest=0) paired with a garbage
    placeholder implied_volatility (observed exact values like 0.00001).
    A contract with bid, ask, AND open_interest all zero has no live market
    behind its IV reading, so that reading is not trustworthy.

    [Parameters]
    - df: pd.DataFrame slice of option rows (one side, one strike)

    [Returns]
    - bool — True if at least one row has a nonzero bid, ask, or open_interest
    '''
    if df.empty:
        return False
    bid = pd.to_numeric(df['bid'], errors='coerce').fillna(0)
    ask = pd.to_numeric(df['ask'], errors='coerce').fillna(0)
    oi  = pd.to_numeric(df['open_interest'], errors='coerce').fillna(0)
    return bool(((bid > 0) | (ask > 0) | (oi > 0)).any())


def _compute_median_future_atm_iv(
    opts_today: pd.DataFrame,
    spot:       float,
    today_ts:   pd.Timestamp,
    max_days_out: int = MAX_EXPIRY_DAYS_OUT
) -> tuple:
    '''
    [Function]
    Computes ATM implied volatility per future expiration (within
    max_days_out days, near-term only — excludes far LEAPS), then returns the
    MEDIAN across those per-expiration ATM IVs. Replaces the older
    nearest-expiry-only ATM IV calc so a screener isn't blind to how IV is
    behaving across the rest of the term structure.

    Each per-expiration ATM IV is itself the mean of the ATM call and ATM put
    IV for that expiry (same convention as before), gated by
    _has_live_quote() — an expiration whose ATM contracts have no live
    bid/ask/open_interest is skipped rather than polluting the median with a
    Yahoo placeholder value.

    [Parameters]
    - opts_today:   Options chain rows for the latest snapshot date (all
                    expirations), as loaded from options_storage
    - spot:         Current spot price, used to find the ATM strike per expiry
    - today_ts:     pd.Timestamp for "now", used to select future expirations
    - max_days_out: Only expirations within this many days are included
                    (default 180 ~ 6 months)

    [Returns]
    - tuple (median_iv: float | None, n_expirations_used: int)
    '''
    expirations = pd.to_datetime(opts_today['expiration'])
    future_mask = (
        (expirations >= today_ts) &
        (expirations <= today_ts + pd.Timedelta(days=max_days_out))
    )
    future_exps = sorted(expirations[future_mask].dt.strftime('%Y-%m-%d').unique())

    if not future_exps:
        return None, 0

    per_exp_ivs = []

    for exp_str in future_exps:
        opts_exp = opts_today[opts_today['expiration'] == exp_str].copy()
        opts_exp['strike'] = pd.to_numeric(opts_exp['strike'], errors='coerce')
        opts_exp = opts_exp.dropna(subset=['strike'])

        if opts_exp.empty:
            continue

        diffs      = (opts_exp['strike'] - spot).abs()
        atm_pos    = diffs.values.argmin()
        atm_strike = float(opts_exp['strike'].iloc[atm_pos])

        atm_calls = opts_exp[
            (opts_exp['strike'] == atm_strike) & (opts_exp['option_type'] == 'call')
        ]
        atm_puts = opts_exp[
            (opts_exp['strike'] == atm_strike) & (opts_exp['option_type'] == 'put')
        ]

        iv_calls = (
            pd.to_numeric(atm_calls['implied_volatility'], errors='coerce').dropna()
            if _has_live_quote(atm_calls) else pd.Series(dtype=float)
        )
        iv_puts = (
            pd.to_numeric(atm_puts['implied_volatility'], errors='coerce').dropna()
            if _has_live_quote(atm_puts) else pd.Series(dtype=float)
        )

        atm_iv_call = float(iv_calls.mean()) if not iv_calls.empty else None
        atm_iv_put  = float(iv_puts.mean())  if not iv_puts.empty  else None

        valid_ivs = [v for v in [atm_iv_call, atm_iv_put] if v is not None and not np.isnan(v)]
        if valid_ivs:
            per_exp_ivs.append(float(np.mean(valid_ivs)))

    if not per_exp_ivs:
        return None, 0

    return float(np.median(per_exp_ivs)), len(per_exp_ivs)


class IVAtrScreener:
    '''
    [Class]
    Implied Volatility + Average True Range (IV/ATR) Screener.

    Identifies options candidates where ATM implied volatility exceeds 100% AND the
    stock is range-bound over the last 15 trading sessions (high-low range ≤ 3× ATR).

    Range-bound condition: the 15-session high-low price range ≤ range_multiplier × ATR (default 3×).
    ATR is computed as the simple mean of True Range over the last 15 sessions.
    TR = max(H-L, |H-PrevC|, |L-PrevC|).

    [Parameters — __init__]
    - input_data_storage:   DataStorage pointing to daily price bar CSVs (source data)
    - options_data_storage: DataStorage pointing to options chain CSVs (A.1. Options)
    - output_data_storage:  DataStorage pointing to IV/ATR screener output folder
    - metadata:             MetadataStorage instance
    '''

    ATR_WINDOW = 15

    def __init__(
        self,
        input_data_storage:   DataStorage,
        options_data_storage: DataStorage,
        output_data_storage:  DataStorage,
        metadata:             MetadataStorage
    ):
        self.input_storage   = input_data_storage
        self.options_storage = options_data_storage
        self.output_storage  = output_data_storage
        self.metadata        = metadata

    ####################################################################################
    # IV/ATR SCREENER — ATR HELPER
    ####################################################################################

    @staticmethod
    def _compute_atr(df: pd.DataFrame, window: int) -> float:
        '''
        [Function]
        Computes the latest rolling ATR (simple mean over window bars).
        Requires at least window + 1 rows so shift(1) produces window valid TR values.

        [Parameters]
        - df:     pd.DataFrame with columns high, low, close (window + 1 rows minimum)
        - window: Rolling period

        [Returns]
        - float ATR value (latest), or None if computation fails
        '''
        high       = df['high']
        low        = df['low']
        prev_close = df['close'].shift(1)

        # TR = max(H-L, |H-PrevC|, |L-PrevC|)
        tr = pd.concat([
            (high - low),
            (high - prev_close).abs(),
            (low  - prev_close).abs()
        ], axis=1).max(axis=1)

        atr = tr.rolling(window=window, min_periods=window).mean().iloc[-1]
        return float(atr) if not pd.isna(atr) else None

    ####################################################################################
    # IV/ATR SCREENER — MAIN RUN
    ####################################################################################

    def iv_atr_screener(
        self,
        series_ids:        list[str],
        iv_threshold:      float = 1.00,
        range_multiplier:  float = 3.0,
        min_price:         float = 5.0,
        min_volume:        int   = 500_000,
        volume_avg_period: int   = 50,
        max_days_stale:    int   = 5
    ) -> dict:
        '''
        [Function]
        IV/ATR Screener — tickers where ATM IV > 100%. ATM IV is the MEDIAN of
        per-expiration ATM IV across all future expirations within
        MAX_EXPIRY_DAYS_OUT days (~6 months; see _compute_median_future_atm_iv) —
        NOT just the single nearest expiration. For each qualifying ticker,
        computes 15-day ATR and the 15-session high-low range, then annotates
        range_atr_ratio and range_bound_3x (True when range ≤ 3×ATR).

        Output is sorted by range_atr_ratio ascending (most range-bound first) so the
        user can see near-range-bound candidates immediately even in trending markets.

        Penny-stock filter: any ticker whose closing price was below min_price at any
        point in the last 15 TRADING sessions is excluded (price_df rows are trading
        days only, so tail(15) = exactly 15 trading days, not calendar days).

        [Parameters]
        - series_ids:        List of tickers with options chain CSVs
        - iv_threshold:      Minimum ATM IV to qualify (default 1.00 = 100%)
        - range_multiplier:  Multiplier used in range_bound flag (default 3.0)
        - min_price:         Minimum price — any close below this in the 15-day
                             lookback disqualifies the ticker (default $5.00)
        - min_volume:        Minimum 50-day average volume
        - volume_avg_period: Rolling window for average volume
        - max_days_stale:    Skip tickers with options data older than this many days

        [Returns]
        dict with key "all": pd.DataFrame sorted by range_atr_ratio ascending.
        None if no qualifying tickers.
        '''

        current_date = pd.Timestamp.now().strftime('%Y-%m-%d')
        today_ts     = pd.Timestamp.now().normalize()
        window       = self.ATR_WINDOW

        # Need window + 1 rows for shift(1) prev_close in ATR computation
        min_rows = window + 1

        results = []

        ################################################################################
        # IV/ATR — LOAD + COMPUTE PER TICKER
        ################################################################################

        for i, sid in enumerate(series_ids):

            if (i + 1) % 200 == 0 or (i + 1) == len(series_ids):
                print(f'Screener (IV/ATR): {i+1}/{len(series_ids)} processed')

            ##########################################################################
            # STEP 1 — LOAD OPTIONS CHAIN (latest snapshot, nearest expiry)
            ##########################################################################

            try:
                opts_df = self.options_storage.load_df(sid)
            except Exception as e:
                print(f'  {sid}: options load error — {e}')
                continue

            if opts_df is None or opts_df.empty:
                continue

            # [STALENESS] Skip tickers with outdated options data
            latest_date = opts_df.index.max()
            if (today_ts - pd.Timestamp(latest_date)).days > max_days_stale:
                continue

            opts_today = opts_df[opts_df.index == latest_date].copy()

            if opts_today.empty:
                continue

            ##########################################################################
            # STEP 2 — LOAD PRICE BARS (spot price, volume, ATR)
            ##########################################################################

            try:
                price_df = self.input_storage.load_df(sid)
            except Exception as e:
                print(f'  {sid}: price load error — {e}')
                continue

            if price_df is None or price_df.empty or len(price_df) < min_rows:
                continue

            price_df = price_df.sort_index()
            spot = price_df['close'].iloc[-1]

            # [PENNY STOCK FILTER] price_df rows are trading days only, so
            # tail(window) = last 15 TRADING sessions (not calendar days).
            # Exclude any ticker whose close was below min_price on any of those days.
            price_window_15d = price_df.tail(window)
            if price_window_15d['close'].min() < min_price:
                continue

            # [VOLUME FILTER]
            avg_volume = price_df['volume'].rolling(volume_avg_period, min_periods=1).mean().iloc[-1]
            if avg_volume < min_volume:
                continue

            ##########################################################################
            # STEP 3 — MEDIAN ATM IV ACROSS FUTURE EXPIRATIONS
            ##########################################################################

            try:
                atm_iv_avg, n_expirations = _compute_median_future_atm_iv(
                    opts_today=opts_today,
                    spot=spot,
                    today_ts=today_ts
                )

                if atm_iv_avg is None:
                    continue

            except Exception as e:
                print(f'  {sid}: ATM IV error — {e}')
                continue

            # [IV GATE] Hard gate — must exceed threshold to proceed
            if atm_iv_avg < iv_threshold:
                continue

            ##########################################################################
            # STEP 4 — COMPUTE 15-DAY ATR AND RANGE-BOUND SIGNAL
            ##########################################################################

            try:
                # [ATR] Use window + 1 rows so shift(1) produces window valid TR values.
                # price_df rows are trading days only — tail(window+1) = last 16 trading days.
                atr = self._compute_atr(price_df.tail(window + 1), window)

                if atr is None or atr <= 0:
                    continue

                # [RANGE] 15 TRADING-session high and low (reuse price_window_15d from
                # the penny-stock filter above — already price_df.tail(window))
                high_15d = float(price_window_15d['high'].max())
                low_15d  = float(price_window_15d['low'].min())
                rng_15d  = high_15d - low_15d

                # [RANGE-BOUND] Annotated but not used as a hard gate; sorting by ratio
                # puts the most range-bound tickers at the top of the output
                rng_atr_ratio = round(rng_15d / atr, 2)
                is_range_bound = rng_15d <= (range_multiplier * atr)

                results.append({
                    'ticker':            sid,
                    'price':             round(spot, 2),
                    'iv':                round(atm_iv_avg * 100, 2),
                    'expirations_used':  n_expirations,
                    'high_15d':          round(high_15d, 2),
                    'low_15d':           round(low_15d, 2),
                    'atr_15d':           round(atr, 4),
                    'atr_15d_3x':        round(atr * range_multiplier, 4),
                    'range_atr_ratio':   rng_atr_ratio,
                    'range_bound_3x':    is_range_bound,
                    'avg_volume':        int(avg_volume) if not np.isnan(avg_volume) else 0
                })

            except Exception as e:
                print(f'  {sid}: ATR/range compute error — {e}')
                continue

        ################################################################################
        # IV/ATR — SAVE AND RETURN
        ################################################################################

        if not results:
            print('Screener (IV/ATR): No qualifying results')
            return {'all': None}

        all_df = (
            pd.DataFrame(results)
            .sort_values('range_atr_ratio', ascending=True)
            .reset_index(drop=True)
        )

        self.output_storage.save_df(
            symbol=f'{current_date}_iv_atr_screener',
            df=all_df,
            update_metadata=False
        )
        print(f'Screener (IV/ATR): saved {current_date}_iv_atr_screener — {len(all_df)} tickers')

        return {'all': all_df}


#######################################################################################
# IV HIGH SCREENER
#######################################################################################

class IVHighScreener:
    '''
    [Class]
    Implied Volatility High Screener.

    Screens all tickers with options chain data for ATM implied volatility above
    iv_threshold (caller-supplied — see a0_screener.py for the value actually run),
    with no additional range-bound condition.

    [Parameters — __init__]
    - input_data_storage:   DataStorage pointing to daily price bar CSVs
    - options_data_storage: DataStorage pointing to options chain CSVs (A.1. Options)
    - output_data_storage:  DataStorage pointing to IV High screener output folder
    - metadata:             MetadataStorage instance
    '''

    def __init__(
        self,
        input_data_storage:   DataStorage,
        options_data_storage: DataStorage,
        output_data_storage:  DataStorage,
        metadata:             MetadataStorage
    ):
        self.input_storage   = input_data_storage
        self.options_storage = options_data_storage
        self.output_storage  = output_data_storage
        self.metadata        = metadata

    ####################################################################################
    # IV HIGH SCREENER — MAIN RUN
    ####################################################################################

    def iv_high_screener(
        self,
        series_ids:        list[str],
        iv_threshold:      float = 1.00,
        min_price:         float = 5.0,
        min_volume:        int   = 500_000,
        volume_avg_period: int   = 50,
        max_days_stale:    int   = 5,
        lookback_days:     int   = 15
    ) -> dict:
        '''
        [Function]
        IV High Screener — all tickers where ATM IV > 100% on the most recent
        options snapshot, sorted by IV descending. ATM IV is the MEDIAN of
        per-expiration ATM IV across all future expirations within
        MAX_EXPIRY_DAYS_OUT days (~6 months; see _compute_median_future_atm_iv) —
        NOT just the single nearest expiration. nearest_expiry/days_to_expiry are
        still reported as informational columns (term-structure reference point).

        Penny-stock filter: any ticker whose closing price was below min_price at any
        point in the last lookback_days TRADING sessions is excluded (price_df rows
        are trading days only, so tail(lookback_days) = exactly 15 trading days).

        [Parameters]
        - series_ids:        List of tickers with options chain CSVs
        - iv_threshold:      Minimum ATM IV to qualify (default 1.00 = 100%)
        - min_price:         Minimum price — any close below this in the lookback
                             window disqualifies the ticker (default $5.00)
        - min_volume:        Minimum 50-day average volume
        - volume_avg_period: Rolling window for average volume
        - max_days_stale:    Skip tickers with options data older than this many days
        - lookback_days:     Trading-day lookback for the penny-stock filter (default 15)

        [Returns]
        dict with key "all": pd.DataFrame sorted by iv_pct descending, or None.
        '''

        current_date = pd.Timestamp.now().strftime('%Y-%m-%d')
        today_ts     = pd.Timestamp.now().normalize()

        results = []

        for i, sid in enumerate(series_ids):

            if (i + 1) % 200 == 0 or (i + 1) == len(series_ids):
                print(f'Screener (IV High): {i+1}/{len(series_ids)} processed')

            ##########################################################################
            # STEP 1 — LOAD OPTIONS CHAIN
            ##########################################################################

            try:
                opts_df = self.options_storage.load_df(sid)
            except Exception as e:
                print(f'  {sid}: options load error — {e}')
                continue

            if opts_df is None or opts_df.empty:
                continue

            latest_date = opts_df.index.max()
            if (today_ts - pd.Timestamp(latest_date)).days > max_days_stale:
                continue

            opts_today = opts_df[opts_df.index == latest_date].copy()
            if opts_today.empty:
                continue

            # [EXPIRY] Nearest future expiration
            try:
                expirations = pd.to_datetime(opts_today['expiration'])
                future_exps = expirations[expirations >= today_ts]
                if future_exps.empty:
                    continue
                nearest_exp     = future_exps.min()
                nearest_exp_str = nearest_exp.strftime('%Y-%m-%d')
                days_to_expiry  = (nearest_exp - today_ts).days
            except Exception:
                continue

            ##########################################################################
            # STEP 2 — LOAD PRICE BARS
            ##########################################################################

            try:
                price_df = self.input_storage.load_df(sid)
            except Exception as e:
                print(f'  {sid}: price load error — {e}')
                continue

            if price_df is None or price_df.empty:
                continue

            price_df = price_df.sort_index()
            spot = price_df['close'].iloc[-1]

            # [PENNY STOCK FILTER] price_df rows are trading days only, so
            # tail(lookback_days) = last 15 TRADING sessions (not calendar days).
            # Exclude any ticker whose close was below min_price on any of those days.
            if price_df.tail(lookback_days)['close'].min() < min_price:
                continue

            avg_volume = price_df['volume'].rolling(volume_avg_period, min_periods=1).mean().iloc[-1]
            if avg_volume < min_volume:
                continue

            ##########################################################################
            # STEP 3 — MEDIAN ATM IV ACROSS FUTURE EXPIRATIONS
            ##########################################################################

            try:
                atm_iv_avg, n_expirations = _compute_median_future_atm_iv(
                    opts_today=opts_today,
                    spot=spot,
                    today_ts=today_ts
                )

                if atm_iv_avg is None:
                    continue

            except Exception as e:
                print(f'  {sid}: ATM IV error — {e}')
                continue

            if atm_iv_avg < iv_threshold:
                continue

            results.append({
                'ticker':           sid,
                'price':            round(spot, 2),
                'iv_pct':           round(atm_iv_avg * 100, 2),
                'expirations_used': n_expirations,
                'nearest_expiry':   nearest_exp_str,
                'days_to_expiry':   days_to_expiry,
                'avg_volume':       int(avg_volume) if not np.isnan(avg_volume) else 0
            })

        ##############################################################################
        # IV HIGH — SAVE AND RETURN
        ##############################################################################

        if not results:
            print('Screener (IV High): No qualifying results')
            return {'all': None}

        all_df = (
            pd.DataFrame(results)
            .sort_values('iv_pct', ascending=False)
            .reset_index(drop=True)
        )

        self.output_storage.save_df(
            symbol=f'{current_date}_iv_high_screener',
            df=all_df,
            update_metadata=False
        )
        print(f'Screener (IV High): saved {current_date}_iv_high_screener — {len(all_df)} tickers')

        return {'all': all_df}
