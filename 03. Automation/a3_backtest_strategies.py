import pandas as pd
from a2_backtest_engine import OrderIntent

'''
[Purpose]
The purpose of this file is to provide the strategies that produce buy or sell signals
which are then routed through to the Backtest engine in a2_backtest_engine.py
'''

#######################################################################################
#STRATEGY 0 - BASIC STRATEGY
#######################################################################################

class BasicStrategy:
    '''
    [Class]
    Basic Trading Strategy

    [Description]
    Testing logic of backtest trading system by generating buy/sell
    signals for a Mean Reversion strategy. The strategy will go:
    - LONG when a stock falls below its 3-Day Moving Average
        > LONG TAKE PROFIT when the stock reverts back to the average
        > LONG TAKE LOSS when the stock falls by >= threshold
    - SHORT when a stock rises above its 3-Day Moving Average
        > SHORT TAKE PROFIT when the stock reverts back to the average
        > SHORT TAKE LOSS when the stock rises by >= threshold
    '''

    def __init__(
        self,
        window: float = 3,
        threshold: float = 0.05
    ):
        self.window = window
        self.threshold = threshold

    def signal(
        self,
        symbol, 
        bar,
        history,
        portfolio,
        ext_data=None
    ):
        
        if len(history) < self.window:
            return None
        
        #BASIC STRATEGY - PRICES
        close_prices = history['close'].values[-self.window:]        

        rolling_mean = pd.Series(close_prices).rolling(
            self.window,
            min_periods=1
        ).mean().iloc[-1]

        current_close = bar['close']

        #BASIC STRATEGY - GET CURRENT POSITION
        position = portfolio.positions.get(symbol)

        current_position = position.quantity if position else 0 
        average_cost = position.average_cost if position else 0.0 
        long_stop = average_cost * (1 - self.threshold)
        short_stop = average_cost * (1 + self.threshold)

        #################################################################
        #BASIC STRATEGY - LONG ENTRY
        #################################################################
        if (
            current_position == 0 and
            current_close < rolling_mean
        ):
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=100,
                execution='CLOSE'
            )
        
        #################################################################
        #BASIC STRATEGY - LONG EXIT - TAKE PROFIT
        #################################################################
        if (
            current_position > 0 and
            current_close >= max(rolling_mean, average_cost)
        ):
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=abs(current_position),
                execution='CLOSE'
            )          
        
        #################################################################
        #BASIC STRATEGY - LONG EXIT - TAKE LOSS
        #################################################################
        if (
            current_position > 0 and
            current_close <= long_stop
        ):
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=abs(current_position),
                execution='CLOSE'
            )   
        
        #################################################################
        #BASIC STRATEGY - SHORT ENTRY
        #################################################################
        if (
            current_position == 0 and
            current_close > rolling_mean
        ):
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=100,
                execution='CLOSE'
            )
        
        #################################################################
        #BASIC STRATEGY - SHORT EXIT - TAKE PROFIT
        #################################################################
        if (
            current_position < 0 and
            current_close <= min(rolling_mean, average_cost)
        ):
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=abs(current_position),
                execution='CLOSE'
            )
        
        #################################################################
        #BASIC STRATEGY - SHORT EXIT - TAKE LOSS
        #################################################################       
        if (
            current_position < 0 and
            current_close >= short_stop
        ):
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        return None        

#######################################################################################
#STRATEGY 1 - BOLLINGER BANDS STRATEGY
#######################################################################################

