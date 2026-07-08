"""
Paper trade journal — SQLite backend.
Single trade per day. P&L uses fixed-fractional risk on current equity.
"""
import json, logging, os, sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone

log = logging.getLogger("trader")

STARTING_CAPITAL = float(os.getenv("STARTING_CAPITAL", "1000.0"))
RISK_PCT         = float(os.getenv("RISK_PCT", "0.02"))
RR_RATIO         = float(os.getenv("RR_RATIO", "2.0"))
DB_PATH          = os.getenv("DB_PATH", "/data/trades.db")


@dataclass
class PaperTrade:
    id: int
    direction: str
    entry: float
    sl: float
    tp: float
    risk_amount: float


@contextmanager
def _db():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) if os.path.dirname(DB_PATH) else ".", exist_ok=True)
    with _db() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS trades (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                direction   TEXT NOT NULL,
                entry       REAL NOT NULL,
                sl          REAL NOT NULL,
                tp          REAL NOT NULL,
                risk_amount REAL NOT NULL,
                open_time   TEXT NOT NULL,
                close_time  TEXT,
                close_price REAL,
                pnl         REAL,
                status      TEXT DEFAULT 'open',
                signal_meta TEXT
            );
            CREATE TABLE IF NOT EXISTS equity_log (
                id     INTEGER PRIMARY KEY AUTOINCREMENT,
                ts     TEXT NOT NULL,
                equity REAL NOT NULL,
                event  TEXT
            );
        """)
    log.info("DB initialised at %s", DB_PATH)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_equity() -> float:
    with _db() as con:
        row = con.execute("SELECT equity FROM equity_log ORDER BY id DESC LIMIT 1").fetchone()
        return float(row["equity"]) if row else STARTING_CAPITAL


def _log_equity(equity: float, event: str):
    with _db() as con:
        con.execute("INSERT INTO equity_log (ts, equity, event) VALUES (?,?,?)",
                    (_now(), equity, event))


def has_open_trade() -> bool:
    with _db() as con:
        row = con.execute("SELECT id FROM trades WHERE status='open' LIMIT 1").fetchone()
        return row is not None


def traded_today() -> bool:
    today = date.today().isoformat()
    with _db() as con:
        row = con.execute(
            "SELECT id FROM trades WHERE date(open_time) = ? LIMIT 1", (today,)
        ).fetchone()
        return row is not None


def get_open_trade() -> dict | None:
    with _db() as con:
        row = con.execute("SELECT * FROM trades WHERE status='open' LIMIT 1").fetchone()
        return dict(row) if row else None


def migrate_open_trade_scale():
    """One-time instrument migration (2026-07-08): SYMBOL switched SPY -> ^GSPC
    (S&P 500 index, ~10x SPY price scale) because the user cannot trade SPY
    (UK PRIIPs) and the tradeable venue is the SP500 index CFD.

    Any trade opened under SPY has entry/sl/tp in SPY units; against ^GSPC bars
    it would instantly fake-fill. Rescale price fields by the live GSPC/SPY
    ratio. R-math is invariant (risk_amount untouched; pnl = risk * R). Runs on
    every startup but is a no-op unless an open trade has entry < 2000 while
    SYMBOL is an index (^GSPC price ~7500, SPY ~750)."""
    symbol = os.getenv("SYMBOL", "SPY")
    if not symbol.startswith("^"):
        return
    trade = get_open_trade()
    if trade is None or trade["entry"] >= 2000:
        return
    try:
        import yfinance as yf
        spy  = yf.download("SPY", period="5d", interval="1d", progress=False, auto_adjust=True)
        gspc = yf.download(symbol, period="5d", interval="1d", progress=False, auto_adjust=True)
        ratio = float(gspc["Close"].iloc[-1].iloc[0] if hasattr(gspc["Close"].iloc[-1], "iloc") else gspc["Close"].iloc[-1]) / \
                float(spy["Close"].iloc[-1].iloc[0] if hasattr(spy["Close"].iloc[-1], "iloc") else spy["Close"].iloc[-1])
    except Exception as e:
        log.error("Instrument migration: ratio fetch failed (%s) — leaving trade untouched", e)
        return
    if not (8.0 < ratio < 12.0):
        log.error("Instrument migration: implausible GSPC/SPY ratio %.4f — aborting", ratio)
        return
    with _db() as con:
        con.execute(
            "UPDATE trades SET entry = entry*?, sl = sl*?, tp = tp*?, "
            "signal_meta = COALESCE(signal_meta,'') || ? WHERE id = ?",
            (ratio, ratio, ratio,
             json.dumps({"migrated": f"SPY->{symbol} x{ratio:.4f} 2026-07-08"}),
             trade["id"]))
    log.warning("Instrument migration: open trade #%d rescaled SPY->%s x%.4f "
                "(entry %.2f -> %.2f)", trade["id"], symbol, ratio,
                trade["entry"], trade["entry"] * ratio)


def open_trade(sig: dict) -> PaperTrade:
    equity      = get_equity()
    risk_amount = equity * RISK_PCT
    with _db() as con:
        cur = con.execute(
            """INSERT INTO trades
               (direction, entry, sl, tp, risk_amount, open_time, signal_meta, status)
               VALUES (?,?,?,?,?,?,?,?)""",
            (sig["direction"], sig["entry"], sig["sl"], sig["tp"],
             risk_amount, _now(), json.dumps(sig), "open"),
        )
        trade_id = cur.lastrowid
    _log_equity(equity, f"trade_open:{trade_id}")
    log.info("Trade opened #%d %s entry=%.4f sl=%.4f tp=%.4f risk=$%.2f",
             trade_id, sig["direction"], sig["entry"], sig["sl"], sig["tp"], risk_amount)
    return PaperTrade(id=trade_id, direction=sig["direction"],
                      entry=sig["entry"], sl=sig["sl"], tp=sig["tp"],
                      risk_amount=risk_amount)


def check_and_close(bar_high: float, bar_low: float) -> dict | None:
    """Check latest bar against open trade. Returns close_event dict or None."""
    trade = get_open_trade()
    if trade is None:
        return None

    direction   = trade["direction"]
    tp          = trade["tp"]
    sl          = trade["sl"]
    risk_amount = trade["risk_amount"]
    hit         = None

    if direction == "buy":
        if bar_high >= tp:
            hit = ("won", tp, +risk_amount * RR_RATIO)
        elif bar_low <= sl:
            hit = ("lost", sl, -risk_amount)
    else:
        if bar_low <= tp:
            hit = ("won", tp, +risk_amount * RR_RATIO)
        elif bar_high >= sl:
            hit = ("lost", sl, -risk_amount)

    if hit is None:
        return None

    status, close_price, pnl = hit
    new_equity = get_equity() + pnl

    with _db() as con:
        con.execute(
            """UPDATE trades
               SET close_time=?, close_price=?, pnl=?, status=?
               WHERE id=?""",
            (_now(), close_price, round(pnl, 4), status, trade["id"]),
        )
    _log_equity(new_equity, f"trade_close:{trade['id']}:{status}")
    log.info("Trade closed #%d %s pnl=$%.2f equity=$%.2f",
             trade["id"], status, pnl, new_equity)

    return {
        "id":          trade["id"],
        "direction":   direction,
        "entry":       trade["entry"],
        "close_price": close_price,
        "pnl":         round(pnl, 4),
        "status":      status,
        "equity":      round(new_equity, 4),
    }


def get_all_trades() -> list[dict]:
    with _db() as con:
        rows = con.execute(
            "SELECT * FROM trades WHERE status != 'open' ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_equity_history() -> list[dict]:
    with _db() as con:
        rows = con.execute("SELECT ts, equity, event FROM equity_log ORDER BY id").fetchall()
        return [dict(r) for r in rows]


def get_stats() -> dict:
    trades = get_all_trades()
    if not trades:
        return {"total": 0, "wins": 0, "losses": 0, "win_rate": 0.0,
                "profit_factor": 0.0, "expectancy": 0.0, "total_pnl": 0.0}
    wins   = [t for t in trades if t["status"] == "won"]
    losses = [t for t in trades if t["status"] == "lost"]
    gross_win  = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    total_pnl  = sum(t["pnl"] for t in trades if t["pnl"] is not None)
    n = len(trades)
    return {
        "total":         n,
        "wins":          len(wins),
        "losses":        len(losses),
        "win_rate":      round(len(wins) / n * 100, 1) if n else 0.0,
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else 999.0,
        "expectancy":    round(total_pnl / n, 4) if n else 0.0,
        "total_pnl":     round(total_pnl, 4),
    }
