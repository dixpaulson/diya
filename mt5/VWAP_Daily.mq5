//+------------------------------------------------------------------+
//|                                                  VWAP_Daily.mq5  |
//|  Daily-reset, volume-weighted VWAP using typical price           |
//|  (O+H+L+C)/4 - same calculation as EMA_Cross_VWAP_XAUUSD.mq5.    |
//|  Optional bands show the EA's entry zone: VWAP +/- min..max $.   |
//+------------------------------------------------------------------+
#property copyright "EMA Cross VWAP EA"
#property version   "1.00"
#property indicator_chart_window
#property indicator_buffers 7
#property indicator_plots   5

#property indicator_label1  "VWAP"
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrGold
#property indicator_style1  STYLE_SOLID
#property indicator_width1  2

#property indicator_label2  "VWAP +Min"
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrDodgerBlue
#property indicator_style2  STYLE_DOT
#property indicator_width2  1

#property indicator_label3  "VWAP +Max"
#property indicator_type3   DRAW_LINE
#property indicator_color3  clrDodgerBlue
#property indicator_style3  STYLE_DASH
#property indicator_width3  1

#property indicator_label4  "VWAP -Min"
#property indicator_type4   DRAW_LINE
#property indicator_color4  clrTomato
#property indicator_style4  STYLE_DOT
#property indicator_width4  1

#property indicator_label5  "VWAP -Max"
#property indicator_type5   DRAW_LINE
#property indicator_color5  clrTomato
#property indicator_style5  STYLE_DASH
#property indicator_width5  1

enum ENUM_VWAP_VOLUME { VOL_TICK = 0, /*Tick volume*/ VOL_REAL = 1 /*Real volume (if broker provides)*/ };

input ENUM_VWAP_VOLUME InpVolumeType = VOL_TICK; // Volume source
input int              InpResetHourOffset = 0;   // Shift daily reset (hours vs. server midnight)
input bool             InpShowBands  = true;     // Show EA entry-zone bands
input double           InpBandMin    = 5.0;      // Band min distance ($) - match EA InpVWAPMinDist
input double           InpBandMax    = 15.0;     // Band max distance ($) - match EA InpVWAPMaxDist

double VWAP[], UpMin[], UpMax[], DnMin[], DnMax[];
double CumPV[], CumV[];

int OnInit()
  {
   SetIndexBuffer(0, VWAP,  INDICATOR_DATA);
   SetIndexBuffer(1, UpMin, INDICATOR_DATA);
   SetIndexBuffer(2, UpMax, INDICATOR_DATA);
   SetIndexBuffer(3, DnMin, INDICATOR_DATA);
   SetIndexBuffer(4, DnMax, INDICATOR_DATA);
   SetIndexBuffer(5, CumPV, INDICATOR_CALCULATIONS);
   SetIndexBuffer(6, CumV,  INDICATOR_CALCULATIONS);
   for(int p = 0; p < 5; p++) PlotIndexSetDouble(p, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   if(!InpShowBands)
      for(int p = 1; p < 5; p++) PlotIndexSetInteger(p, PLOT_DRAW_TYPE, DRAW_NONE);
   IndicatorSetString(INDICATOR_SHORTNAME, "VWAP Daily (OHLC/4)");
   IndicatorSetInteger(INDICATOR_DIGITS, _Digits);
   return INIT_SUCCEEDED;
  }

long DayKey(datetime t) { return (long)((t - InpResetHourOffset * 3600) / 86400); }

int OnCalculate(const int rates_total, const int prev_calculated,
                const datetime &time[], const double &open[], const double &high[],
                const double &low[], const double &close[], const long &tick_volume[],
                const long &volume[], const int &spread[])
  {
   if(rates_total < 1) return 0;
   // Recalculate the last (forming) bar every tick; everything on first run
   int start = (prev_calculated > 0) ? prev_calculated - 1 : 0;

   for(int i = start; i < rates_total; i++)
     {
      double v = (InpVolumeType == VOL_REAL) ? (double)volume[i] : (double)tick_volume[i];
      if(v <= 0) v = 1;
      double tp = (open[i] + high[i] + low[i] + close[i]) / 4.0;

      bool newDay = (i == 0) || (DayKey(time[i]) != DayKey(time[i - 1]));
      CumPV[i] = (newDay ? 0.0 : CumPV[i - 1]) + tp * v;
      CumV[i]  = (newDay ? 0.0 : CumV[i - 1])  + v;
      VWAP[i]  = CumPV[i] / CumV[i];

      if(InpShowBands)
        {
         UpMin[i] = VWAP[i] + InpBandMin;  UpMax[i] = VWAP[i] + InpBandMax;
         DnMin[i] = VWAP[i] - InpBandMin;  DnMax[i] = VWAP[i] - InpBandMax;
        }
      else
        {
         UpMin[i] = UpMax[i] = DnMin[i] = DnMax[i] = EMPTY_VALUE;
        }
     }
   return rates_total;
  }
//+------------------------------------------------------------------+