class BollingerStrategy:
    '''
    [Class]
    Bollinger Bands Trading Strategy

    [Description]
    Implements Bollinger Bands strategy for generating buy/sell signals
    Buys when the Bollinger Bands dip below the lower band and sells
    when the Bollinger Bands rise above the upper band. Assumes a mean
    reverting behavior. The strategy will go:
    - LONG when a stock falls below the Bollinger Bands
        > LONG TAKE PROFIT when the stock reverts back to the moving average
        > LONG TAKE LOSS when the stock falls by >= threshold
    - SHORT when a stock rises above the Bollinger Bands
        > SHORT TAKE PROFIT when the stock reverts back to the moving average
        > SHORT TAKE LOSS when the stock rises by >= threshold
    '''

    def __init__(
        self,
        window = 14,
        band_multiplier = 1.5,
        threshold: float = 0.05
    ):
        
        self.window = window
        self.band_multiplier = band_multiplier
        self.threshold = threshold

    #STRATEGY - INDICATORS
    def indicators(self, prices):
        series = pd.Series(prices)
        return series.mean(), series.std()
    
    #STRATEGY - RULES BASED TRADING SIGNALS
    def signal(
        self, 
        symbol,
        bar,
        history,
        portfolio,
        ext_data=None
    ):
        if len(history) < self.window:
            return None
        
        #STRATEGY - COLLECT COLUMNS REQUIRED FOR CALCULATIONS
        closes = history['close'].values[-self.window:]
        sma, std = self.indicators(closes)
        current_price = bar['close']

        upper = sma + self.band_multiplier * std
        lower = sma - self.band_multiplier * std

        #STRATEGY - GET CURRENT POSITION
        position = portfolio.positions.get(symbol)
        current_position = position.quantity if position else 0

        average_cost = position.average_cost if position else 0.0 
        long_stop = average_cost * (1 - self.threshold)
        short_stop = average_cost * (1 + self.threshold)

        #################################################################
        #LONG ENTRY
        #################################################################
        if current_position == 0 and current_price < lower:
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=100,
                execution='CLOSE'
            )
        
        #################################################################
        #LONG EXIT - TAKE PROFIT
        #################################################################   
        if current_position > 0 and current_price <= sma:
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        #################################################################
        #LONG EXIT - TAKE LOSS
        #################################################################   
        if current_position > 0 and current_price <= long_stop:
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        #################################################################
        #SHORT ENTRY
        #################################################################
        if current_position == 0 and current_price > upper:
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=100,
                execution='CLOSE'
            )
        
        #################################################################
        #SHORT EXIT - TAKE PROFIT
        #################################################################
        if current_position < 0 and current_price >= sma:
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        #################################################################
        #SHORT EXIT - TAKE LOSS
        #################################################################
        if current_position < 0 and current_price >= short_stop:
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        return None

#######################################################################################
#STRATEGY 2 - MOMENTUM (52-WEEK HIGH LIST)
#######################################################################################

