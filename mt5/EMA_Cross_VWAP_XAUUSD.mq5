//+------------------------------------------------------------------+
//|                                       EMA_Cross_VWAP_XAUUSD.mq5  |
//|  9/21 EMA crossover EA for XAUUSD (M15 by default)               |
//|  - Enters on a closed-bar EMA cross, exits on the opposite cross |
//|  - Fixed $ price-distance SL, lock-in SL once profit > trigger   |
//|  - Skips the first M15 bar of the week (Sunday 6pm Toronto open) |
//|  - Logs where price sat vs. a daily volume-weighted VWAP         |
//|    (typical price = (O+H+L+C)/4) at entry and exit, to a CSV     |
//|  - Optional entry filter: only trade when price is $5-15 from    |
//|    VWAP (band customizable)                                      |
//+------------------------------------------------------------------+
#property copyright "EMA Cross VWAP EA"
#property version   "1.10"
#property strict

#include <Trade\Trade.mqh>

//--- inputs
input group "Trade"
input double          InpLots            = 0.01;        // Lot size
input ENUM_TIMEFRAMES InpTimeframe       = PERIOD_M15;  // Signal timeframe
input int             InpFastEMA         = 9;           // Fast EMA period
input int             InpSlowEMA         = 21;          // Slow EMA period
input bool            InpReverseOnCross  = true;        // Opposite cross: close AND open the other way
input ulong           InpMagic           = 92101;       // Magic number
input int             InpSlippagePoints  = 30;          // Max slippage (points)

input group "Risk (all values are gold PRICE distance in $)"
input double          InpStopLossUSD     = 20.0;        // Stop loss distance ($)
input double          InpTrailTriggerUSD = 30.0;        // Profit needed before moving SL ($)
input double          InpTrailLockUSD    = 5.0;         // Move SL to open +/- this ($)

input group "Session filter"
input bool            InpSkipWeekOpenBar = true;        // No trade on the first bar of the week
input int             InpWeekGapHours    = 12;          // Gap (hours) that marks a new week

input group "VWAP entry filter"
input bool            InpUseVWAPFilter   = true;        // Only enter when price is within the distance band
input double          InpVWAPMinDist     = 5.0;         // Min distance from VWAP ($ price)
input double          InpVWAPMaxDist     = 15.0;        // Max distance from VWAP ($ price)

input group "VWAP / logging"
input bool            InpDrawVWAP        = true;        // Draw daily VWAP on chart
input bool            InpLogCSV          = true;        // Write trade log CSV (MQL5\Files)
input string          InpLogFile         = "EMA_Cross_VWAP_log.csv";

//--- globals
CTrade   trade;
int      hFast = INVALID_HANDLE, hSlow = INVALID_HANDLE;
datetime lastBarTime = 0;

// VWAP state (daily reset on server day)
datetime vwapDay    = 0;
double   vwapPV     = 0.0;   // sum(typical * volume) for CLOSED bars today
double   vwapVol    = 0.0;   // sum(volume) for CLOSED bars today
datetime vwapLastBar= 0;     // last closed bar included

// Open trade info for logging
struct TradeLog
  {
   bool     active;
   ulong    posId;
   int      dir;          // +1 buy, -1 sell
   datetime openTime;
   double   openPrice;
   double   vwapAtOpen;
   double   fastAtOpen, slowAtOpen;
   double   maxFav, maxAdv;  // max favourable/adverse excursion ($ price)
   bool     locked;          // SL moved to lock level
   string   pendingReason;   // reason we closed it ourselves
  };
TradeLog tl;

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpFastEMA >= InpSlowEMA) { Print("Fast EMA must be < slow EMA"); return INIT_PARAMETERS_INCORRECT; }
   if(InpUseVWAPFilter && (InpVWAPMinDist < 0 || InpVWAPMaxDist <= InpVWAPMinDist))
     { Print("VWAP filter: need 0 <= min < max"); return INIT_PARAMETERS_INCORRECT; }
   hFast = iMA(_Symbol, InpTimeframe, InpFastEMA, 0, MODE_EMA, PRICE_CLOSE);
   hSlow = iMA(_Symbol, InpTimeframe, InpSlowEMA, 0, MODE_EMA, PRICE_CLOSE);
   if(hFast == INVALID_HANDLE || hSlow == INVALID_HANDLE) return INIT_FAILED;

   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpSlippagePoints);
   trade.SetTypeFillingBySymbol(_Symbol);

   ZeroMemory(tl);
   RecoverOpenPosition();

   if(InpLogCSV) WriteHeaderIfNeeded();
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   if(hFast != INVALID_HANDLE) IndicatorRelease(hFast);
   if(hSlow != INVALID_HANDLE) IndicatorRelease(hSlow);
  }

