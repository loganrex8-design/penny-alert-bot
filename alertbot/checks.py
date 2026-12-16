"""Scheduled checks, run by GitHub Actions every 15 minutes on weekdays.

  filings   - new SEC 8-K / 6-K filings from small companies (often where contract wins and deals appear first)
  news      - news headlines that mention a stock in your price range (Alpaca's free news feed)
  contracts - newly signed U.S. federal contracts (USAspending.gov) won by a publicly traded company

Usage:
  python -m alertbot.checks all
  python -m alertbot.checks filings
  python -m alertbot.checks --test
"""
import json
import logging
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from . import config, discord, scorecard
from .alpaca import Alpaca, in_price_range, last_price, prev_close

NY = ZoneInfo("America/New_York")
DILUTION_EXPLAINED = {
    "S-1": "Registering new shares to sell",
    "S-1/A": "Updated registration of new shares to sell",
    "F-1": "Registering new shares to sell (foreign company)",
    "S-3": "Shelf registration: can sell new shares at any time",
    "F-3": "Shelf registration: can sell new shares at any time (foreign company)",
    "424B3": "Prospectus: shares being offered/resold",
    "424B4": "Final prospectus: offering priced",
    "424B5": "Prospectus supplement: shares being sold now (often from a shelf)",
    "3.02": "8-K Item 3.02: sold unregistered shares",
}

log = logging.getLogger("checks")

STATE_PATH = os.environ.get("ALERTBOT_STATE", os.path.join("state", "state.json"))
MAX_SEEN = 3000
MAX_ALERTS_PER_RUN = 6  # protects your channel from a flood (most important first)
FOOTER = "Signal only, not a prediction. Do your own research."

SEC_FEED = "https://www.sec.gov/cgi-bin/browse-edgar"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
USASPENDING = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
ATOM = "{*}"  # any namespace, so a small change in the feed format doesn't break parsing

IMPORTANT_ITEMS = {
    "1.01": "Material agreement (often contracts, deals)",
    "1.02": "Agreement terminated",
    "2.01": "Acquisition or sale completed",
    "3.01": "Delisting notice / exchange rule issue",
    "3.02": "Unregistered share sale (possible dilution)",
    "5.01": "Change in control",
    "7.01": "Reg FD disclosure (press release)",
    "8.01": "Other events (often press releases)",
}

SUFFIXES = {
    "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LLC", "LTD", "LIMITED",
    "PLC", "HOLDINGS", "HOLDING", "GROUP", "THE", "LP", "NV", "SA", "AG", "SE", "DE", "NEW",
}


# ----------------------------------------------------------------------------- state
def load_state(path=STATE_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state, path=STATE_PATH):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    for key, val in state.items():
        if isinstance(val, list):
            state[key] = val[-MAX_SEEN:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, sort_keys=True)


def first_run(state, key):
    """On the very first run of a check we only remember what exists, so you aren't flooded with old items."""
    return key not in state


# ----------------------------------------------------------------------------- helpers
def normalize_company(name):
    words = re.sub(r"[^A-Z0-9 ]", " ", (name or "").upper().replace("&", " AND ")).split()
    while words and words[-1] in SUFFIXES:
        words.pop()
    while words and words[0] == "THE":
        words.pop(0)
    return " ".join(words)


def sec_headers():
    if not config.SEC_USER_AGENT:
        raise RuntimeError('SEC_USER_AGENT is not set. Use something like "PennyAlertBot you@example.com".')
    return {"User-Agent": config.SEC_USER_AGENT, "Accept-Encoding": "gzip, deflate"}


def load_sec_tickers(session=requests):
    """Returns (cik -> (ticker, title), normalized name -> ticker)."""
    r = session.get(SEC_TICKERS, headers=sec_headers(), timeout=30)
    r.raise_for_status()
    by_cik, by_name = {}, {}
    for row in r.json().values():
        cik, ticker, title = int(row["cik_str"]), row["ticker"].replace("-", "."), row["title"]
        by_cik.setdefault(cik, (ticker, title))  # first listed ticker is the main one
        by_name.setdefault(normalize_company(title), ticker)
    return by_cik, by_name


