//+------------------------------------------------------------------+
//|                                       EMA_Cross_VWAP_XAUUSD.mq5  |
//|  9/21 EMA crossover EA - XAUUSD M15 by default, also GER40 M5   |
//|  - Enters on a closed-bar EMA cross, exits on the opposite cross |
//|  - Fixed $ price-distance SL, lock-in SL once profit > trigger   |
//|  - No trade on the first bar of the week (or of each day)        |
//|  - Logs where price sat vs. a daily volume-weighted VWAP         |
//|    (typical price = (O+H+L+C)/4) at entry and exit, to a CSV     |
//|  - Optional entry filter: only trade when price is $5-15 from    |
//|    VWAP (band customizable)                                      |
//|  - Optional trading-hours window, quiet-market (ATR) filter and  |
//|    extended-day filter (day's range vs ATR)                      |
//|  Filters only block NEW entries; open trades are always managed. |
//+------------------------------------------------------------------+
#property copyright "EMA Cross VWAP EA"
#property version   "1.20"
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

input group "Risk (PRICE distance: $ on gold, points on GER40)"
input double          InpStopLossUSD     = 20.0;        // Stop loss distance ($)
input double          InpTrailTriggerUSD = 30.0;        // Profit needed before moving SL ($)
input double          InpTrailLockUSD    = 5.0;         // Move SL to open +/- this ($)

enum ENUM_SKIP_BAR
  {
   SKIP_NONE = 0,  // Trade every bar
   SKIP_WEEK = 1,  // Skip first bar of the week
   SKIP_DAY  = 2   // Skip first bar of each day/session
  };

input group "Session filter"
input ENUM_SKIP_BAR   InpSkipFirstBar    = SKIP_WEEK;   // No trade on this first bar
input int             InpWeekGapHours    = 12;          // Gap (hours) that marks a new week
input int             InpDayGapMinutes   = 60;          // Gap (minutes) that marks a new day/session

input group "Trading hours (new entries only)"
input bool            InpUseTradingHours = false;       // Only open trades inside the window
input double          InpEntryStartHour  = 0.0;         // Window start (local hour, e.g. 9.5 = 09:30)
input double          InpEntryEndHour    = 18.0;        // Window end - no new entries from here
input int             InpServerMinusLocal= 1;           // Server time minus your local zone (hours)

input group "Quiet-market filter (new entries only)"
input bool            InpUseQuietFilter  = false;       // Skip entries when the market is quiet
input int             InpQuietShortBars  = 14;          // Recent ATR length (bars)
input int             InpQuietLongBars   = 168;         // Normal ATR length (bars)
input double          InpQuietMinRatio   = 0.8;         // Skip if recent ATR / normal ATR below this

input group "Extended-day filter (new entries only)"
input bool            InpUseDayRangeFilter = false;     // Skip entries once the day has already moved a lot
input double          InpMaxDayRangeATR    = 15.0;      // Skip if today's high-low range > this x ATR(14)

input group "VWAP entry filter"
input bool            InpUseVWAPFilter   = true;        // Only enter when price is within the distance band
input double          InpVWAPMinDist     = 5.0;         // Min distance from VWAP ($ price)
input double          InpVWAPMaxDist     = 15.0;        // Max distance from VWAP ($ price)

input group "VWAP / logging"
input bool            InpDrawVWAP        = true;        // Draw daily VWAP on chart
input bool            InpLogCSV          = true;        // Write trade log CSV (MQL5\Files)
input string          InpLogFile         = "";          // Log file name (empty = Symbol_TF_Magic.csv)

//--- globals
CTrade   trade;
int      hFast = INVALID_HANDLE, hSlow = INVALID_HANDLE;
datetime lastBarTime = 0;
string   logFile     = "";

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
   if(InpUseTradingHours && (InpEntryStartHour < 0 || InpEntryStartHour >= 24 ||
                             InpEntryEndHour < 0 || InpEntryEndHour > 24 || InpEntryStartHour == InpEntryEndHour))
     { Print("Trading hours: need 0-24 and start != end"); return INIT_PARAMETERS_INCORRECT; }
   if(InpUseDayRangeFilter && InpMaxDayRangeATR <= 0)
     { Print("Extended-day filter: max range must be > 0"); return INIT_PARAMETERS_INCORRECT; }
   if(InpUseQuietFilter && (InpQuietShortBars < 1 || InpQuietLongBars <= InpQuietShortBars))
     { Print("Quiet filter: need 1 <= short bars < long bars"); return INIT_PARAMETERS_INCORRECT; }

   logFile = InpLogFile;
   if(logFile == "")
     {
      string tf = EnumToString(InpTimeframe);
      StringReplace(tf, "PERIOD_", "");
      logFile = _Symbol + "_" + tf + "_" + IntegerToString((long)InpMagic) + ".csv";
     }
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
// True when the current bar is the first after a gap (weekend or daily break)
bool IsFirstBarAfterGap(int gapSeconds)
  {
   datetime t0 = iTime(_Symbol, InpTimeframe, 0);
   datetime t1 = iTime(_Symbol, InpTimeframe, 1);
   if(t0 == 0 || t1 == 0) return false;
   return (t0 - t1) >= gapSeconds;
  }

