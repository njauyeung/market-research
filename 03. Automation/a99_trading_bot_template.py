from ibapi.client import *
from ibapi.wrapper import *
from ibapi.contract import Contract
import datetime as dt
from time import sleep
from threading import Thread
import pandas as pd
from _config import *

#CUSTOM FUNCTION - CREATING CONTRACT OBJECT
def create_contract_object(
    contract_id: int,  
    contract_sec_type = "STK",
    contract_currency = "USD",
    contract_exchange = "SMART"  
):
    contract = Contract()
    contract.conId = contract_id
    contract.secType = contract_sec_type
    contract.currency = contract_currency
    contract.exchange = contract_exchange
    return contract

#DEFINING THE CONTRACTS
traded_contracts = {
    1: {"IBM": create_contract_object(8314)},
    2: {"BA": create_contract_object(4762)},
    3: {"F": create_contract_object(9599491)},
    4: {"COST": create_contract_object(272997)},
    5: {"AMZN": create_contract_object(3691937)},
    6: {"CAT": create_contract_object(5437)},
    7: {"UNP": create_contract_object(13284)},
    8: {"GM": create_contract_object(80986742)},
    9: {"TSLA": create_contract_object(76792991)},
    10: {"AAL": create_contract_object(139673266)},
    11: {"JPM": create_contract_object(1520593)},
    12: {"RTX": create_contract_object(415342104)},
    13: {"SBUX": create_contract_object(274105)},
    14: {"XOM": create_contract_object(13977)},
    15: {"MCD": create_contract_object(9408)},
    16: {"CMG": create_contract_object(37655664)},
    17: {"HD": create_contract_object(7930)}
    #{"": create_contract_object()}
}

#CREATING CONTRACT AND HISTORICAL REQUEST DICTIONARY
contract_req_dict = {}
history_req_dict = {}
history_offset = 10000
req_id_start = 1

for reqId, symbol_contracts in traded_contracts.items():
    symbol = next(iter(symbol_contracts))
    contract_req_dict[reqId] = symbol
    history_req_dict[reqId + history_offset] = symbol

class TradeApp(EWrapper, EClient):
    def __init__(self):
        EClient.__init__(self, self)
        
        #CUSTOM ATTRIBUTES
        self.next_order_id = None
        self.account_balance = None
        self.account_equity = None
        self.portfolio = {}

        self.marketdata = {}
        self.ohlc_data = {}

        for _, value in contract_req_dict.items():
            self.marketdata[value] = {}
        
        for _, value in history_req_dict.items():
            self.ohlc_data[value] = {}

    #CUSTOM FUNCTIONS - INCREMENT NEXT ORDER ID
    def get_next_valid_id(self):
        valid_order_id = self.next_order_id
        self.next_order_id += 1
        return valid_order_id

    #############################################################################

    #EWRAPPER FUNCTIONS - ORDER IDS
    def nextValidId(self, orderId: int):
        print("NextValidId:", orderId)
        self.next_order_id = orderId

    #EWRAPPER FUNCTIONS - UPDATE ACCOUNT VALUE
    def updateAccountValue(
        self,
        key: str,
        val: str,
        currency: str,
        accountName: str
    ):      
        
        #FUNCTION - PRINTS BASE CURRENCY TOTAL CASH BALANCE
        if key == "TotalCashBalance" and currency == "BASE":
            self.account_balance = val

        #FUNCTION - PRINTS BASE CURRENCY NET LIQUIDATION VALUE
        elif key == "NetLiquidationByCurrency" and currency == "BASE":
            self.account_equity = val

    #EWRAPPER FUNCTIONS - UPDATE PORTFOLIO VALUE
    def updatePortfolio(
        self,
        contract: Contract,
        position: Decimal,
        marketPrice: float,
        marketValue: float,
        averageCost: float,
        unrealizedPNL: float,
        realizedPNL: float,
        accountName: str
    ):
        
        self.portfolio[contract.localSymbol] = {
                "position": decimalMaxString(position),
                "marketPrice": floatMaxString(marketPrice),
                "marketValue": floatMaxString(marketValue),
                "averageCost": floatMaxString(averageCost),
                "unrealizedPNL": floatMaxString(unrealizedPNL),
                "realizedPNL": floatMaxString(realizedPNL)
        }            

    #EWRAPPER FUNCTIONS - RETURN TICK PRICE
    def tickPrice(
        self,
        reqId: TickerId,
        tickType: TickType,
        price: float,
        attrib: TickAttrib
    ):
        
         #TICK TYPES
         #1 - BID PRICE
         #2 - ASK PRICE
         #4 - LAST PRICE
         #6 - HIGH PRICE
         #7 - LOW PRICE
         #9 - CLOSE PRICE

        if tickType == 1:
            self.marketdata[contract_req_dict[reqId]]["bid"] = price

        elif tickType == 2:
            self.marketdata[contract_req_dict[reqId]]["ask"] = price        

        elif tickType == 6:
            self.marketdata[contract_req_dict[reqId]]["high"] = price

        elif tickType == 7:
            self.marketdata[contract_req_dict[reqId]]["low"] = price

        elif tickType == 9:
            self.marketdata[contract_req_dict[reqId]]["close"] = price      

    #EWRAPPER FUNCTIONS - RETURN HISTORICAL OHLC DATA
    def historicalData(
        self,
        reqId: int,
        bar: BarData
    ):

        time = bar.date
        self.ohlc_data[history_req_dict[reqId]][time] = {
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": decimalMaxString(bar.volume)
        }

    #EWRAPPER FUNCTIONS - OPEN ORDERS
    def openOrder(
        self,
        orderId: OrderId,
        contract: Contract,
        order: Order,
        orderState: OrderState
    ):
        print("Open Order:", orderId, contract, order, orderState)

    #EWRAPPER FUNCTIONS - ORDER STATUS
    def orderStatus(
        self, 
        orderId: OrderId, 
        status: str, 
        filled: Decimal, 
        remaining: Decimal, 
        avgFillPrice: float, 
        permId: int, 
        parentId: int, 
        lastFillPrice: float, 
        clientId: int, 
        whyHeld: str, 
        mktCapPrice: float
    ):
        super().orderStatus(
            orderId, 
            status, 
            filled, 
            remaining, 
            avgFillPrice, 
            permId, 
            parentId, 
            lastFillPrice, 
            clientId, 
            whyHeld, 
            mktCapPrice
        )



