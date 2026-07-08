"""
Wyckoff Intra-Day — Standalone bot worker.
Runs independently of Streamlit — starts at container launch via start.sh.
Checks every CHECK_INTERVAL_SEC seconds.
"""
import logging, os, signal, sys, time
from datetime import date

import notify
import strategy
import trader

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    force=True,
)
log = logging.getLogger("worker")

CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL_SEC", "300"))


def _tick():
    # ── 1. Always check SL/TP (even outside session) ─────────────────────────
    df_5m = strategy.fetch_5min()
    if df_5m is not None and not df_5m.empty:
        latest = df_5m.iloc[-1]
        event  = trader.check_and_close(float(latest["high"]), float(latest["low"]))
        if event:
            notify.trade_closed(event, trader.get_equity())
            return

    # ── 2. Session + daily-trade guard ───────────────────────────────────────
    if not strategy.in_session():
        return
    if trader.has_open_trade() or trader.traded_today():
        return

    # ── 3. Fetch data ─────────────────────────────────────────────────────────
    daily = strategy.fetch_daily()
    if daily is None or daily.empty:
        log.warning("Daily data unavailable")
        return

    trend = strategy.get_trend(daily)
    if trend is None:
        log.info("No trend signal")
        return

    levels = strategy.get_prev_levels(daily)
    if levels is None:
        return
    prev_high, prev_low = levels

    df_1h = strategy.fetch_1h()
    if df_1h is None or df_1h.empty:
        log.warning("1H data unavailable")
        return

    # ── 4. Scan today's bars for entry ───────────────────────────────────────
    sig = strategy.scan_today(df_1h, trend, prev_high, prev_low, date.today())
    if sig is None:
        log.info("No signal today yet | trend=%s prev_H=%.2f prev_L=%.2f",
                 trend, prev_high, prev_low)
        return

    # ── 5. Enter ──────────────────────────────────────────────────────────────
    trade = trader.open_trade(sig)
    notify.trade_opened(sig, trade.risk_amount)
    log.info("Signal: %s entry=%.4f sl=%.4f tp=%.4f",
             sig["direction"], sig["entry"], sig["sl"], sig["tp"])


def main():
    log.info("=" * 52)
    log.info("  Wyckoff Intra-Day Paper Bot — Worker Starting")
    log.info("  Symbol   : %s", os.getenv("SYMBOL", "SPY"))
    log.info("  Session  : RTH 9:30-15:30 ET (skip 12-14 lunch)")
    log.info("  Risk     : %.1f%%  RR: %s", float(os.getenv("RISK_PCT", "0.02")) * 100, os.getenv("RR_RATIO", "2.0"))
    log.info("  Interval : %ds", CHECK_INTERVAL)
    log.info("=" * 52)

    trader.init_db()
    trader.migrate_open_trade_scale()
    notify.bot_started(trader.get_equity())

    def _shutdown(signum, frame):
        log.info("Worker shutting down (signal %d)", signum)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    while True:
        try:
            _tick()
        except Exception as exc:
            log.exception("Tick error: %s", exc)
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
