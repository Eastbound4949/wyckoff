"""
Wyckoff Intra-Day Swing Reversal — Live Signal Logic (SPY, yfinance)
Optimised params: RR=2.0, EMA10 daily bias, touch=0.2%, SL=1xATR, skip lunch 12-14 ET
Backtest: Sharpe 5.32, CAGR 47.8%, MaxDD -8.1%, 6.3yr, all years profitable
"""
import logging, os
from datetime import date, datetime

import pandas as pd
import pytz
import yfinance as yf

log = logging.getLogger("strategy")

SYMBOL        = os.getenv("SYMBOL", "SPY")
RR_RATIO      = float(os.getenv("RR_RATIO", "2.0"))
TOUCH_BUFFER  = float(os.getenv("TOUCH_BUFFER", "0.002"))   # 0.2%
SL_ATR_MULT   = float(os.getenv("SL_ATR_MULT", "1.0"))
EMA_PERIOD    = int(os.getenv("EMA_PERIOD", "10"))

RTH_START_H   = 9
RTH_START_M   = 30
RTH_END_H     = 15
RTH_END_M     = 30
LUNCH_START_H = 12
LUNCH_END_H   = 14

ET = pytz.timezone("America/New_York")


def _flatten(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0].lower() for c in df.columns]
    else:
        df.columns = [c.lower() for c in df.columns]
    return df


def fetch_daily() -> pd.DataFrame | None:
    try:
        df = yf.download(SYMBOL, period="60d", interval="1d", progress=False, auto_adjust=True)
        df = _flatten(df).dropna(subset=["close"])
        df = df.iloc[:-1]   # drop today (incomplete)
        if len(df) < EMA_PERIOD + 2:
            log.warning("Daily: too few bars (%d)", len(df))
            return None
        df["ema"] = df["close"].ewm(span=EMA_PERIOD, adjust=False).mean()
        return df
    except Exception as e:
        log.exception("fetch_daily: %s", e)
        return None


def fetch_1h() -> pd.DataFrame | None:
    """Today's completed 1H bars in ET."""
    try:
        df = yf.download(SYMBOL, period="5d", interval="1h", progress=False, auto_adjust=True)
        df = _flatten(df).dropna(subset=["close"])
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        df.index = df.index.tz_convert(ET)
        df = df.iloc[:-1]   # drop current incomplete bar
        return df
    except Exception as e:
        log.exception("fetch_1h: %s", e)
        return None


def fetch_5min() -> pd.DataFrame | None:
    """Recent 5-min bars for SL/TP monitoring."""
    try:
        df = yf.download(SYMBOL, period="2d", interval="5m", progress=False, auto_adjust=True)
        df = _flatten(df).dropna(subset=["close"])
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        df.index = df.index.tz_convert(ET)
        df = df.iloc[:-1]
        return df
    except Exception as e:
        log.exception("fetch_5min: %s", e)
        return None


def get_latest_price() -> float | None:
    try:
        df = yf.download(SYMBOL, period="1d", interval="1m", progress=False, auto_adjust=True)
        df = _flatten(df)
        return float(df["close"].iloc[-1])
    except Exception:
        return None


def get_trend(daily: pd.DataFrame) -> str | None:
    """UP if close > EMA10, DOWN otherwise. None if data missing."""
    if daily is None or len(daily) < 2:
        return None
    last = daily.iloc[-1]
    return "UP" if last["close"] >= last["ema"] else "DOWN"


def get_prev_levels(daily: pd.DataFrame) -> tuple[float, float] | None:
    """Returns (prev_day_high, prev_day_low) from last completed daily bar."""
    if daily is None or len(daily) < 1:
        return None
    prev = daily.iloc[-1]
    return float(prev["high"]), float(prev["low"])


def scan_today(df_1h: pd.DataFrame, trend: str,
               prev_high: float, prev_low: float,
               today: date) -> dict | None:
    """
    Scan today's completed 1H bars for reversal at prev-day S/R.
    LONG: bias=UP, bar low touches prev_low (within TOUCH_BUFFER), closes above
    SHORT: bias=DOWN, bar high touches prev_high (within buffer), closes below
    Skip bars during lunch (12:00-14:00 ET).
    Returns first valid signal found, or None.
    """
    today_bars = df_1h[df_1h.index.date == today]
    if today_bars.empty:
        return None

    atr_bars = df_1h.tail(10)
    atr = float((atr_bars["high"] - atr_bars["low"]).mean()) if len(atr_bars) >= 3 else 0
    if atr == 0:
        return None

    for ts, bar in today_bars.iterrows():
        hour = ts.hour + ts.minute / 60
        if LUNCH_START_H <= hour < LUNCH_END_H:
            continue
        if hour < (RTH_START_H + RTH_START_M / 60):
            continue
        if hour > (RTH_END_H + RTH_END_M / 60):
            continue

        lo, hi, cl = float(bar["low"]), float(bar["high"]), float(bar["close"])

        if trend == "UP":
            if lo <= prev_low * (1 + TOUCH_BUFFER) and cl > prev_low:
                entry = cl
                sl    = prev_low - atr * SL_ATR_MULT
                risk  = entry - sl
                if risk <= 0:
                    continue
                tp = entry + RR_RATIO * risk
                return {
                    "direction":  "buy",
                    "entry":      round(entry, 4),
                    "sl":         round(sl, 4),
                    "tp":         round(tp, 4),
                    "sl_dist":    round(risk, 4),
                    "natural_rr": RR_RATIO,
                    "signal_bar": str(ts),
                    "prev_low":   round(prev_low, 4),
                    "atr":        round(atr, 4),
                    "ema_bias":   "UP",
                }

        elif trend == "DOWN":
            if hi >= prev_high * (1 - TOUCH_BUFFER) and cl < prev_high:
                entry = cl
                sl    = prev_high + atr * SL_ATR_MULT
                risk  = sl - entry
                if risk <= 0:
                    continue
                tp = entry - RR_RATIO * risk
                return {
                    "direction":  "sell",
                    "entry":      round(entry, 4),
                    "sl":         round(sl, 4),
                    "tp":         round(tp, 4),
                    "sl_dist":    round(risk, 4),
                    "natural_rr": RR_RATIO,
                    "signal_bar": str(ts),
                    "prev_high":  round(prev_high, 4),
                    "atr":        round(atr, 4),
                    "ema_bias":   "DOWN",
                }

    return None


def in_session() -> bool:
    """True if current ET time is within RTH (9:30-15:30) on a weekday."""
    now = datetime.now(ET)
    if now.weekday() >= 5:
        return False
    h = now.hour + now.minute / 60
    return (RTH_START_H + RTH_START_M / 60) <= h <= (RTH_END_H + RTH_END_M / 60)