class TradingBot:
    def __init__(self):
        self.trade_app = TradeApp()
        self.trade_app.connect(host, port, client_id)
        sleep(1)

        self.app_thread = Thread(target=self.trade_app.run, daemon=True)
        self.app_thread.start()

        #REQUESTING ACCOUNT UPDATES
        self.trade_app.reqAccountUpdates(True, ib_account)
    
    def subscribe_data_symbol(self, contract, reqId):
        #SUBSCRIBING TO MARKET DATA FOR SPECIFIC CONTRACT
        self.trade_app.reqMktData(reqId, contract, "", False, False, [])

        #SUBSCRIBING TO HISTORICAL DATA FOR SPECIFIC CONTRACT
        self.trade_app.reqHistoricalData(
            reqId + history_offset,
            contract,
            "",
            "1 D",
            "1 min",
            "MIDPOINT",
            1,
            2,
            True,
            []
        )

    def get_indicators(self, symbol):
        ohlc_keys = sorted(self.trade_app.ohlc_data.get(symbol, {}).keys())

        #TAKING THE LAST 12 OHLC TRADE DATA AND COMPUTING THE MEAN USING PANDAS SERIES
        ohlc_keys_subset = ohlc_keys[-12:]

        open_prices = [self.trade_app.ohlc_data[symbol][key]["open"] for key in ohlc_keys_subset]
        #print(open_prices)

        open_prices_series = pd.Series(open_prices)
        sma = open_prices_series.mean()
        std = open_prices_series.std()

        return sma, std
    
    def get_signal(self, symbol):
        #THIS FUNCTION WILL RETURN BUG OR SELL SIGNAL FOR OUR STRATEGY
        bid = self.trade_app.marketdata.get(symbol, {}).get("bid")
        ask = self.trade_app.marketdata.get(symbol, {}).get("ask")

        #FALLBACK FUNCTION
        if bid is None or ask is None:
            return None, None

        sma, std = self.get_indicators(symbol)
        upper_band = sma + 1.5 * std
        lower_band = sma - 1.5 * std

        entry_signal = None
        exit_signal = None

        #ENTRY SIGNAL LOGIC
        if bid > upper_band:
            entry_signal = "SELL"
        elif ask < lower_band:
            entry_signal = "BUY"

        #EXIT SIGNAL LOGIC
        if bid > sma:
            exit_signal = "SELL"
        elif ask < sma:
            exit_signal = "BUY"
        
        return entry_signal, exit_signal
    
    def get_exposure(self, symbol):
        #THIS FUNCTION WILL RETURN THE CURRENT VOLUME THAT IS OPEN ON OUR SYMBOL
        if symbol in self.trade_app.portfolio:
            return int(float(self.trade_app.portfolio[symbol]["position"]))
        else:
            return 0

    def send_market_order(self, contract, action, quantity, tif="DAY"):
        market_order = Order()
        market_order.action = action
        market_order.orderType = "MKT"
        market_order.totalQuantity = quantity
        market_order.tif = tif

        next_valid_id = self.trade_app.get_next_valid_id()
        self.trade_app.placeOrder(next_valid_id, contract, market_order)
        
        return {"order_id": next_valid_id}
    


if __name__ == "__main__":

    bot = TradingBot()
    sleep(5)

    for reqId, symbol_contracts in traded_contracts.items():
        symbol = next(iter(symbol_contracts))
        contract = symbol_contracts[symbol]
        bot.subscribe_data_symbol(contract, reqId)

    sleep(5)

    while True:
        current_time = dt.datetime.now()

        for reqId, symbol_contracts in traded_contracts.items():
            symbol = next(iter(symbol_contracts))
            contract = symbol_contracts[symbol]

            entry_signal, exit_signal = bot.get_signal(symbol)
            exposure = bot.get_exposure(symbol)

            #ENTRY SIGNAL
            if entry_signal == "BUY" and exposure == 0:
                bot.send_market_order(contract, "BUY", 100)
            elif entry_signal == "SELL" and exposure == 0:
                bot.send_market_order(contract, "SELL", 100)

            #EXIT SIGNAL
            if exit_signal == "SELL" and exposure >= 100:
                bot.send_market_order(contract, "SELL", 100)
            elif exit_signal == "BUY" and exposure <= -100:
                bot.send_market_order(contract, "BUY", 100)

            print("Current Time:", current_time)
            print("Security", symbol)
            print("Exposure:", exposure)
            print("Entry Signal:", entry_signal)
            print("Exit Signal:", exit_signal)
            print("---\n")
            sleep(1)
        
