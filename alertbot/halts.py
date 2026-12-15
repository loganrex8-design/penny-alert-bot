"""Trading halt alerts from Nasdaq's free halt feed (covers halts on all U.S. exchanges).

Nasdaq asks that the feed be read no more than once a minute; the quick scan reads it every ~5 minutes.
"""
import logging
import xml.etree.ElementTree as ET

import requests

log = logging.getLogger(__name__)

HALT_FEED = "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"

REASONS = {
    "T1": "News pending",
    "T2": "News released",
    "T5": "Single-stock pause (10%+ move in 5 min)",
    "T6": "Extraordinary market activity",
    "T12": "Exchange requested more information",
    "H4": "Not meeting listing requirements",
    "H9": "Not current in SEC filings",
    "H10": "SEC trading suspension",
    "H11": "Regulatory concern",
    "LUDP": "Volatility pause (limit up/down)",
    "LUDS": "Volatility pause (straddle)",
    "M": "Volatility pause",
    "M1": "Corporate action",
    "M2": "Quotation not available",
    "D": "Security deleted",
}


def _local(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag.split(":", 1)[-1]


def parse_halts(xml_text):
    """Parse the RSS feed into a list of dicts keyed by field name (namespace ignored)."""
    root = ET.fromstring(xml_text)
    halts = []
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        row = {_local(child.tag): (child.text or "").strip() for child in item}
        if row.get("IssueSymbol"):
            halts.append(row)
    return halts


def fetch_halts(session=requests):
    r = session.get(HALT_FEED, headers={"User-Agent": "Mozilla/5.0 (penny-alert-bot)"}, timeout=20)
    r.raise_for_status()
    return parse_halts(r.text)


def halt_key(h):
    return f"{h.get('IssueSymbol')}|{h.get('HaltDate')}|{h.get('HaltTime')}"


def check_halts(halts, state, watched):
    """Return (kind, halt) tuples for new halts and new resumptions of stocks in `watched`.

    state["halts"] maps halt key -> "halted" or "resumed". On the first run, existing halts are only remembered.
    """
    first = "halts" not in state
    seen = state.setdefault("halts", {})
    events = []
    for h in halts:
        sym = h.get("IssueSymbol")
        key = halt_key(h)
        resumed = bool(h.get("ResumptionTradeTime"))
        status = "resumed" if resumed else "halted"
        before = seen.get(key)
        seen[key] = status
        if first or sym not in watched or before == status:
            continue
        if before is None and resumed:
            events.append(("halted_and_resumed", h))
        else:
            events.append((status, h))
    # keep only halts still in the feed (the feed shows recent days only)
    live = {halt_key(h) for h in halts}
    state["halts"] = {k: v for k, v in seen.items() if k in live}
    return events


def reason_text(code):
    code = (code or "").strip()
    return f"{code}: {REASONS[code]}" if code in REASONS else (code or "not given")