class MomentumStrategy:
    '''
    [Class]
    Momentum Strategy Using the 52-Week High List
    
    [Description]
    Implements a Momentum strategy for generating buy/sell signals
    Buys when the a stock rises above its 52-Week High and Sells when the 
    stock falls below its 52-Week Low. The strategy will go:
    - LONG when a stock rises above its 52-Week High
        > LONG TAKE PROFIT when the stock rises by std above moving average
        > LONG TAKE LOSS when the stock falls by >= threshold
    - SHORT when a stock falls below its 52-Week Low
        > SHORT TAKE PROFIT when the stock falls by std below moving average
        > SHORT TAKE LOSS when the stock rises by >= threshold   

    [Parameters]
    - window: Lookback Window for the Trade
    - skip_recent_days: Skips # of Days for RSI Calculation
    - soft_breakout_pct: Within 0.5% of 52-Week High = Breakout
    - volume_threshold: Volume Ratio Threshold
    - proximity_threshold: Within 5% of 52-Week High = Near Breakout
    - exit_std: Take Profit rule of Higher than threshold std
    - threshold: Take Loss rule of lower than threshold of average cost 
    '''
    def __init__(
        self,
        window: int = 252,
        skip_recent_days: int = 30,
        soft_breakout_pct: float = 0.005,
        volume_threshold: float = 1.2,
        proximity_threshold: float = 0.5,
        exit_std: float = 1.5,
        threshold: float = 0.05
    ):

        self.window = window
        self.skip_recent_days = skip_recent_days
        self.soft_breakout_pct = soft_breakout_pct
        self.volume_threshold = volume_threshold
        self.proximity_threshold = proximity_threshold
        self.exit_std = exit_std
    
    #STRATEGY - RULES BASED TRADING SIGNALS
    def signal(
        self, 
        symbol,
        bar,
        history,
        portfolio,
        ext_data=None
    ):
        
        if len(history) < self.window:
            return None
        
        #STRATEGY - COLLECT COLUMNS REQUIRED FOR CALCULATIONS
        #MOMENTUM - PRICE AND VOLUME
        high_prices = history['high'].values[-self.window:]
        low_prices = history['low'].values[-self.window:]
        close_prices = history['close'].values[-self.window:]

        #MOMENTUM - ROLLING HIGH / LOW / MEAN / STD
        rolling_high = pd.Series(high_prices).rolling(
            self.window, 
            min_periods=1
        ).max().iloc[-1]

        rolling_low = pd.Series(low_prices).rolling(
            self.window,
            min_periods=1
        ).min().iloc[-1]

        rolling_mean = pd.Series(close_prices).rolling(
            self.window,
            min_periods=1
        ).mean().iloc[-1]

        rolling_std = pd.Series(close_prices).rolling(
            self.window,
            min_periods=1
        ).std().iloc[-1]

        #MOMENTUM - CURRENT DATA
        current_close = bar['close']
        current_volume = bar['volume']
        avg_volume_50 = history['volume'].rolling(50).mean().iloc[-1]

        #MOMENTUM - VOLUME RATIO
        volume_ratio = current_volume / avg_volume_50

        #MOMENTUM - PROXIMITY TO HIGH/LOW
        proximity_high = (rolling_high - current_close) / rolling_high
        proximity_low = (current_close - rolling_low) / rolling_low

        #MOMENTUM - GET CURRENT POSITION
        position = portfolio.positions.get(symbol)
        current_position = position.quantity if position else 0

        average_cost = position.average_cost if position else 0.0 
        long_stop = average_cost * (1 - self.threshold)
        short_stop = average_cost * (1 + self.threshold)

        #################################################################
        #MOMENTUM - LONG ENTRY
        #################################################################
        if (
            current_position == 0 and 
            proximity_high <= self.soft_breakout_pct and
            volume_ratio > self.volume_threshold
        ):
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=100,
                execution='CLOSE'
            )
        
        #################################################################
        #MOMENTUM - LONG EXIT - TAKE PROFIT
        #################################################################
        long_exit_price = rolling_mean - self.exit_std * rolling_std

        if (
            current_position > 0 and
            current_close <= long_exit_price
        ):
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        #################################################################
        #MOMENTUM - LONG EXIT - TAKE LOSS
        #################################################################
        if (
            current_position > 0 and
            current_close <= long_stop
        ):
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        #################################################################
        #MOMENTUM - SHORT ENTRY
        #################################################################
        if (
            current_position == 0 and
            proximity_low <= self.soft_breakout_pct and
            volume_ratio > self.volume_threshold
        ):
            return OrderIntent(
                symbol=symbol,
                side='SELL',
                quantity=100,
                execution='CLOSE'
            )

        #################################################################
        #MOMENTUM - SHORT EXIT - TAKE PROFIT
        #################################################################
        short_exit_price = rolling_mean + self.exit_std * rolling_std

        if (
            current_position < 0 and
            current_close >= short_exit_price
        ):
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        #################################################################
        #MOMENTUM - SHORT EXIT - TAKE PROFIT
        #################################################################
        if (
            current_position < 0 and
            current_close >= short_stop
        ):
            return OrderIntent(
                symbol=symbol,
                side='BUY',
                quantity=abs(current_position),
                execution='CLOSE'
            )

        return None
    
