"""Quick scan: a lighter version of the real-time scanner that runs on GitHub Actions.

Each run (every 5-15 minutes during market hours) it takes one snapshot of every stock priced
MIN_PRICE..MAX_PRICE and alerts on:
  - big moves: crossing +15% / +20% / +40% from yesterday's close (PCT_CHANGE_LEVELS)
  - jumps: up JUMP_PCT_SINCE_LAST % or more since the previous quick scan
  - volume surges: today's volume far above normal for this time of day, with the price up

What it remembers between runs is saved in state/quickscan.json.

Run with:  python -m alertbot.quickscan
"""
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config, discord, halts, scorecard
from .alpaca import Alpaca, last_price, prev_close
from .scanner import FOOTER, parse_ts, scan_snapshots

log = logging.getLogger("quickscan")

STATE_PATH = os.environ.get("ALERTBOT_QUICKSCAN_STATE", os.path.join("state", "quickscan.json"))
CHECKS_STATE_PATH = os.path.join("state", "state.json")  # read-only here: catalysts + dilution notes
NY = ZoneInfo("America/New_York")
SESSION_MINUTES = 390  # 9:30 AM to 4:00 PM Eastern
MAX_ALERTS_PER_RUN = 20
QUICK_FOOTER = FOOTER + " Checked every few minutes, not live."


def load_state(path=STATE_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state, path=STATE_PATH):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, separators=(",", ":"), sort_keys=True)


def session_fraction(clock, now):
    """How far through today's regular session we are, from 0.05 to 1."""
    close = parse_ts(clock.get("next_close"))
    if not close:
        return 1.0
    elapsed = SESSION_MINUTES - (close - now).total_seconds() / 60
    return max(0.05, min(1.0, elapsed / SESSION_MINUTES))


def evaluate(stocks, state, day, fraction):
    """Pure logic. stocks = {sym: (name, snapshot)}. Updates state in place, returns alert dicts."""
    if state.get("day") != day:
        halts = state.get("halts")
        state.clear()
        state["day"] = day
        if halts is not None:
            state["halts"] = halts
    levels_hit = state.setdefault("levels", {})
    surged = set(state.setdefault("surged", []))
    last_prices = state.get("last_prices", {})
    new_prices = {}
    alerts = []

    for sym, (name, snap) in stocks.items():
        price, pc = last_price(snap), prev_close(snap)
        if not price:
            continue
        new_prices[sym] = round(price, 4)
        pct = (price - pc) / pc * 100 if pc else None
        base = {"symbol": sym, "name": name, "price": price, "pct_today": pct}

        # 1. crossed a % level from yesterday's close
        if pct is not None:
            crossed = [lvl for lvl in config.PCT_CHANGE_LEVELS if pct >= lvl]
            if crossed and crossed[-1] > levels_hit.get(sym, float("-inf")):
                levels_hit[sym] = crossed[-1]
                alerts.append({**base, "type": "big_move"})
                continue  # one alert per stock per run is plenty

        # 2. jumped since the previous run
        before = last_prices.get(sym)
        if before:
            jump = (price - before) / before * 100
            if jump >= config.JUMP_PCT_SINCE_LAST:
                alerts.append({**base, "type": "jump", "jump": jump, "before": before})
                continue

        # 3. heavy volume for this time of day, price up
        vol = float((snap.get("dailyBar") or {}).get("v") or 0)
        prev_vol = float((snap.get("prevDailyBar") or {}).get("v") or 0)
        if sym not in surged and vol >= config.MIN_DAY_VOLUME and pct is not None and pct >= config.MIN_SURGE_PCT_TODAY:
            expected = max(prev_vol * fraction, 1)
            ratio = vol / expected
            if ratio >= config.VOLUME_SURGE_MULTIPLIER:
                surged.add(sym)
                alerts.append({**base, "type": "surge", "volume": vol, "ratio": ratio})

    state["surged"] = sorted(surged)
    state["last_prices"] = new_prices
    return alerts


def context_fields(sym, notes, now=None):
    """'Catalyst confirmed' and dilution notes for a symbol, from what the scheduled checks found."""
    now = now or datetime.now(timezone.utc)
    fields, tags = [], []
    since = (now.astimezone(NY) - timedelta(days=1)).strftime("%Y-%m-%d")
    cats = [c for c in (notes.get("catalysts") or {}).get(sym, []) if c.get("day", "") >= since]
    if cats:
        tags.append("✅ catalyst")
        fields.append(("✅ Catalyst confirmed", "\n".join(f"{c['what']} ({c['day']})" for c in cats[-3:]), False))
    else:
        fields.append(("Catalyst", "No news or filing found yet. Moves without news often fade fast.", False))
    dil = (notes.get("dilution") or {}).get(sym)
    if dil:
        tags.append("⚠️ dilution")
        fields.append(("⚠️ Dilution risk", f"{dil['what']} ({dil['day']})", False))
    return fields, tags


