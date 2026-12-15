"""Alert scorecard: remembers every alert, records the price 15 and 60 minutes later and at that day's close,
and posts a weekly summary of which alert types were actually followed by gains.

Weekly summary:  python -m alertbot.scorecard
"""
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

from . import config, discord
from .alpaca import Alpaca, last_price

log = logging.getLogger("scorecard")

SCAN_LOG = os.path.join("state", "scorelog_scan.json")
CHECKS_STATE = os.path.join("state", "state.json")
KEEP_DAYS = 35
LABELS = {
    "big_move": "🚀 Up 15/20/40% today",
    "jump": "⚡ Jump since last check",
    "volume_spike": "📊 1-minute volume spike",
    "surge": "📊 Heavy volume",
    "halt_resumed": "⏯️ Halt resumed",
    "filing": "📄 SEC filing",
    "dilution": "⚠️ Dilution filing",
    "news": "📰 News",
    "contract": "🏛️ Government contract",
}


def record(entries, sym, kind, price, now=None):
    if not price:
        return
    now = now or datetime.now(timezone.utc)
    entries.append({"sym": sym, "type": kind, "t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "p0": round(price, 4)})


def pending_symbols(entries):
    return sorted({e["sym"] for e in entries if "p60" not in e or "pclose" not in e})


def fill(entries, snaps, now=None):
    """Fill in later prices. snaps = {sym: snapshot}. Also prunes old entries (in place)."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=KEEP_DAYS)
    keep = []
    for e in entries:
        t = datetime.strptime(e["t"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if t < cutoff:
            continue
        keep.append(e)
        snap = snaps.get(e["sym"])
        if not snap:
            continue
        mins = (now - t).total_seconds() / 60
        price = last_price(snap)
        for key, lo, hi in (("p15", 15, 45), ("p60", 60, 105)):
            if key not in e and mins >= lo:
                e[key] = round(price, 4) if (price and mins <= hi) else None
        prev = snap.get("prevDailyBar") or {}
        # prevDailyBar is the last completed trading day; use its close only if it is the alert's own day
        prev_day, alert_day = prev.get("t", "")[:10], _trading_day(e["t"])
        if "pclose" not in e and prev_day and prev_day >= alert_day:
            e["pclose"] = round(float(prev["c"]), 4) if prev_day == alert_day and prev.get("c") else None
    entries[:] = keep
    return entries


def _trading_day(ts):
    """The New York trading date for a UTC timestamp (alerts after midnight UTC belong to the previous NY day)."""
    t = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")
    return (t - timedelta(hours=5)).strftime("%Y-%m-%d")


def _pct(e, key):
    v = e.get(key)
    return (v - e["p0"]) / e["p0"] * 100 if v and e.get("p0") else None


def summarize(entries, since):
    rows = {}
    for e in entries:
        if e["t"] < since:
            continue
        rows.setdefault(e["type"], []).append(e)
    out = []
    for kind, es in sorted(rows.items(), key=lambda kv: -len(kv[1])):
        stats = {"n": len(es)}
        for key in ("p15", "p60", "pclose"):
            vals = [p for p in (_pct(e, key) for e in es) if p is not None]
            stats[key] = (sum(vals) / len(vals), sum(v > 0 for v in vals) / len(vals) * 100, len(vals)) if vals else None
        closes = [(p, e["sym"]) for e in es if (p := _pct(e, "pclose")) is not None]
        stats["best"] = max(closes) if closes else None
        stats["worst"] = min(closes) if closes else None
        out.append((kind, stats))
    return out


def format_summary(summary, days):
    if not summary:
        return "No alerts were sent in the last %d days." % days
    lines = []
    for kind, s in summary:
        lines.append(f"**{LABELS.get(kind, kind)}**: {s['n']} alerts")
        for key, label in (("p15", "15 min later"), ("p60", "1 hour later"), ("pclose", "At close")):
            if s[key]:
                avg, win, n = s[key]
                lines.append(f"  {label}: avg {avg:+.1f}%, higher {win:.0f}% of the time (n={n})")
        if s["best"]:
            lines.append(f"  Best ${s['best'][1]} {s['best'][0]:+.0f}%, worst ${s['worst'][1]} {s['worst'][0]:+.0f}%")
    lines.append("\nPrices are from the free IEX feed and measured from when the alert was sent.")
    return "\n".join(lines)


def load_entries():
    entries = []
    try:
        with open(SCAN_LOG, encoding="utf-8") as f:
            entries += json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    try:
        with open(CHECKS_STATE, encoding="utf-8") as f:
            entries += json.load(f).get("scorelog", [])
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return entries


def main(argv):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    days = int(argv[0]) if argv else 7
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = format_summary(summarize(load_entries(), since), days)
    discord.send(config.DISCORD_WEBHOOK_URL, f"📈 Alert scorecard: last {days} days", text, color=discord.BLUE,
                 footer="Past results don't guarantee future ones. Use this to tune settings, not to predict.")


if __name__ == "__main__":
    main(sys.argv[1:])
