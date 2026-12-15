"""Real-time penny/small-cap scanner. Runs all day on the Oracle server.

Every SCAN_INTERVAL_SECONDS during market hours it:
  1. pulls a fresh snapshot (price, latest 1-minute bar) for every stock in the price range
  2. flags volume spikes and big % moves
  3. posts alerts to Discord

Run it with:  python -m alertbot.scanner
Send a test message with:  python -m alertbot.scanner --test
"""
import json
import logging
import os
import re
import sys
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from . import config, discord, halts, scorecard
from .alpaca import Alpaca, in_price_range, last_price, prev_close
from .context import NY, context_fields, fetch_notes, format_halt, load_json

log = logging.getLogger("scanner")

EXCHANGES = {"NASDAQ", "NYSE", "AMEX", "ARCA", "BATS"}
SKIP_NAME_RE = re.compile(r"\b(warrants?|units?|rights?)\b", re.IGNORECASE)
# Leveraged/inverse ETFs, ETNs and funds aren't penny stocks and swamp the alerts
FUND_NAME_RE = re.compile(
    r"\b(ETF|ETN|ETP|fund|leveraged|inverse|daily target|ultra ?pro|ultra ?short|[1-9](\.\d+)?x)\b", re.IGNORECASE
)
FOOTER = "Signal only, not a prediction. Free IEX data sees only part of all trading volume."


def parse_ts(value):
    """Parse Alpaca's RFC3339 timestamps (which may have nanoseconds) into aware datetimes."""
    if not value:
        return None
    value = value.replace("Z", "+00:00")
    if "." in value:
        head, rest = value.split(".", 1)
        frac = ""
        i = 0
        while i < len(rest) and rest[i].isdigit():
            frac += rest[i]
            i += 1
        value = f"{head}.{frac[:6].ljust(6, '0')}{rest[i:]}"
    return datetime.fromisoformat(value)


class SpikeDetector:
    """Pure logic: feed it snapshots, it returns alerts. No network calls, so it is easy to test."""

    def __init__(
        self,
        multiplier=None,
        min_volume=None,
        min_move_pct=None,
        pct_levels=None,
        cooldown_minutes=None,
        warmup_minutes=10,
        window_minutes=30,
    ):
        self.multiplier = config.VOLUME_SPIKE_MULTIPLIER if multiplier is None else multiplier
        self.min_volume = config.MIN_SPIKE_VOLUME if min_volume is None else min_volume
        self.min_move_pct = config.MIN_MOVE_PCT_5M if min_move_pct is None else min_move_pct
        self.pct_levels = sorted(config.PCT_CHANGE_LEVELS if pct_levels is None else pct_levels)
        self.cooldown = timedelta(minutes=config.ALERT_COOLDOWN_MINUTES if cooldown_minutes is None else cooldown_minutes)
        self.warmup = timedelta(minutes=warmup_minutes)
        self.window = timedelta(minutes=window_minutes)
        self.reset_day()

    def reset_day(self, now=None):
        self.started = now or datetime.now(timezone.utc)
        self.bars = {}  # symbol -> deque[(ts, volume, close)]
        self.last_bar_ts = {}
        self.last_spike_alert = {}
        self.pct_level_alerted = {}

    def update(self, symbol, snap, now=None):
        now = now or datetime.now(timezone.utc)
        alerts = []
        price = last_price(snap)
        pc = prev_close(snap)

        # --- 1. Big move from yesterday's close (alerts at +15%, +20%, +40% by default) ---
        if price and pc and self.pct_levels:
            pct = (price - pc) / pc * 100
            crossed = [lvl for lvl in self.pct_levels if pct >= lvl]
            if crossed and crossed[-1] > self.pct_level_alerted.get(symbol, float("-inf")):
                self.pct_level_alerted[symbol] = crossed[-1]
                alerts.append({"type": "big_move", "symbol": symbol, "price": price, "pct_today": pct})

        # --- 2. One-minute volume spike with rising price ---
        bar = snap.get("minuteBar") or {}
        ts = parse_ts(bar.get("t"))
        if not ts or self.last_bar_ts.get(symbol) == ts:
            return alerts
        self.last_bar_ts[symbol] = ts
        history = self.bars.setdefault(symbol, deque())
        vol = float(bar.get("v") or 0)
        close = float(bar.get("c") or 0)
        open_ = float(bar.get("o") or 0)

        fresh = now - ts <= timedelta(minutes=3)
        watched = now - self.started
        if fresh and watched >= self.warmup and vol >= self.min_volume and close >= open_ > 0:
            window_start = ts - self.window
            past = [v for t, v, _ in history if window_start <= t < ts]
            minutes = min(self.window, watched).total_seconds() / 60
            baseline = sum(past) / max(minutes, 1)
            ratio = vol / max(baseline, 1)
            ref = None
            for t, _, c in reversed(history):
                if t <= ts - timedelta(minutes=4):
                    ref = c
                    break
            if ref is None:
                ref = open_
            move = (close - ref) / ref * 100 if ref else 0
            last_alert = self.last_spike_alert.get(symbol)
            cooled = last_alert is None or now - last_alert >= self.cooldown
            if ratio >= self.multiplier and move >= self.min_move_pct and cooled:
                self.last_spike_alert[symbol] = now
                alerts.append(
                    {
                        "type": "volume_spike",
                        "symbol": symbol,
                        "price": price or close,
                        "minute_volume": vol,
                        "avg_minute_volume": baseline,
                        "ratio": ratio,
                        "move_5m": move,
                        "pct_today": ((price or close) - pc) / pc * 100 if pc else None,
                    }
                )

        history.append((ts, vol, close))
        cutoff = ts - timedelta(minutes=60)
        while history and history[0][0] < cutoff:
            history.popleft()
        return alerts


