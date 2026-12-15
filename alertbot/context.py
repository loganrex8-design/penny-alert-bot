"""Shared extras for price alerts: catalyst/dilution notes, halt formatting, and loading the checks' notes."""
import json
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from . import discord, halts
from .alpaca import last_price, prev_close

log = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")
FOOTER = "Signal only, not a prediction. Free IEX data sees only part of all trading volume."


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def fetch_notes(url, session=requests):
    """Download the scheduled checks' state (catalysts, dilution, scorelog) from the public GitHub repo."""
    r = session.get(url, timeout=20)
    r.raise_for_status()
    return r.json()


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


def format_halt(kind, h, stock, notes=None, now=None, footer=FOOTER):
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
                url=f"https://www.tradingview.com/chart/?symbol={sym}", footer=footer)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default
