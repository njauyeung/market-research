import pandas as pd
import numpy as np

#######################################################################################
#BACKTEST - PERFORMANCE ANALYSIS
#######################################################################################

class PerformanceAnalyzer:
    '''
    [Class]
    Performance Analyzer for Backtest Results

    [Description]
    Analyzes and computes performance metrics from backtest results
    '''

    def __init__(
        self,
        equity_curve: list
    ):
        
        self.df = pd.DataFrame(
            equity_curve,
            columns=['date', 'equity']
        ).set_index('date')

    #PERFORMANCE ANALYZER - RETURNS CALCULATION
    def returns(self):
        return self.df['equity'].pct_change().dropna()
    
    #PERFORMANCE ANALYZER - SHARPE RATIO
    def sharpe_ratio(
        self, 
        periods_per_year: int = 252,
        risk_free_rate: float = 0.0
    ):
        '''
        [Function]
        Calculates the Sharpe Ratio for a given portfolio in the Backtest
        
        [Parameters]
        - self: Initialized argument of the class for self
        - risk_free_rate: Risk Free Rate assumption
        - periods_per_year: Periods in a Given Year (Daily)
        
        [Returns]
        sharpe: Sharpe Ratio calculation
        '''
        
        r = self.returns()

        if r.empty or r.std() == 0:
            return np.nan

        #PERFORMANCE ANALYZER - SHARPE RATIO - PERIODS PER YEAR
        rf_period = risk_free_rate / periods_per_year

        #PERFORMANCE ANALYZER - SHARPE RATIO - CALCULATION
        sharpe = (
            (r.mean() - rf_period) / r.std(ddof=0)
        ) * np.sqrt(periods_per_year)

        return sharpe
    
    #PERFORMANCE ANALYZER - MAX DRAWDOWN
    def max_drawdown(self):
        cum_max = self.df['equity'].cummax()
        drawdown = (self.df['equity'] - cum_max) / cum_max
        return drawdown.min()
    
    #PERFORMANCE ANALYZER - EXPECTED SHORTFALL
    def expected_shortfall(self, alpha=0.05):
        r = self.returns()
        return r[r <= r.quantile(alpha)].mean()