// Entry allowed by the trading-hours window? (uses the new bar's open time)
bool InTradingHours()
  {
   datetime tLocal = iTime(_Symbol, InpTimeframe, 0) - InpServerMinusLocal * 3600;
   MqlDateTime dt; TimeToStruct(tLocal, dt);
   double h = dt.hour + dt.min / 60.0;
   if(InpEntryStartHour < InpEntryEndHour) return (h >= InpEntryStartHour && h < InpEntryEndHour);
   return (h >= InpEntryStartHour || h < InpEntryEndHour);            // window crosses midnight
  }

// Today's high-low range (closed bars since the last day/session gap) / ATR(14)
double DayRangeATR()
  {
   double hi = iHigh(_Symbol, InpTimeframe, 1), lo = iLow(_Symbol, InpTimeframe, 1);
   for(int k = 1; k < 2000; k++)
     {
      datetime tk = iTime(_Symbol, InpTimeframe, k), tprev = iTime(_Symbol, InpTimeframe, k + 1);
      if(tk == 0) break;
      hi = MathMax(hi, iHigh(_Symbol, InpTimeframe, k));
      lo = MathMin(lo, iLow(_Symbol, InpTimeframe, k));
      if(tprev == 0 || tk - tprev >= InpDayGapMinutes * 60) break;   // bar k opened the day
     }
   double sum = 0;
   for(int k = 1; k <= 14; k++)
     {
      double h = iHigh(_Symbol, InpTimeframe, k), l = iLow(_Symbol, InpTimeframe, k);
      double pc = iClose(_Symbol, InpTimeframe, k + 1);
      sum += MathMax(h, pc) - MathMin(l, pc);
     }
   if(sum <= 0) return -1;
   return (hi - lo) / (sum / 14.0);
  }

// Recent ATR / normal ATR, from closed bars (simple average of true range)
double ATRRatio()
  {
   int n = InpQuietLongBars;
   double hi[], lo[], cl[];
   if(CopyHigh(_Symbol, InpTimeframe, 1, n + 1, hi) != n + 1) return -1;   // oldest first
   if(CopyLow(_Symbol, InpTimeframe, 1, n + 1, lo)  != n + 1) return -1;
   if(CopyClose(_Symbol, InpTimeframe, 1, n + 1, cl) != n + 1) return -1;
   double sumShort = 0, sumLong = 0;
   for(int i = 1; i <= n; i++)                      // i = n is bar 1 (last closed)
     {
      double tr = MathMax(hi[i], cl[i - 1]) - MathMin(lo[i], cl[i - 1]);
      sumLong += tr;
      if(i > n - InpQuietShortBars) sumShort += tr;
     }
   if(sumLong <= 0) return -1;
   return (sumShort / InpQuietShortBars) / (sumLong / n);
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

   if(InpSkipFirstBar == SKIP_WEEK && IsFirstBarAfterGap(InpWeekGapHours * 3600))
     { Print("Signal skipped: first bar of the week"); return; }
   if(InpSkipFirstBar == SKIP_DAY && IsFirstBarAfterGap(InpDayGapMinutes * 60))
     { Print("Signal skipped: first bar of the day/session"); return; }
   if(InpUseTradingHours && !InTradingHours())
     { Print("Signal skipped: outside trading hours"); return; }
   if(InpUseQuietFilter)
     {
      double r = ATRRatio();
      if(r >= 0 && r < InpQuietMinRatio)
        { PrintFormat("Signal skipped: quiet market (ATR ratio %.2f < %.2f)", r, InpQuietMinRatio); return; }
     }
   if(InpUseDayRangeFilter)
     {
      double dr = DayRangeATR();
      if(dr > InpMaxDayRangeATR)
        { PrintFormat("Signal skipped: extended day (range %.1f x ATR > %.1f)", dr, InpMaxDayRangeATR); return; }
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
   if(FileIsExist(logFile)) return;
   int h = FileOpen(logFile, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(h == INVALID_HANDLE) return;
   FileWrite(h, "OpenTime", "Dir", "OpenPrice", "VWAP_Open", "PriceVsVWAP_Open", "DistVWAP_Open",
             "WithVWAP", "CloseTime", "ClosePrice", "VWAP_Close", "PriceVsVWAP_Close",
             "MoveUSD", "MaxFavUSD", "MaxAdvUSD", "Profit", "Result", "ExitReason");
   FileClose(h);
  }

void WriteLog(datetime exitTime, double exitPrice, double profit, string reason)
  {
   int h = FileOpen(logFile, FILE_READ | FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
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