def price_info(api, tickers):
    """{ticker: (price, pct_today)} for tickers Alpaca knows about."""
    if not tickers or api is None:
        return {}
    out = {}
    for sym, snap in api.snapshots(sorted(set(tickers))).items():
        p, pc = last_price(snap), prev_close(snap)
        out[sym] = (p, (p - pc) / pc * 100 if p and pc else None)
    return out


def price_text(info):
    if not info or info[0] is None:
        return "n/a"
    p, pct = info
    return f"${p:.4g}" + (f" ({pct:+.1f}% today)" if pct is not None else "")


def hot_words(text):
    low = (text or "").lower()
    return [k for k in config.HOT_KEYWORDS if re.search(r"\b" + re.escape(k.lower()) + r"\b", low)]


def ny_day(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(NY).strftime("%Y-%m-%d")


def note_catalyst(state, sym, what, now=None):
    """Remember that `sym` had news / a filing / a contract today, so price alerts can say 'catalyst confirmed'."""
    cats = state.setdefault("catalysts", {})
    lst = cats.setdefault(sym, [])
    lst.append({"day": ny_day(now), "what": what[:150]})
    cats[sym] = lst[-5:]


def note_dilution(state, sym, what, now=None):
    state.setdefault("dilution", {})[sym] = {"day": ny_day(now), "what": what}


def prune_notes(state, now=None):
    now = now or datetime.now(timezone.utc)
    cat_cut = ny_day(now - timedelta(days=4))
    dil_cut = ny_day(now - timedelta(days=30))
    cats = {}
    for sym, lst in state.get("catalysts", {}).items():
        lst = [c for c in lst if c["day"] >= cat_cut]
        if lst:
            cats[sym] = lst
    state["catalysts"] = cats
    state["dilution"] = {k: v for k, v in state.get("dilution", {}).items() if v["day"] >= dil_cut}


# ----------------------------------------------------------------------------- SEC filings
def parse_filings_feed(xml_text):
    """Parse the EDGAR 'latest filings' Atom feed into dicts."""
    root = ET.fromstring(xml_text)
    out = []
    for e in root.findall(f"{ATOM}entry"):
        title = (e.findtext(f"{ATOM}title") or "").strip()
        m = re.match(r"(?P<form>[^ ]+) - (?P<name>.+?) \((?P<cik>\d{6,10})\) \((?P<role>[^)]+)\)", title)
        if not m or m.group("role").lower() not in ("filer", "subject"):
            continue
        summary = e.findtext(f"{ATOM}summary") or ""
        acc = re.search(r"AccNo:\s*</b>\s*([\d-]+)|AccNo:\s*([\d-]+)", summary)
        eid = e.findtext(f"{ATOM}id") or ""
        accession = (acc.group(1) or acc.group(2)) if acc else eid.split("=")[-1]
        link = e.find(f"{ATOM}link")
        out.append(
            {
                "form": m.group("form"),
                "company": m.group("name"),
                "cik": int(m.group("cik")),
                "accession": accession,
                "items": sorted(set(re.findall(r"Item (\d\.\d\d)", summary))),
                "url": link.get("href") if link is not None else "",
                "updated": e.findtext(f"{ATOM}updated") or "",
            }
        )
    return out


def check_filings(state, api, by_cik, session=requests):
    first = first_run(state, "seen_filings")
    seen = set(state.get("seen_filings", []))
    new = []
    for form in config.FILING_FORMS:
        params = {"action": "getcurrent", "type": form, "owner": "include", "count": 100, "output": "atom"}
        r = session.get(SEC_FEED, params=params, headers=sec_headers(), timeout=30)
        r.raise_for_status()
        parsed = parse_filings_feed(r.text)
        # Saved so problems can be diagnosed from the repository without reading GitHub logs
        state.setdefault("diag_filings", {})[form] = {
            "status": r.status_code,
            "bytes": len(r.text),
            "entries": len(parsed),
            "head": "" if parsed else r.text[:300],
        }
        if not parsed:
            try:
                raw = ET.fromstring(r.text).findall(f"{ATOM}entry")
                state["diag_filings"][form]["raw_entries"] = len(raw)
                if raw:
                    state["diag_filings"][form]["first_title"] = raw[0].findtext(f"{ATOM}title")
            except ET.ParseError as exc:
                state["diag_filings"][form]["parse_error"] = str(exc)
        for f in parsed:
            if f["accession"] in seen or f["form"] != form:
                continue
            seen.add(f["accession"])
            if f["cik"] in by_cik:
                f["ticker"] = by_cik[f["cik"]][0]
                f["dilution"] = [x for x in [f["form"]] + f["items"] if x in config.DILUTION_FORMS or x == "3.02"]
                if f["dilution"]:
                    note_dilution(state, f["ticker"], DILUTION_EXPLAINED.get(f["dilution"][0], f["dilution"][0]))
                else:
                    note_catalyst(state, f["ticker"], f"{f['form']} filing" + (f" (items {', '.join(f['items'])})" if f["items"] else ""))
                new.append(f)
    state["seen_filings"] = list(seen)
    if first:
        log.info("Filings: first run, remembered %d existing filings without alerting", len(seen))
        return []

    prices = price_info(api, [f["ticker"] for f in new])
    alerts = []
    for f in new:
        info = prices.get(f["ticker"])
        if config.FILINGS_PENNY_ONLY and not (info and in_price_range(info[0])):
            continue
        if f["dilution"]:
            alerts.append(
                dict(
                    title=f"⚠️ ${f['ticker']} dilution risk: filed {f['form']}",
                    description=f"{f['company']}\n" + "\n".join(DILUTION_EXPLAINED.get(d, d) for d in f["dilution"])
                    + "\nNew shares often push the price down, especially right after a spike.",
                    fields=[("Price", price_text(info), True)],
                    color=discord.ORANGE,
                    url=f["url"],
                    footer=FOOTER,
                    _score=(f["ticker"], "dilution", info[0] if info else None),
                    _rank=50,
                )
            )
            continue
        items = [f"**{i}** {IMPORTANT_ITEMS.get(i, '')}".strip() for i in f["items"]]
        flagged = any(i in IMPORTANT_ITEMS for i in f["items"])
        if not flagged and not (info and (info[1] or 0) >= config.NEWS_MIN_PCT_TODAY):
            continue  # routine filing on a stock that isn't moving
        alerts.append(
            dict(
                title=f"📄 ${f['ticker']} filed a {f['form']}" + (" ⭐" if flagged else ""),
                description=f["company"],
                fields=[("Price", price_text(info), True), ("Items", "\n".join(items) or "see filing", False)],
                color=discord.BLUE,
                url=f["url"],
                footer=FOOTER,
                _score=(f["ticker"], "filing", info[0] if info else None),
                _rank=(30 if flagged else 0) + ((info[1] or 0) if info else 0),
            )
        )
    return alerts


# ----------------------------------------------------------------------------- news
def check_news(state, api, now=None):
    now = now or datetime.now(timezone.utc)
    first = first_run(state, "seen_news")
    seen = set(str(x) for x in state.get("seen_news", []))
    start = state.get("news_since") or (now - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    articles = [a for a in api.news(start) if str(a.get("id")) not in seen]
    for a in articles:
        seen.add(str(a.get("id")))
        for sym in a.get("symbols", []):
            note_catalyst(state, sym, "News: " + (a.get("headline") or ""), now)
    state["seen_news"] = list(seen)
    # overlap the window a little in case of late-arriving articles; the seen list prevents repeats
    state["news_since"] = (now - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if first:
        log.info("News: first run, remembered %d articles without alerting", len(articles))
        return []

    prices = price_info(api, [s for a in articles for s in a.get("symbols", [])])
    alerts = []
    for a in reversed(articles):  # oldest first
        syms = [s for s in a.get("symbols", []) if s in prices]
        if config.NEWS_PENNY_ONLY:
            syms = [s for s in syms if in_price_range(prices[s][0])]
        if not syms:
            continue
        tags = hot_words(f"{a.get('headline', '')} {a.get('summary', '')}")
        # Only news that matters: a hot keyword, or the stock is already moving today
        moving = any((prices[x][1] or 0) >= config.NEWS_MIN_PCT_TODAY for x in syms)
        if not tags and not moving:
            continue
        alerts.append(
            dict(
                title=("🔥 " if tags else "📰 ") + " ".join(f"${s}" for s in syms[:5]) + ": " + a.get("headline", ""),
                description=(a.get("summary") or "")[:500],
                fields=[(f"${s}", price_text(prices.get(s)), True) for s in syms[:5]]
                + ([("Keywords", ", ".join(tags), False)] if tags else []),
                color=discord.PURPLE,
                url=a.get("url"),
                footer=f"{a.get('source', '')} · {FOOTER}",
                _score=(syms[0], "news", prices[syms[0]][0]),
                _rank=max(prices[x][1] or 0 for x in syms) + (20 if tags else 0),
            )
        )
    return alerts


# ----------------------------------------------------------------------------- government contracts
def fetch_new_contracts(today=None, session=requests):
    today = today or date.today()
    body = {
        "filters": {
            "award_type_codes": ["A", "B", "C", "D"],  # contracts, purchase orders, delivery orders
            "time_period": [
                {
                    "start_date": (today - timedelta(days=config.CONTRACT_LOOKBACK_DAYS)).isoformat(),
                    "end_date": today.isoformat(),
                    "date_type": "new_awards_only",
                }
            ],
            "award_amounts": [{"lower_bound": config.MIN_CONTRACT_USD}],
        },
        "fields": [
            "Award ID", "Recipient Name", "Award Amount", "Awarding Agency",
            "Description", "Start Date", "generated_internal_id",
        ],
        "sort": "Award Amount",
        "order": "desc",
        "limit": 100,
        "page": 1,
    }
    results = []
    for page in range(1, 6):
        body["page"] = page
        r = session.post(USASPENDING, json=body, timeout=60)
        r.raise_for_status()
        data = r.json()
        results.extend(data.get("results", []))
        if not (data.get("page_metadata") or {}).get("hasNext"):
            break
    return results


def check_contracts(state, api, by_name, session=requests, today=None):
    first = first_run(state, "seen_contracts")
    seen = set(state.get("seen_contracts", []))
    matched = []
    for c in fetch_new_contracts(today, session):
        cid = c.get("generated_internal_id") or c.get("Award ID")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        ticker = by_name.get(normalize_company(c.get("Recipient Name")))
        if ticker:
            c["ticker"] = ticker
            matched.append(c)
            note_catalyst(state, ticker, f"Federal contract ${float(c.get('Award Amount') or 0):,.0f}")
    state["seen_contracts"] = list(seen)
    if first:
        log.info("Contracts: first run, remembered %d awards without alerting", len(seen))
        return []

    prices = price_info(api, [c["ticker"] for c in matched])
    alerts = []
    for c in matched:
        info = prices.get(c["ticker"])
        penny = bool(info and in_price_range(info[0]))
        if config.CONTRACTS_PENNY_ONLY and not penny:
            continue
        amount = float(c.get("Award Amount") or 0)
        alerts.append(
            dict(
                title=f"🏛️ ${c['ticker']} won a ${amount:,.0f} federal contract" + (" (small cap)" if penny else ""),
                description=(c.get("Description") or "")[:500],
                fields=[
                    ("Recipient", c.get("Recipient Name", ""), True),
                    ("Agency", c.get("Awarding Agency", ""), True),
                    ("Start date", c.get("Start Date", ""), True),
                    ("Price", price_text(info), True),
                ],
                color=discord.GREEN,
                url=f"https://www.usaspending.gov/award/{c.get('generated_internal_id', '')}",
                footer="USAspending.gov data can lag days (DoD: ~90 days). " + FOOTER,
                _score=(c["ticker"], "contract", info[0] if info else None),
                _rank=60 if penny else 10,
            )
        )
    return alerts


# ----------------------------------------------------------------------------- main
def daily_allowance(now=None):
    """Pace the day's budget so overnight news can't use it all: 40% before the 9:30 AM New York open,
    then rising evenly to 100% at the 4 PM close."""
    ny = (now or datetime.now(timezone.utc)).astimezone(NY)
    minutes = ny.hour * 60 + ny.minute
    frac = min(1.0, max(0.0, (minutes - 570) / 390))
    return math.ceil(config.MAX_CHECK_ALERTS_PER_DAY * (0.4 + 0.6 * frac))


def post(alerts, state=None, now=None):
    """Send the most important alerts first: at most one per stock per day (dilution warnings once per
    stock per 30 days), MAX_ALERTS_PER_RUN per run and MAX_CHECK_ALERTS_PER_DAY per day. The rest are skipped."""
    state = state if state is not None else {}
    today = ny_day(now)
    if state.get("check_day") != today:
        state["check_day"], state["check_sent_today"], state["check_alerted"] = today, 0, {}
    alerted = state["check_alerted"]
    warned = state.setdefault("dilution_warned", {})
    dil_cut = ny_day((now or datetime.now(timezone.utc)) - timedelta(days=30))
    state["dilution_warned"] = warned = {k: v for k, v in warned.items() if v >= dil_cut}

    sent = 0
    for a in sorted(alerts, key=lambda x: x.get("_rank", 0), reverse=True):
        score = a.pop("_score", None)
        a.pop("_rank", None)
        if sent >= MAX_ALERTS_PER_RUN or state["check_sent_today"] >= daily_allowance(now):
            break
        sym, kind = (score[0], score[1]) if score else (None, None)
        if sym and kind == "dilution":
            if sym in warned:
                continue
        elif sym and sym in alerted:
            continue
        if not discord.send(config.DISCORD_WEBHOOK_URL_CHECKS, **a):
            continue
        sent += 1
        state["check_sent_today"] += 1
        if sym:
            if kind == "dilution":
                warned[sym] = today
            else:
                alerted[sym] = kind
        if score:
            scorecard.record(state.setdefault("scorelog", []), *score)
    return sent


def main(argv):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.DISCORD_WEBHOOK_URL_CHECKS:
        sys.exit("DISCORD_WEBHOOK_URL is not set. Add it as a GitHub secret (see the setup guide).")
    if "--test" in argv:
        ok = discord.send(
            config.DISCORD_WEBHOOK_URL_CHECKS,
            "✅ Scheduled checks test message",
            "If you can read this, GitHub Actions can post to this channel.",
            color=discord.GREEN,
        )
        sys.exit(0 if ok else 1)

    which = argv[0] if argv else "all"
    jobs = ["filings", "news", "contracts"] if which == "all" else [which]
    state = load_state()
    api = Alpaca()
    sec_cache = {}
    failures = 0

    def sec():
        if not sec_cache:
            sec_cache["by_cik"], sec_cache["by_name"] = load_sec_tickers()
        return sec_cache["by_cik"], sec_cache["by_name"]

    for job in jobs:
        try:
            if job == "filings":
                alerts = check_filings(state, api, sec()[0])
            elif job == "news":
                alerts = check_news(state, api)
            elif job == "contracts":
                alerts = check_contracts(state, api, sec()[1])
            else:
                sys.exit(f"Unknown check: {job}")
            log.info("%s: %d alerts, %d sent", job, len(alerts), post(alerts, state))
            state.setdefault("diag_errors", {}).pop(job, None)
        except Exception as exc:
            failures += 1
            log.exception("%s check failed", job)
            # Saved so the problem can be diagnosed from the repository (no secrets are included)
            detail = f"{type(exc).__name__}: {str(exc)[:300]}"
            resp = getattr(exc, "response", None)
            if resp is not None:
                detail += f" | HTTP {resp.status_code} {resp.url.split('?')[0]} | {resp.text[:300]!r}"
            state.setdefault("diag_errors", {})[job] = {
                "when": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "error": detail,
            }
        save_state(state)  # save after each job so one failure doesn't lose the others' progress
    try:
        prune_notes(state)
        log_entries = state.setdefault("scorelog", [])
        pending = scorecard.pending_symbols(log_entries)
        scorecard.fill(log_entries, api.snapshots(pending) if pending else {})
        save_state(state)
    except Exception:
        log.exception("scorecard update failed")
    if failures == len(jobs):
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
