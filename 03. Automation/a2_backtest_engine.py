import pandas as pd
import datetime as dt

'''
[Purpose]
The purpose of this file is to provide the backbone of the Backtest engine deployed in
the a10_backtest_research.py file, where the following classes perform the following:

- Trade: Performs a buy or sell trade and writes to the Portfolio and Position
- Portfolio: Collects trades as a ledger of point-in-time performance
- Position: Tracks the existing positional values for a symbol
- OrderIntent: Generates an intended order placement for the Trade class
- ExecutionModel: Determines which type of trade to be performed
    > OPEN: Execute a trade at the next Open bar
    > CLOSE: Execute a trade at the next Close bar
    > MID: Execute a trade at the mid price of the next bar
- Backtest: Collects buy and sell signals from strategies to generate trades
'''

#######################################################################################
#BACKTEST - TRADES
#######################################################################################

class Trade:
    '''
    [Class]
    Trade Object for Placing Backtest Trades

    [Description]
    Represents a single trade executed in a backtest environment.
    '''

    def __init__(
        self,
        symbol: str,
        quantity: int,
        price: float,
        timestamp: dt,
        commission: float = 0.0
    ):
        self.symbol = symbol
        self.quantity = quantity
        self.price = price
        self.timestamp = timestamp
        self.commission = commission
    
    #TRADES - PRINTS DETAILS OF TRADE
    def __repr__(self):
        return(
            f'Fill(symbol={self.symbol}, '
            f'quantity={self.quantity}, '
            f'price={self.price}, '
            f'timestamp={self.timestamp}, '
            f'commission={self.commission})'
        )
    
    #TRADES - SERIALIZATION TO DICTIONARY
    def to_dict(
        self,
        cash_after=None,
        equity=None,
        unrealized_pnl=None,
        realized_pnl=None
    ):
        return {
            'timestamp': self.timestamp,
            'symbol': self.symbol,
            'quantity': self.quantity,
            'side': 'BUY' if self.quantity > 0 else 'SELL',
            'price': self.price,
            'commission': self.commission,
            'cash_after': cash_after,
            'equity': equity,
            'realized_pnl': realized_pnl,
            'unrealized_pnl': unrealized_pnl
        }

#######################################################################################
#BACKTEST - PORTFOLIO
#######################################################################################

class Portfolio: 
    '''
    [Class]
    Portfolio Object for Backtest Portfolio Tracking

    [Description]
    Manages portfolio state including cash, positions, and trade history
    '''

    def __init__(
        self, 
        initial_capital: float
    ):
    
        self.initial_capital = initial_capital
        self.cash = initial_capital
        self.positions = {}

        #PORTFOLIO - TRADE OBJECTS
        self.trades = []

        #PORTFOLIO - TRADE LEDGER DICTIONARY
        self.trade_ledger = []

    #PORTFOLIO - CALCULATES TOTAL EQUITY
    def equity(
        self, 
        market_prices
    ):
        '''
        [Function]
        Computes Total Equity in Portfolio

        [Parameters]
        - market_prices: Market Prices of ALL Symbols in Time
        '''

        equity = self.cash
        for symbol, position in self.positions.items():
            price = market_prices.get(symbol)
            if price is not None:
                equity += position.market_value(price)
        
        return equity

    #PORTFOLIO - PROCESSES TRADE IN LEDGER
    def process_trade(
        self, 
        trade: Trade,
        market_prices: dict
    ):
        '''
        [Function]
        Processes Trade in Trade Ledger

        [Parameters]
        - market_prices: Market Prices of ALL Symbols in Time
        '''

        if trade.symbol not in self.positions:
            self.positions[trade.symbol] = Position(trade.symbol)

        position = self.positions[trade.symbol]
        prev_realized = position.realized_pnl

        #PORTFOLIO - UPDATE CASH
        self.cash -= (trade.quantity * trade.price)
        self.cash -= trade.commission

        #PORTFOLIO - UPDATE POSITION
        position.apply_trade(trade)

        #PORTFOLIO - REALIZED PNL DELTA
        realized_delta = position.realized_pnl - prev_realized

        #PORTFOLIO - RECORD TRADE
        self.trades.append(trade)

        #PORTFOLIO - COMPUTE TOTAL EQUITY
        equity_after = self.equity(
            market_prices
        )

        #PORTFOLIO - COMPUTE TOTAL UNREALIZED PNL
        unrealized_pnl_after = self.total_unrealized_pnl(market_prices)

        #PORTFOLIO - STORE LEDGER ROW
        self.trade_ledger.append(
            trade.to_dict(
                cash_after=self.cash,
                realized_pnl=realized_delta,
                unrealized_pnl=unrealized_pnl_after,
                equity=equity_after
            )
        )
    
    #PORTFOLIO - TOTAL REALIZED PNL
    def total_realized_pnl(self) -> float:
        '''
        [Function]
        Calculates Total Realized PnL of Portfolio
        '''

        return sum(p.realized_pnl for p in self.positions.values())
    
    #PORTFOLIO - TOTAL UNREALIZED PNL
    def total_unrealized_pnl(self, market_prices: dict) -> float:
        '''
        [Function]
        Calculates Total Unrealized PnL of Portfolio
        '''

        unrealized_pnl = 0.0

        for symbol, position in self.positions.items():
            price = market_prices.get(symbol)
            if price is not None:
                unrealized_pnl += position.unrealized_pnl(price)
        
        return unrealized_pnl
    
    #PORTFOLIO - TRADE LEDGER DATAFRAME
    def trade_ledger_df(self) -> pd.DataFrame:
        '''
        [Function]
        Converts Trade Ledger to Pandas DataFrame
        '''

        return pd.DataFrame(self.trade_ledger)