//+------------------------------------------------------------------+
//| VWAP: daily, volume weighted, typical = (O+H+L+C)/4              |
//+------------------------------------------------------------------+
datetime DayStart(datetime t) { return t - (t % 86400); }

void UpdateVWAP()
  {
   // Add every newly closed bar since the last update
   datetime t1 = iTime(_Symbol, InpTimeframe, 1);
   if(t1 == 0 || t1 == vwapLastBar) return;

   // Rebuild from scratch if the day changed or on first run
   if(DayStart(t1) != vwapDay || vwapLastBar == 0)
     {
      vwapDay = DayStart(t1); vwapPV = 0; vwapVol = 0; vwapLastBar = 0;
      int shift = 1;
      while(true)
        {
         datetime t = iTime(_Symbol, InpTimeframe, shift);
         if(t == 0 || DayStart(t) != vwapDay) break;
         shift++;
        }
      for(int s = shift - 1; s >= 1; s--) AddBarToVWAP(s);
      vwapLastBar = t1;
      return;
     }
   // Same day: add bars after vwapLastBar
   int s = iBarShift(_Symbol, InpTimeframe, vwapLastBar, true);
   for(int k = s - 1; k >= 1; k--) AddBarToVWAP(k);
   vwapLastBar = t1;
  }

void AddBarToVWAP(int shift)
  {
   double o = iOpen(_Symbol, InpTimeframe, shift), h = iHigh(_Symbol, InpTimeframe, shift);
   double l = iLow(_Symbol, InpTimeframe, shift),  c = iClose(_Symbol, InpTimeframe, shift);
   double v = (double)iVolume(_Symbol, InpTimeframe, shift);
   if(v <= 0) v = 1;
   double tp = (o + h + l + c) / 4.0;
   vwapPV  += tp * v;
   vwapVol += v;
   if(InpDrawVWAP && vwapVol > 0) DrawVWAPPoint(shift, vwapPV / vwapVol);
  }

// VWAP of today's closed bars (used for the entry filter, so a fresh bar's
// first tick doesn't distort it); falls back to the live value on a new day
double EntryVWAP()
  {
   datetime t0 = iTime(_Symbol, InpTimeframe, 0);
   if(DayStart(t0) == vwapDay && vwapVol > 0) return vwapPV / vwapVol;
   return CurrentVWAP();
  }

// Live VWAP including the forming bar
double CurrentVWAP()
  {
   double o = iOpen(_Symbol, InpTimeframe, 0), h = iHigh(_Symbol, InpTimeframe, 0);
   double l = iLow(_Symbol, InpTimeframe, 0),  c = iClose(_Symbol, InpTimeframe, 0);
   double v = (double)iVolume(_Symbol, InpTimeframe, 0);
   datetime t0 = iTime(_Symbol, InpTimeframe, 0);
   double pv = vwapPV, vol = vwapVol;
   if(DayStart(t0) != vwapDay) { pv = 0; vol = 0; }   // brand new day
   if(v > 0) { pv += (o + h + l + c) / 4.0 * v; vol += v; }
   return (vol > 0) ? pv / vol : c;
  }

void DrawVWAPPoint(int shift, double value)
  {
   static double   prevVal  = 0;
   static datetime prevTime = 0;
   datetime t = iTime(_Symbol, InpTimeframe, shift);
   if(prevTime != 0 && DayStart(prevTime) == DayStart(t))
     {
      string name = "VWAP_" + IntegerToString((long)t);
      if(ObjectFind(0, name) < 0)
        {
         ObjectCreate(0, name, OBJ_TREND, 0, prevTime, prevVal, t, value);
         ObjectSetInteger(0, name, OBJPROP_COLOR, clrGold);
         ObjectSetInteger(0, name, OBJPROP_WIDTH, 2);
         ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, false);
         ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
        }
     }
   prevVal = value; prevTime = t;
  }

//+------------------------------------------------------------------+
bool IsWeekOpenBar()
  {
   datetime t0 = iTime(_Symbol, InpTimeframe, 0);
   datetime t1 = iTime(_Symbol, InpTimeframe, 1);
   if(t0 == 0 || t1 == 0) return false;
   return (t0 - t1) >= InpWeekGapHours * 3600;
  }