def format_alert(alert, names, notes=None, now=None):
    msg = _format_alert(alert, names)
    extra, tags = context_fields(alert["symbol"], notes or {}, now)
    if tags:
        msg["title"] += " · " + " ".join(tags)
    msg["fields"] = msg["fields"] + extra
    return msg


def _format_alert(alert, names):
    sym = alert["symbol"]
    name = names.get(sym, "")
    chart = f"https://www.tradingview.com/chart/?symbol={sym}"
    today = alert.get("pct_today")
    today_txt = f"{today:+.1f}%" if today is not None else "n/a"
    if alert["type"] == "big_move":
        return dict(
            title=f"🚀 ${sym} is up {today:.0f}% today",
            description=name,
            fields=[("Price", f"${alert['price']:.4g}", True), ("Change today", today_txt, True)],
            color=discord.GREEN,
            url=chart,
            footer=FOOTER,
        )
    return dict(
        title=f"📊 ${sym} volume spike ({alert['ratio']:.0f}x normal)",
        description=name,
        fields=[
            ("Price", f"${alert['price']:.4g}", True),
            ("Last ~5 min", f"{alert['move_5m']:+.1f}%", True),
            ("Change today", today_txt, True),
            ("1-min volume (IEX)", f"{alert['minute_volume']:,.0f}", True),
            ("Avg per minute", f"{alert['avg_minute_volume']:,.0f}", True),
        ],
        color=discord.ORANGE,
        url=chart,
        footer=FOOTER,
    )


def scan_snapshots(api):
    """Snapshots of all active, tradable US stocks on major exchanges priced in [MIN_PRICE, MAX_PRICE].

    Returns {symbol: (company name, snapshot)}.
    """
    candidates = {}
    for a in api.assets():
        if not a.get("tradable") or a.get("exchange") not in EXCHANGES:
            continue
        sym, name = a.get("symbol", ""), a.get("name") or ""
        if not sym or "/" in sym or "." in sym:
            continue
        if config.SKIP_WARRANTS_UNITS_RIGHTS and SKIP_NAME_RE.search(name):
            continue
        if config.SKIP_FUNDS and FUND_NAME_RE.search(name):
            continue
        candidates[sym] = name
    log.info("Checking prices for %d listed stocks...", len(candidates))
    out = {}
    for sym, snap in api.snapshots(candidates.keys()).items():
        ref = prev_close(snap) or last_price(snap)
        if in_price_range(ref):
            out[sym] = (candidates[sym], snap)
    return out


def build_universe(api):
    universe = {sym: name for sym, (name, _) in scan_snapshots(api).items()}
    log.info("Watching %d stocks priced $%.2f-$%.2f", len(universe), config.MIN_PRICE, config.MAX_PRICE)
    return universe


def send_test():
    ok = discord.send(
        config.DISCORD_WEBHOOK_URL,
        "✅ Penny scanner test message",
        "If you can read this, the scanner can post to this channel.",
        color=discord.GREEN,
    )
    print("Test message sent." if ok else "Test message FAILED. Check DISCORD_WEBHOOK_URL.")
    return ok


DATA_DIR = "data"  # server-only files (not in git)
SCORELOG_PATH = os.path.join(DATA_DIR, "scorelog_scan.json")
META_PATH = os.path.join(DATA_DIR, "scanner_meta.json")


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, path)


