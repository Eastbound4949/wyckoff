"""
Wyckoff Intra-Day — Streamlit Dashboard (read-only).
Bot logic lives in worker.py. This file only reads SQLite + displays data.
"""
import os
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import strategy
import trader

BOT_NAME       = "Wyckoff Intra-Day"
START_CAPITAL  = float(os.getenv("STARTING_CAPITAL", "1000.0"))
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL_SEC", "300"))


def _render_header(equity: float, stats: dict):
    pnl    = equity - START_CAPITAL
    ret    = pnl / START_CAPITAL * 100
    st.title(f"{BOT_NAME} — Paper Trader")
    st.caption("SPY | Prev-day H/L Reversal + EMA10 Daily Bias | RTH 9:30-15:30 ET")
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Equity",        f"${equity:,.2f}",          f"{ret:+.1f}%")
    c2.metric("Trades W/L",    f"{stats['wins']}/{stats['losses']}")
    c3.metric("Win Rate",      f"{stats['win_rate']:.1f}%")
    c4.metric("Profit Factor", f"{stats['profit_factor']:.2f}")
    c5.metric("Expectancy",    f"${stats['expectancy']:.2f}")
    c6.metric("Total P&L",     f"${stats['total_pnl']:.2f}")


def _render_open_position():
    open_trade = trader.get_open_trade()
    st.subheader("Open Position")
    if open_trade is None:
        st.info("No open trade")
        return
    d   = open_trade["direction"].upper()
    ep  = open_trade["entry"]
    sl  = open_trade["sl"]
    tp  = open_trade["tp"]
    rsk = open_trade["risk_amount"]
    cur = strategy.get_latest_price()
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Direction", d)
    c2.metric("Entry",     f"${ep:.2f}")
    c3.metric("SL",        f"${sl:.2f}")
    c4.metric("TP",        f"${tp:.2f}")
    c5.metric("Risk $",    f"${rsk:.2f}")
    if cur:
        unreal = (cur - ep) * rsk / abs(ep - sl) if d == "BUY" else (ep - cur) * rsk / abs(ep - sl)
        st.metric("Unrealised P&L", f"${unreal:.2f}", f"Current: ${cur:.2f}")
    if open_trade.get("signal_meta"):
        import json
        try:
            meta = json.loads(open_trade["signal_meta"])
            with st.expander("Signal Details"):
                st.json(meta)
        except Exception:
            pass


@st.cache_data(ttl=30)
def _load_trades():
    return trader.get_all_trades()


@st.cache_data(ttl=30)
def _load_equity_history():
    return trader.get_equity_history()


def _render_equity_chart():
    st.subheader("Equity Curve")
    hist = _load_equity_history()
    if not hist:
        st.caption("No equity data yet")
        return
    df = pd.DataFrame(hist)
    df["ts"] = pd.to_datetime(df["ts"])
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=df["ts"], y=df["equity"],
        mode="lines", line=dict(color="#4A90E2", width=2), name="Equity"
    ))
    fig.add_hline(y=START_CAPITAL, line_dash="dash",
                  line_color="gray", annotation_text=f"Start ${START_CAPITAL:,.0f}")
    fig.update_layout(
        template="plotly_dark", height=350,
        margin=dict(l=0, r=0, t=30, b=0),
        xaxis_title=None, yaxis_title="Equity ($)",
        showlegend=False,
    )
    st.plotly_chart(fig, use_container_width=True)


def _render_trade_history():
    st.subheader("Trade History")
    trades = _load_trades()
    if not trades:
        st.caption("No closed trades yet")
        return
    df = pd.DataFrame(trades)[["open_time", "close_time", "direction",
                                 "entry", "close_price", "pnl", "status"]]
    df["open_time"]  = pd.to_datetime(df["open_time"]).dt.strftime("%Y-%m-%d %H:%M")
    df["close_time"] = pd.to_datetime(df["close_time"]).dt.strftime("%Y-%m-%d %H:%M")

    def _row_color(row):
        bg = "#1a3a1a" if row["status"] == "won" else "#3a1a1a"
        return [f"background-color:{bg}"] * len(row)

    styled = df.style.apply(_row_color, axis=1).format(
        {"entry": "${:.2f}", "close_price": "${:.2f}", "pnl": "${:.2f}"}
    )
    st.dataframe(styled, use_container_width=True)


def _render_config():
    with st.expander("Strategy Config & Backtest Summary"):
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Strategy Params**")
            st.code(f"""
Symbol       : {os.getenv('SYMBOL','SPY')}
RR Ratio     : {os.getenv('RR_RATIO','2.0')}
Touch Buffer : {os.getenv('TOUCH_BUFFER','0.002')} (0.2%)
SL ATR Mult  : {os.getenv('SL_ATR_MULT','1.0')}
EMA Period   : {os.getenv('EMA_PERIOD','10')}
Risk %       : {float(os.getenv('RISK_PCT','0.02')) * 100:.1f}%
Session      : RTH 9:30-15:30 ET
Lunch skip   : 12:00-14:00 ET
""")
        with c2:
            st.markdown("**Backtest Results (6.3yr Feb 2020–May 2026)**")
            st.code("""
Sharpe    : 5.32
CAGR      : 47.8%
Max DD    : -8.1%
Win Rate  : 61%
Trades/yr : 69
All 7 years profitable incl 2020/2022
""")


def main():
    st.set_page_config(page_title=BOT_NAME, page_icon="📈", layout="wide")
    st.markdown(
        '<meta http-equiv="refresh" content="120">',
        unsafe_allow_html=True,
    )

    equity = trader.get_equity()
    stats  = trader.get_stats()

    _render_header(equity, stats)
    st.divider()

    col_left, col_right = st.columns([2, 1])
    with col_left:
        _render_equity_chart()
        _render_trade_history()
    with col_right:
        _render_open_position()
        st.divider()
        _render_config()

    # Footer
    from datetime import datetime
    import pytz
    et  = pytz.timezone("America/New_York")
    now = datetime.now(et)
    in_sess = strategy.in_session()
    status  = "🟢 Session Active" if in_sess else "🔴 Outside Session"
    st.caption(f"{status} | ET: {now.strftime('%H:%M:%S')} | Refresh: {CHECK_INTERVAL}s")


if __name__ == "__main__":
    main()