bool GetEMAs(double &f1, double &f2, double &s1, double &s2)
  {
   double f[2], s[2];
   if(CopyBuffer(hFast, 0, 1, 2, f) != 2) return false;   // f[0]=bar2, f[1]=bar1
   if(CopyBuffer(hSlow, 0, 1, 2, s) != 2) return false;
   f2 = f[0]; f1 = f[1]; s2 = s[0]; s1 = s[1];
   return true;
  }

bool HasPosition(int &dir, ulong &ticket)
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      dir = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
      ticket = tk;
      return true;
     }
   return false;
  }

//+------------------------------------------------------------------+
void OnTick()
  {
   UpdateVWAP();
   ManageOpenTrade();      // trailing / excursion tracking every tick
   CheckClosedTrade();     // detect SL hits and log them

   datetime t0 = iTime(_Symbol, InpTimeframe, 0);
   if(t0 == lastBarTime) return;      // only act once per new bar
   lastBarTime = t0;

   double f1, f2, s1, s2;
   if(!GetEMAs(f1, f2, s1, s2)) return;
   bool crossUp   = (f2 <= s2 && f1 > s1);
   bool crossDown = (f2 >= s2 && f1 < s1);
   if(!crossUp && !crossDown) return;
   int signal = crossUp ? 1 : -1;

   int dir; ulong ticket;
   if(HasPosition(dir, ticket))
     {
      if(dir == signal) return;           // already in that direction
      tl.pendingReason = "EMA cross back";
      if(!trade.PositionClose(ticket)) { Print("Close failed: ", trade.ResultRetcodeDescription()); return; }
      CheckClosedTrade();
      if(!InpReverseOnCross) return;
     }

   if(InpSkipWeekOpenBar && IsWeekOpenBar())
     {
      Print("Signal skipped: first bar of the week");
      return;
     }

   double vwap  = EntryVWAP();
   double price = (signal > 0) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double dist  = MathAbs(price - vwap);
   if(InpUseVWAPFilter && (dist < InpVWAPMinDist || dist >= InpVWAPMaxDist))
     {
      PrintFormat("Signal skipped: price %.2f is $%.2f from VWAP %.2f (allowed %.2f-%.2f)",
                  price, dist, vwap, InpVWAPMinDist, InpVWAPMaxDist);
      return;
     }
   OpenTrade(signal, f1, s1, vwap);
  }

void OpenTrade(int dir, double fast, double slow, double vwap)
  {
   double price = (dir > 0) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double sl    = NormalizeDouble(price - dir * InpStopLossUSD, _Digits);
   bool ok = (dir > 0) ? trade.Buy(InpLots, _Symbol, 0, sl, 0, "EMA cross buy")
                       : trade.Sell(InpLots, _Symbol, 0, sl, 0, "EMA cross sell");
   if(!ok) { Print("Open failed: ", trade.ResultRetcodeDescription()); return; }

   int d; ulong tk;
   if(!HasPosition(d, tk)) return;
   PositionSelectByTicket(tk);
   ZeroMemory(tl);
   tl.active     = true;
   tl.posId      = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
   tl.dir        = dir;
   tl.openTime   = (datetime)PositionGetInteger(POSITION_TIME);
   tl.openPrice  = PositionGetDouble(POSITION_PRICE_OPEN);
   tl.vwapAtOpen = vwap;
   tl.fastAtOpen = fast;
   tl.slowAtOpen = slow;
  }

//+------------------------------------------------------------------+
void ManageOpenTrade()
  {
   int dir; ulong tk;
   if(!HasPosition(dir, tk)) return;
   PositionSelectByTicket(tk);
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   double sl   = PositionGetDouble(POSITION_SL);
   double cur  = (dir > 0) ? SymbolInfoDouble(_Symbol, SYMBOL_BID) : SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double move = (cur - open) * dir;     // $ price move in our favour

   if(tl.active)
     {
      if(move  > tl.maxFav) tl.maxFav = move;
      if(-move > tl.maxAdv) tl.maxAdv = -move;
     }

   if(move >= InpTrailTriggerUSD)
     {
      double newSL = NormalizeDouble(open + dir * InpTrailLockUSD, _Digits);
      bool better  = (dir > 0) ? (sl < newSL - _Point) : (sl == 0 || sl > newSL + _Point);
      if(better && trade.PositionModify(tk, newSL, PositionGetDouble(POSITION_TP)))
         tl.locked = true;
     }
  }

