"""Telegram notifications — always silent-fail."""
import logging, os
import requests

log = logging.getLogger("notify")

TOKEN   = os.getenv("TELEGRAM_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")


def _send(text: str):
    if not TOKEN or not CHAT_ID:
        log.debug("Telegram not configured")
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": text, "parse_mode": "Markdown"},
            timeout=10,
        )
    except Exception as e:
        log.debug("Telegram error: %s", e)


def bot_started(equity: float):
    try:
        risk = f"{float(os.getenv('RISK_PCT', '0.02')) * 100:.1f}"
    except ValueError:
        risk = "?"
    _send(
        f"*[Wyckoff Intra-Day STARTED]*\n"
        f"Paper bot live on Railway\n"
        f"Capital: `${equity:,.2f}`  Risk: `{risk}%`\n"
        f"Session: `RTH 9:30-15:30 ET, skip 12-14 lunch`\n"
        f"Signal: Prev-day H/L reversal + EMA10 bias\n"
        f"Backtest: Sharpe 2.63 | CAGR 48% | DD -8% | 6.3yr"
    )


def trade_opened(sig: dict, risk_amount: float):
    direction = "LONG" if sig["direction"] == "buy" else "SHORT"
    emoji     = "+" if sig["direction"] == "buy" else "-"
    _send(
        f"*[Wyckoff {direction} ENTERED]*\n"
        f"Entry: `${sig['entry']:.2f}`\n"
        f"SL:    `${sig['sl']:.2f}` ({emoji}${abs(sig['entry'] - sig['sl']):.2f})\n"
        f"TP:    `${sig['tp']:.2f}` (RR {sig.get('natural_rr', 2.0):.1f})\n"
        f"Risk:  `${risk_amount:.2f}`\n"
        f"Bias:  `{sig.get('ema_bias','?')}`  ATR: `${sig.get('atr', 0):.2f}`"
    )


def trade_closed(event: dict, equity: float):
    result  = "WON" if event["status"] == "won" else "LOST"
    emoji   = "✅" if event["status"] == "won" else "❌"
    pnl_str = f"+${event['pnl']:.2f}" if event["pnl"] >= 0 else f"-${abs(event['pnl']):.2f}"
    _send(
        f"{emoji} *[Wyckoff Trade {result}]*\n"
        f"P&L:   `{pnl_str}`\n"
        f"Entry: `${event['entry']:.2f}` → Close: `${event['close_price']:.2f}`\n"
        f"Equity: `${equity:,.2f}`"
    )


def daily_summary(stats: dict, equity: float, start_capital: float):
    ret_pct = (equity - start_capital) / start_capital * 100
    _send(
        f"*[Wyckoff Daily Summary]*\n"
        f"Equity: `${equity:,.2f}` ({ret_pct:+.1f}%)\n"
        f"Trades: `{stats['total']}` | W/L: `{stats['wins']}/{stats['losses']}`\n"
        f"WR: `{stats['win_rate']}%`  PF: `{stats['profit_factor']}`\n"
        f"Expectancy: `${stats['expectancy']:.2f}`"
    )