class Extras:
    """Halt alerts, catalyst/dilution notes and the scorecard, run alongside the main scan."""

    def __init__(self, api):
        self.api = api
        self.notes, self.notes_at = {}, -1e9
        self.halt_state, self.halts_at = {}, -1e9
        self.score_log = load_json(SCORELOG_PATH, [])
        self.fill_at = -1e9
        self.meta = load_json(META_PATH, {})

    def refresh_notes(self):
        if not config.NOTES_URL or time.monotonic() - self.notes_at < 300:
            return
        self.notes_at = time.monotonic()
        try:
            self.notes = fetch_notes(config.NOTES_URL)
        except Exception as exc:
            log.warning("Could not load catalyst notes: %s", exc)

    def halts(self, stocks, now):
        """stocks = {sym: (name, snap)}. Nasdaq asks for at most one request per minute; we use 2 minutes."""
        if not config.HALT_ALERTS or time.monotonic() - self.halts_at < 120:
            return
        self.halts_at = time.monotonic()
        try:
            events = halts.check_halts(halts.fetch_halts(), self.halt_state, stocks)
        except Exception as exc:
            log.warning("Halt feed failed: %s", exc)
            return
        for kind, h in events[:20]:
            sym = h["IssueSymbol"]
            if discord.send(config.DISCORD_WEBHOOK_URL, **format_halt(kind, h, stocks[sym], self.notes, now)) and kind != "halted":
                self.record(sym, "halt_resumed", last_price(stocks[sym][1]), now)

    def record(self, sym, kind, price, now):
        scorecard.record(self.score_log, sym, kind, price, now)
        save_json(SCORELOG_PATH, self.score_log)

    def fill(self, snaps, now):
        if time.monotonic() - self.fill_at < 300:
            return
        self.fill_at = time.monotonic()
        try:
            snaps = dict(snaps)
            missing = [x for x in scorecard.pending_symbols(self.score_log) if x not in snaps]
            if missing:
                snaps.update(self.api.snapshots(missing))
            scorecard.fill(self.score_log, snaps, now)
            save_json(SCORELOG_PATH, self.score_log)
        except Exception as exc:
            log.warning("Scorecard update failed: %s", exc)

    def weekly_scorecard(self, now):
        """Friday after the close: post how each alert type did over the last 7 days."""
        ny = now.astimezone(NY)
        week = ny.strftime("%G-W%V")
        if ny.weekday() != 4 or (ny.hour, ny.minute) < (16, 15) or self.meta.get("scorecard_week") == week:
            return
        self.notes_at = -1e9
        self.refresh_notes()
        since = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        entries = self.score_log + list(self.notes.get("scorelog", []))
        discord.send(
            config.DISCORD_WEBHOOK_URL,
            "📈 Alert scorecard: last 7 days",
            scorecard.format_summary(scorecard.summarize(entries, since), 7),
            color=discord.BLUE,
            footer="Past results don't guarantee future ones. Use this to tune settings, not to predict.",
        )
        self.meta["scorecard_week"] = week
        save_json(META_PATH, self.meta)


def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.DISCORD_WEBHOOK_URL:
        sys.exit("DISCORD_WEBHOOK_URL is not set. See the setup guide.")
    api = Alpaca()
    detector = SpikeDetector()
    extras = Extras(api)
    universe, universe_day, errors, warned = {}, None, 0, False

    while True:
        loop_start = time.monotonic()
        try:
            clock = api.clock()
            if not clock.get("is_open"):
                extras.weekly_scorecard(datetime.now(timezone.utc))
                next_open = parse_ts(clock.get("next_open"))
                wait = 300
                if next_open:
                    wait = max(30, min(wait, (next_open - datetime.now(timezone.utc)).total_seconds()))
                log.info("Market closed. Next open %s. Sleeping %ds.", clock.get("next_open"), wait)
                time.sleep(wait)
                continue

            today = (clock.get("timestamp") or "")[:10]
            if today != universe_day:
                universe = build_universe(api)
                universe_day = today
                detector.reset_day()
                if config.DAILY_HEARTBEAT:
                    discord.send(
                        config.DISCORD_WEBHOOK_URL,
                        "🟢 Scanner online",
                        f"Market is open. Watching {len(universe):,} stocks priced "
                        f"${config.MIN_PRICE:.2f} to ${config.MAX_PRICE:.2f}, every minute.",
                        color=discord.GREY,
                    )

            extras.refresh_notes()
            snaps = api.snapshots(universe.keys())
            now = datetime.now(timezone.utc)
            sent = 0
            for sym, snap in snaps.items():
                for alert in detector.update(sym, snap, now):
                    if discord.send(config.DISCORD_WEBHOOK_URL, **format_alert(alert, universe, extras.notes, now)):
                        extras.record(sym, alert["type"], alert["price"], now)
                    sent += 1
            extras.halts({s: (universe.get(s, ""), snap) for s, snap in snaps.items()}, now)
            extras.fill(snaps, now)
            log.info("Scanned %d stocks, %d alerts, %.1fs", len(snaps), sent, time.monotonic() - loop_start)
            errors, warned = 0, False
        except Exception as exc:  # keep running no matter what; systemd also restarts us
            errors += 1
            log.exception("Scan failed (%d in a row): %s", errors, exc)
            if errors >= 10 and not warned:
                discord.send(
                    config.DISCORD_WEBHOOK_URL,
                    "⚠️ Scanner is having trouble",
                    f"The last {errors} scans failed. Latest error: {type(exc).__name__}: {str(exc)[:300]}",
                    color=discord.GREY,
                )
                warned = True
            time.sleep(min(60 * errors, 600))
            continue

        elapsed = time.monotonic() - loop_start
        time.sleep(max(5, config.SCAN_INTERVAL_SECONDS - elapsed))


if __name__ == "__main__":
    if "--test" in sys.argv:
        sys.exit(0 if send_test() else 1)
    run()
