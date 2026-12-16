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
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config, discord, halts, scorecard
from .alpaca import Alpaca, last_price, prev_close
from .context import context_fields, format_halt, load_json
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


def has_catalyst(sym, notes, now):
    since = (now.astimezone(NY) - timedelta(days=1)).strftime("%Y-%m-%d")
    return any(c.get("day", "") >= since for c in (notes.get("catalysts") or {}).get(sym, []))


def score_stock(pct, relvol, catalyst, dilution):
    """Higher = more worth an alert. Today's gain, how unusual the volume is, news, and dilution risk."""
    score = min(pct, 100) + 15 * math.log2(max(relvol, 1))
    if catalyst:
        score += 25
    if dilution:
        score -= 30
    return score


def evaluate(stocks, state, day, fraction, notes=None, now=None):
    """Pure logic. stocks = {sym: (name, snapshot)}. Updates state in place, returns alert dicts.

    "Top picks" rules: every run, each stock in range is scored; only stocks that pass the quality filters
    and score at least MIN_SCORE are alerted, best first, once per stock per day (plus one follow-up if it
    later crosses the top % level), and never more than MAX_PRICE_ALERTS_PER_DAY in a day.
    """
    notes = notes or {}
    now = now or datetime.now(timezone.utc)
    if state.get("day") != day:
        halts = state.get("halts")
        state.clear()
        state["day"] = day
        if halts is not None:
            state["halts"] = halts
    alerted = state.setdefault("alerted", {})  # sym -> % gain when first alerted
    followed = set(state.setdefault("followed_up", []))
    sent_today = state.get("sent_today", 0)
    last_prices = state.get("last_prices", {})
    top_level = max(config.PCT_CHANGE_LEVELS) if config.PCT_CHANGE_LEVELS else 40
    min_level = min(config.PCT_CHANGE_LEVELS) if config.PCT_CHANGE_LEVELS else 15
    new_prices, candidates = {}, []

    for sym, (name, snap) in stocks.items():
        price, pc = last_price(snap), prev_close(snap)
        if not price:
            continue
        new_prices[sym] = round(price, 4)
        if not pc or price < config.PICK_MIN_PRICE:
            continue
        pct = (price - pc) / pc * 100
        before = last_prices.get(sym)
        jump = (price - before) / before * 100 if before else 0
        if pct < min_level and jump < config.JUMP_PCT_SINCE_LAST:
            continue
        vol = float((snap.get("dailyBar") or {}).get("v") or 0)
        prev_vol = float((snap.get("prevDailyBar") or {}).get("v") or 0)
        if vol * price < config.MIN_IEX_DOLLAR_VOLUME:
            continue  # too thinly traded to get in and out
        relvol = vol / max(prev_vol * fraction, 1)

        follow_up = sym in alerted and sym not in followed and pct >= top_level > alerted[sym]
        if sym in alerted and not follow_up:
            continue
        catalyst = has_catalyst(sym, notes, now)
        dilution = sym in (notes.get("dilution") or {})
        score = score_stock(pct, relvol, catalyst, dilution)
        if score < config.MIN_SCORE:
            continue
        kind = "jump" if jump >= config.JUMP_PCT_SINCE_LAST else ("surge" if relvol >= config.VOLUME_SURGE_MULTIPLIER else "big_move")
        candidates.append({
            "symbol": sym, "name": name, "price": price, "pct_today": pct, "type": kind, "score": score,
            "relvol": relvol, "volume": vol, "ratio": relvol, "jump": jump, "before": before,
            "catalyst": catalyst, "dilution": dilution, "follow_up": follow_up,
        })

    candidates.sort(key=lambda a: a["score"], reverse=True)
    # Pace the daily budget so the open doesn't use it all: 30% available at the open, 100% by the close
    allowed = math.ceil(config.MAX_PRICE_ALERTS_PER_DAY * (0.3 + 0.7 * fraction))
    picks = candidates[: max(0, min(allowed, config.MAX_PRICE_ALERTS_PER_DAY) - sent_today)]
    for a in picks:
        if a["follow_up"]:
            followed.add(a["symbol"])
        else:
            alerted[a["symbol"]] = round(a["pct_today"], 1)
    state["sent_today"] = sent_today + len(picks)
    state["followed_up"] = sorted(followed)
    state["last_prices"] = new_prices
    return picks


def format_alert(a, notes=None, now=None):
    sym = a["symbol"]
    chart = f"https://www.tradingview.com/chart/?symbol={sym}"
    today = f"{a['pct_today']:+.1f}%" if a.get("pct_today") is not None else "n/a"
    fields = [("Price", f"${a['price']:.4g}", True), ("Change today", today, True)]
    if a.get("follow_up"):
        title, color = f"🔁 ${sym} still running: now up {a['pct_today']:.0f}% today", discord.GREEN
    elif a["type"] == "big_move":
        title, color = f"🚀 ${sym} is up {a['pct_today']:.0f}% today", discord.GREEN
    elif a["type"] == "jump":
        title, color = f"⚡ ${sym} jumped {a['jump']:.0f}% since last check", discord.ORANGE
        fields.append(("Previous check", f"${a['before']:.4g}", True))
    else:
        title, color = f"📊 ${sym} heavy volume ({a['ratio']:.0f}x normal so far today)", discord.ORANGE
        fields.append(("Volume today (IEX)", f"{a['volume']:,.0f}", True))
    if a.get("score") is not None:
        fields.append(("Score", f"{a['score']:.0f} (volume {a.get('relvol', 0):.1f}x normal for this time of day)", False))
    extra, tags = context_fields(sym, notes or {}, now)
    if tags:
        title += " · " + " ".join(tags)
    return dict(title=title, description=a.get("name", ""), fields=fields + extra, color=color, url=chart,
                footer=QUICK_FOOTER)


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
    notes = load_json(CHECKS_STATE_PATH, {})
    alerts = evaluate(stocks, state, day, session_fraction(clock, now), notes, now)

    if first_today and config.DAILY_HEARTBEAT:
        discord.send(
            config.DISCORD_WEBHOOK_URL,
            "🟢 Quick scanner online",
            f"Market is open. Checking {len(stocks):,} stocks priced ${config.MIN_PRICE:.2f} to "
            f"${config.MAX_PRICE:.2f} every few minutes. Top picks only, at most "
            f"{config.MAX_PRICE_ALERTS_PER_DAY} price alerts today.",
            color=discord.GREY,
        )
    score_log = load_json(scorecard.SCAN_LOG, [])

    # Trading halts (Nasdaq feed covers all U.S. exchanges)
    halt_events = []
    if config.HALT_ALERTS:
        try:
            # Only halts of stocks that are up today (or already alerted) - those are the ones worth watching
            movers = {
                sym: v for sym, v in stocks.items()
                if sym in state.get("alerted", {})
                or ((p := last_price(v[1])) and (pc := prev_close(v[1])) and (p - pc) / pc * 100 >= config.HALT_MIN_PCT_TODAY)
            }
            halt_events = halts.check_halts(halts.fetch_halts(), state, movers)
        except Exception:
            log.exception("Halt feed failed")
    for kind, h in halt_events[:MAX_ALERTS_PER_RUN]:
        sym = h["IssueSymbol"]
        if discord.send(config.DISCORD_WEBHOOK_URL, **format_halt(kind, h, stocks[sym], notes, now, QUICK_FOOTER)) and kind != "halted":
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