def format_alert(a, notes=None, now=None):
    sym = a["symbol"]
    chart = f"https://www.tradingview.com/chart/?symbol={sym}"
    today = f"{a['pct_today']:+.1f}%" if a.get("pct_today") is not None else "n/a"
    fields = [("Price", f"${a['price']:.4g}", True), ("Change today", today, True)]
    if a["type"] == "big_move":
        title, color = f"🚀 ${sym} is up {a['pct_today']:.0f}% today", discord.GREEN
    elif a["type"] == "jump":
        title, color = f"⚡ ${sym} jumped {a['jump']:.0f}% since last check", discord.ORANGE
        fields.append(("Previous check", f"${a['before']:.4g}", True))
    else:
        title, color = f"📊 ${sym} heavy volume ({a['ratio']:.0f}x normal so far today)", discord.ORANGE
        fields.append(("Volume today (IEX)", f"{a['volume']:,.0f}", True))
    extra, tags = context_fields(sym, notes or {}, now)
    if tags:
        title += " · " + " ".join(tags)
    return dict(title=title, description=a.get("name", ""), fields=fields + extra, color=color, url=chart,
                footer=QUICK_FOOTER)


def format_halt(kind, h, stock, notes=None, now=None):
    sym = h.get("IssueSymbol")
    name, snap = stock
    price, pc = last_price(snap), prev_close(snap)
    pct = (price - pc) / pc * 100 if price and pc else None
    reason = halts.reason_text(h.get("ReasonCode"))
    if kind == "halted":
        title, color = f"⏸️ ${sym} HALTED ({h.get('ReasonCode') or '?'})", discord.GREY
    else:
        title, color = f"⏯️ ${sym} trading resumes", discord.PURPLE
    fields = [
        ("Reason", reason, False),
        ("Last price", f"${price:.4g}" if price else "n/a", True),
        ("Change today", f"{pct:+.1f}%" if pct is not None else "n/a", True),
        ("Halted at (ET)", f"{h.get('HaltDate', '')} {h.get('HaltTime', '')}".strip(), True),
    ]
    if h.get("PauseThresholdPrice"):
        fields.append(("Pause price", h["PauseThresholdPrice"], True))
    if h.get("ResumptionTradeTime"):
        fields.append(("Resumes (ET)", f"{h.get('ResumptionDate', '')} {h['ResumptionTradeTime']}".strip(), True))
    extra, tags = context_fields(sym, notes or {}, now)
    if tags:
        title += " · " + " ".join(tags)
    return dict(title=title, description=name, fields=fields + extra, color=color,
                url=f"https://www.tradingview.com/chart/?symbol={sym}", footer=QUICK_FOOTER)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.DISCORD_WEBHOOK_URL:
        sys.exit("DISCORD_WEBHOOK_URL is not set. Add it as a GitHub secret.")
    api = Alpaca()
    clock = api.clock()
    if not clock.get("is_open"):
        log.info("Market is closed. Nothing to do.")
        return
    now = datetime.now(timezone.utc)
    day = (clock.get("timestamp") or now.isoformat())[:10]
    state = load_state()
    first_today = state.get("day") != day

    stocks = scan_snapshots(api)
    alerts = evaluate(stocks, state, day, session_fraction(clock, now))
    alerts.sort(key=lambda a: a.get("pct_today") or 0, reverse=True)

    if first_today and config.DAILY_HEARTBEAT:
        discord.send(
            config.DISCORD_WEBHOOK_URL,
            "🟢 Quick scanner online",
            f"Market is open. Checking {len(stocks):,} stocks priced ${config.MIN_PRICE:.2f} to "
            f"${config.MAX_PRICE:.2f} every few minutes.",
            color=discord.GREY,
        )
    notes = load_json(CHECKS_STATE_PATH, {})
    score_log = load_json(scorecard.SCAN_LOG, [])

    # Trading halts (Nasdaq feed covers all U.S. exchanges)
    halt_events = []
    if config.HALT_ALERTS:
        try:
            halt_events = halts.check_halts(halts.fetch_halts(), state, stocks)
        except Exception:
            log.exception("Halt feed failed")
    for kind, h in halt_events[:MAX_ALERTS_PER_RUN]:
        sym = h["IssueSymbol"]
        if discord.send(config.DISCORD_WEBHOOK_URL, **format_halt(kind, h, stocks[sym], notes, now)) and kind != "halted":
            scorecard.record(score_log, sym, "halt_resumed", last_price(stocks[sym][1]), now)

    for a in alerts[:MAX_ALERTS_PER_RUN]:
        if discord.send(config.DISCORD_WEBHOOK_URL, **format_alert(a, notes, now)):
            scorecard.record(score_log, a["symbol"], a["type"], a["price"], now)
    if len(alerts) > MAX_ALERTS_PER_RUN:
        rest = ", ".join(f"${a['symbol']}" for a in alerts[MAX_ALERTS_PER_RUN:][:40])
        discord.send(config.DISCORD_WEBHOOK_URL, f"…and {len(alerts) - MAX_ALERTS_PER_RUN} more", rest, color=discord.GREY)

    # Scorecard: fill in prices 15 min / 1 hour / close after earlier alerts
    try:
        snaps = {sym: snap for sym, (_, snap) in stocks.items()}
        missing = [sym for sym in scorecard.pending_symbols(score_log) if sym not in snaps]
        if missing:
            snaps.update(api.snapshots(missing))
        scorecard.fill(score_log, snaps, now)
        save_state(score_log, scorecard.SCAN_LOG)
    except Exception:
        log.exception("Scorecard update failed")

    save_state(state)
    log.info("Scanned %d stocks, %d alerts, %d halt events", len(stocks), len(alerts), len(halt_events))


if __name__ == "__main__":
    main()