#######################################################################################
#BACKTEST - POSITIONS
#######################################################################################

class Position:
    '''
    [Class]
    Position Object for Backtest Position Tracking

    [Description]
    Manages position state including quantity, average cost, and PnL
    '''

    def __init__(
        self,
        symbol: str
    ):
        self.symbol = symbol
        self.quantity = 0
        self.average_cost = 0.0
        self.realized_pnl = 0.0
    
    #POSITION - COMPUTES MARKET VALUE
    def market_value(self, market_price: float) -> float:
        return self.quantity * market_price
    
    #POSITION - COMPUTES UNREALIZED PNL
    def unrealized_pnl(self, market_price: float) -> float:
        return (market_price - self.average_cost) * self.quantity
    
    #POSITION - APPLY TRADE
    def apply_trade(self, trade: Trade):
        trade_qty = trade.quantity
        trade_price = trade.price

        #POSITION - CASE 1 - OPEN NEW POSITION
        if self.quantity == 0:
            self.quantity = trade_qty
            self.average_cost = trade_price
            return
        
        #POSITION - CASE 1A - ADD TO POSITION
        if self.quantity * trade_qty > 0:
            total_qty = self.quantity + trade_qty
            self.average_cost = (
                (self.average_cost * abs(self.quantity) +
                 trade_price * abs(trade_qty)) / abs(total_qty)
            )
            self.quantity = total_qty
            return
        
        #POSITION - CASE 1B - CLOSING OR FLIPPING POSITION
        closing_qty = min(abs(self.quantity), abs(trade_qty))
        pnl = closing_qty * (trade_price - self.average_cost) * (
            1 if self.quantity > 0 else -1
        )

        self.realized_pnl += pnl
        self.quantity += trade_qty

        #POSITION - CASE 2 - IF FULLY CLOSED, RESET COST
        if self.quantity == 0:
            self.average_cost = 0.0
        else:
            #POSITION - CASE 2A - FLIPPED DIRECTION
            self.average_cost = trade_price
        
    
    #POSITION - PRINTS DETAILS OF POSITION
    def __repr__(self):
        return(
            f'Position(symbol={self.symbol}, '
            f'quantity={self.quantity}, '
            f'average_cost={self.average_cost}, '
            f'realized_pnl={self.realized_pnl})'
        )

#######################################################################################
#BACKTEST - ORDER INTENT
#######################################################################################

class OrderIntent:
    '''
    [Class]
    Order Intent Object

    [Description]
    Represent's a strategy's intent to place an order without embedding
    execution price logic
    '''

    def __init__(
        self,
        symbol: str,
        side: str,
        quantity: int,
        execution: str = "CLOSE"
    ):
        self.symbol = symbol
        self.side = side.upper()
        self.quantity = int(quantity)
        self.execution = execution.upper()
        self._validate()

    def _validate(self):
        if self.side not in ('BUY', 'SELL'):
            raise ValueError(f'Invalid Side: {self.side}')
        
        if self.quantity <= 0:
            raise ValueError('Quantity must be positive')
        
        if self.execution not in ('OPEN', 'CLOSE', 'MID'):
            raise ValueError(f'Invalid execution type: {self.execution}')
        
    def signed_qty(self) -> int:
        '''
        [Function]
        returns signed quantity for portfolio accounting
        '''

        return self.quantity if self.side == 'BUY' else -self.quantity