// When our tracked position disappears, log it with the exit deal
void CheckClosedTrade()
  {
   if(!tl.active) return;
   int d; ulong tk;
   if(HasPosition(d, tk)) return;

   if(!HistorySelectByPosition(tl.posId)) return;
   double exitPrice = 0, profit = 0;
   datetime exitTime = 0;
   string reason = tl.pendingReason;
   for(int i = 0; i < HistoryDealsTotal(); i++)
     {
      ulong deal = HistoryDealGetTicket(i);
      profit += HistoryDealGetDouble(deal, DEAL_PROFIT) + HistoryDealGetDouble(deal, DEAL_SWAP)
              + HistoryDealGetDouble(deal, DEAL_COMMISSION);
      if(HistoryDealGetInteger(deal, DEAL_ENTRY) == DEAL_ENTRY_OUT)
        {
         exitPrice = HistoryDealGetDouble(deal, DEAL_PRICE);
         exitTime  = (datetime)HistoryDealGetInteger(deal, DEAL_TIME);
         if(reason == "" && HistoryDealGetInteger(deal, DEAL_REASON) == DEAL_REASON_SL)
            reason = tl.locked ? "Locked SL (+" + DoubleToString(InpTrailLockUSD, 0) + ")" : "Stop loss";
        }
     }
   if(reason == "") reason = "Other/manual";
   if(InpLogCSV) WriteLog(exitTime, exitPrice, profit, reason);
   ZeroMemory(tl);
  }

//+------------------------------------------------------------------+
//| CSV logging                                                      |
//+------------------------------------------------------------------+
void WriteHeaderIfNeeded()
  {
   if(FileIsExist(InpLogFile)) return;
   int h = FileOpen(InpLogFile, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(h == INVALID_HANDLE) return;
   FileWrite(h, "OpenTime", "Dir", "OpenPrice", "VWAP_Open", "PriceVsVWAP_Open", "DistVWAP_Open",
             "WithVWAP", "CloseTime", "ClosePrice", "VWAP_Close", "PriceVsVWAP_Close",
             "MoveUSD", "MaxFavUSD", "MaxAdvUSD", "Profit", "Result", "ExitReason");
   FileClose(h);
  }

void WriteLog(datetime exitTime, double exitPrice, double profit, string reason)
  {
   int h = FileOpen(InpLogFile, FILE_READ | FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(h == INVALID_HANDLE) return;
   FileSeek(h, 0, SEEK_END);
   double vwapClose = CurrentVWAP();
   double distOpen  = tl.openPrice - tl.vwapAtOpen;
   string sideOpen  = distOpen >= 0 ? "Above" : "Below";
   string sideClose = (exitPrice - vwapClose) >= 0 ? "Above" : "Below";
   // "With VWAP" = buy above VWAP, or sell below VWAP
   string withV     = ((tl.dir > 0 && distOpen >= 0) || (tl.dir < 0 && distOpen < 0)) ? "Yes" : "No";
   FileWrite(h, TimeToString(tl.openTime), tl.dir > 0 ? "BUY" : "SELL",
             DoubleToString(tl.openPrice, _Digits), DoubleToString(tl.vwapAtOpen, _Digits),
             sideOpen, DoubleToString(distOpen, 2), withV,
             TimeToString(exitTime), DoubleToString(exitPrice, _Digits),
             DoubleToString(vwapClose, _Digits), sideClose,
             DoubleToString((exitPrice - tl.openPrice) * tl.dir, 2),
             DoubleToString(tl.maxFav, 2), DoubleToString(tl.maxAdv, 2),
             DoubleToString(profit, 2), profit >= 0 ? "WIN" : "LOSS", reason);
   FileClose(h);
  }

// If the EA restarts with a position open, keep managing it
void RecoverOpenPosition()
  {
   int dir; ulong tk;
   if(!HasPosition(dir, tk)) return;
   PositionSelectByTicket(tk);
   tl.active    = true;
   tl.posId     = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
   tl.dir       = dir;
   tl.openTime  = (datetime)PositionGetInteger(POSITION_TIME);
   tl.openPrice = PositionGetDouble(POSITION_PRICE_OPEN);
   double sl    = PositionGetDouble(POSITION_SL);
   tl.locked    = (sl != 0 && (sl - tl.openPrice) * dir > 0);
  }
//+------------------------------------------------------------------+