#######################################################################################
#BACKTEST - EXECUTION MODEL
#######################################################################################

class ExecutionModel:
    '''
    [Class]
    Execution Model

    [Description]
    Determines execution price based on bar data and execution rules
    '''

    def __init__(self):
        pass

    def resolve_price(
        self,
        bar,
        execution_type: str
    ) -> float:
        
        execution_type = execution_type.upper()

        if execution_type == 'OPEN':
            return float(bar['open'])
        
        elif execution_type == 'CLOSE':
            return float(bar['close'])
        
        elif execution_type == 'MID':
            return float((bar['high'] + bar['low']) / 2)

#######################################################################################
#BACKTEST - BACKTEST LAYER
#######################################################################################

class Backtest:
    '''
    [Class]
    Backtest Engine for Running Trading Strategy Backtests

    [Description]
    Executes a trading strategy over historical price data
    '''

    def __init__(
        self,
        portfolio: Portfolio,
        strategy,
        price_data,
        ext_data,
        commission: float = 1.0
    ):
        
        self.portfolio = portfolio
        self.strategy = strategy
        self.price_data = price_data
        self.ext_data = ext_data
        self.commission = commission

        #BACKTEST - EXECUTION MODEL
        self.execution_model = ExecutionModel()
        
        #BACKTEST - TRACKING EQUITY CURVES
        self.equity_curve = []

        #BACKTEST - TRACKING EQUITY CURVES PER SYMBOL
        self.symbol_equity_curves = {
            symbol: [] for symbol in price_data.keys()
        }

        #BACKTEST - UNIFIED TIME INDEX
        self.timestamps = sorted(
            set().union(*[df.index for df in price_data.values()])
        )
    
    #BACKTEST - RUN BACKTEST ENGINE
    def run(self):
        for ts in self.timestamps:

            #BACKTEST ENGINE - PRICES FOR ALL SYMBOLS AT TIMESTAMP
            market_prices = {}

            #BACKTEST ENGINE - GENERATE TRADES
            for symbol, df in self.price_data.items():
                if ts not in df.index:
                    continue

                bar = df.loc[ts]

                #BACKTEST ENGINE - MARK PRICE (VALUATION)
                close_price = float(bar['close'])
                market_prices[symbol] = close_price

                #BACKTEST ENGINE - STRATEGY INPUTS
                history = df.loc[:ts].iloc[:-1]
                if len(history) < self.strategy.window:
                    continue

                intent = self.strategy.signal(
                    symbol=symbol, 
                    bar=bar, 
                    history=history, 
                    ext_data=self.ext_data,
                    portfolio=self.portfolio
                )

                if intent is None:
                    continue

                #BACKTEST ENGINE - EXECUTION PRICE
                execution_price = self.execution_model.resolve_price(
                    bar=bar,
                    execution_type = intent.execution
                )

                try:
                    trade = Trade(
                        symbol=intent.symbol,
                        quantity=intent.signed_qty(),
                        price=execution_price,
                        timestamp=dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc),
                        commission=self.commission
                    )
                
                except TypeError:
                    trade = Trade(
                        symbol=intent.symbol,
                        quantity=intent.signed_qty(),
                        price=execution_price,
                        timestamp=ts,
                        commission=self.commission
                    )                    

                self.portfolio.process_trade(trade, market_prices)

            #BACKTEST ENGINE - APPEND EQUITY CURVE VALUES
            equity = self.portfolio.equity(market_prices)

            try:
                self.equity_curve.append({
                    'date': dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc), 
                    'equity': equity})
            
            except TypeError:
                self.equity_curve.append({
                    'date': ts, 
                    'equity': equity})                

            #BACKTEST ENGINE - PRINT TRACKING OF TIMESTAMP
            print(f'Timestamp: {ts} Complete')

    #BACKTEST - EQUITY CURVE DATAFRAME - ALL
    def equity_curve_df(self):
        '''
        [Function]
        Calculates Equity Curve of All Symbols

        [Returns]
        Pandas DataFrame with Equity Curve
        '''

        return pd.DataFrame(
            self.equity_curve
        ).set_index('date')
    
    #BACKTEST - EQUITY CURVE DATAFRAME - SINGLE
    def symbol_equity_curve_df(self, symbol):
        '''
        [Function]
        Calculates Equity Curve of Symbol

        [Parameters]
        - symbol: Symbol selected

        [Returns]
        Pandas DataFrame with Equity Curve
        '''

        return pd.DataFrame(self.symbol_equity_curves[symbol])

