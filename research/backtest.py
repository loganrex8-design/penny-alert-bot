"""Backtest: what happened after small caps crossed +15% on the day?

Runs on GitHub Actions (needs ALPACA_API_KEY/SECRET; SEC_USER_AGENT optional). Sends NOTHING to Discord.
Uses Alpaca's free historical SIP data (full market volume, allowed on the free plan when older than 15 min).

For every listed, non-fund stock with previous close in [MIN_PC, MAX_PC] on each of the last N trading days:
  1. daily bars -> candidates whose high reached +15% over previous close and traded >= $200k
  2. 1-minute bars (4:00 AM - 8:00 PM ET) for those candidate days
  3. the "alert" = first regular-session minute closing >= +15% (what the bot would see)
  4. features at that minute + what happened afterwards
Writes research/out/events.csv and research/out/summary.txt.
"""
import csv
import logging
import math
import os
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from alertbot.alpaca import Alpaca  # noqa: E402
from alertbot.scanner import EXCHANGES, FUND_NAME_RE, SKIP_NAME_RE, parse_ts  # noqa: E402

log = logging.getLogger("backtest")
NY = ZoneInfo("America/New_York")
DATA = "https://data.alpaca.markets"
DAYS = int(os.environ.get("BT_DAYS", "60"))
MIN_PC, MAX_PC = float(os.environ.get("BT_MIN_PC", "0.3")), float(os.environ.get("BT_MAX_PC", "10"))
TRIGGER = float(os.environ.get("BT_TRIGGER", "15"))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")


def bars(api, symbols, timeframe, start, end):
    """Multi-symbol bars, following pages. Returns {sym: [bar,...]}."""
    out = defaultdict(list)
    symbols = list(symbols)
    for i in range(0, len(symbols), 100 if timeframe == "1Day" else 50):
        chunk = symbols[i : i + (100 if timeframe == "1Day" else 50)]
        token = None
        while True:
            p = {"symbols": ",".join(chunk), "timeframe": timeframe, "start": start, "end": end,
                 "feed": "sip", "adjustment": "split", "limit": 10000}
            if token:
                p["page_token"] = token
            try:
                d = api._get(f"{DATA}/v2/stocks/bars", p)
            except (requests.HTTPError, RuntimeError) as exc:
                log.warning("bars failed for chunk at %s: %s", chunk[0], str(exc)[:200])
                break
            for s, b in (d.get("bars") or {}).items():
                out[s].extend(b)
            token = d.get("next_page_token")
            if not token:
                break
    return out


def news_by_symbol(api, symbols, start, end):
    """{sym: [(created_at, headline)]} for news between start and end."""
    out = defaultdict(list)
    symbols = list(symbols)
    for i in range(0, len(symbols), 50):
        token = None
        for _ in range(20):
            p = {"symbols": ",".join(symbols[i : i + 50]), "start": start, "end": end, "limit": 50, "sort": "asc"}
            if token:
                p["page_token"] = token
            try:
                d = api._get(f"{DATA}/v1beta1/news", p)
            except Exception as exc:  # noqa: BLE001
                log.warning("news failed: %s", str(exc)[:200])
                break
            for n in d.get("news", []):
                for s in n.get("symbols", []):
                    out[s].append((n.get("created_at"), (n.get("headline") or "")[:120]))
            token = d.get("next_page_token")
            if not token:
                break
    return out


def shares_outstanding(symbols):
    """Latest shares outstanding from SEC (dei:EntityCommonStockSharesOutstanding). {sym: (shares, date)}."""
    ua = os.environ.get("SEC_USER_AGENT")
    if not ua:
        return {}
    s = requests.Session()
    s.headers["User-Agent"] = ua
    try:
        m = s.get("https://www.sec.gov/files/company_tickers.json", timeout=30).json()
    except Exception:  # noqa: BLE001
        return {}
    cik = {v["ticker"].upper(): int(v["cik_str"]) for v in m.values()}
    out = {}
    for sym in symbols:
        if sym not in cik:
            continue
        time.sleep(0.12)
        try:
            r = s.get(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik[sym]:010d}/dei/EntityCommonStockSharesOutstanding.json", timeout=20)
            if r.status_code != 200:
                continue
            vals = [u for us in r.json().get("units", {}).values() for u in us]
            vals.sort(key=lambda u: u.get("end", ""))
            if vals:
                out[sym] = (float(vals[-1]["val"]), vals[-1].get("end"))
        except Exception:  # noqa: BLE001
            continue
    return out


def et(ts):
    return parse_ts(ts).astimezone(NY)


def analyse_day(sym, day, pc, avg_vol, mbars, news):
    """Return one event dict (or None) for a candidate symbol-day."""
    pre = [b for b in mbars if et(b["t"]).time() < datetime.strptime("09:30", "%H:%M").time()]
    reg = [b for b in mbars if datetime.strptime("09:30", "%H:%M").time() <= et(b["t"]).time() < datetime.strptime("16:00", "%H:%M").time()]
    if not reg or not pc:
        return None
    open_px = reg[0]["o"]
    cum_v, cum_dv, hod = sum(b["v"] for b in pre), sum(b["v"] * b["vw"] for b in pre if b.get("vw")), max([b["h"] for b in pre] or [0])
    pre_vol, pre_high = cum_v, hod
    trig = None
    for i, b in enumerate(reg):
        cum_v += b["v"]
        cum_dv += b["v"] * (b.get("vw") or b["c"])
        if (b["c"] - pc) / pc * 100 >= TRIGGER:
            trig = i
            break
        hod = max(hod, b["h"])
    if trig is None:
        return None
    b = reg[trig]
    t = et(b["t"])
    p0 = b["c"]
    mins = trig + 1  # minutes since 9:30
    frac = max(0.05, min(1.0, mins / 390))
    hod_before = max(hod, b["h"])
    after = reg[trig + 1 :]

    def px_at(m):
        k = trig + m
        return reg[k]["c"] if k < len(reg) else reg[-1]["c"]

    def window(m):
        return reg[trig + 1 : trig + 1 + m]

    w60 = window(60)
    mfe60 = (max([x["h"] for x in w60] or [p0]) / p0 - 1) * 100
    mae60 = (min([x["l"] for x in w60] or [p0]) / p0 - 1) * 100
    mfe_day = (max([x["h"] for x in after] or [p0]) / p0 - 1) * 100
    mae_day = (min([x["l"] for x in after] or [p0]) / p0 - 1) * 100
    # Did price hit +10% before -10% (a simple flip outcome)? Also +20 before -10.
    def first_hit(up, dn):
        for x in after:
            if x["l"] <= p0 * (1 - dn / 100):
                return 0
            if x["h"] >= p0 * (1 + up / 100):
                return 1
        return -1  # neither by close
    last5 = reg[max(0, trig - 4) : trig + 1]
    vol5 = sum(x["v"] for x in last5)
    prior = reg[max(0, trig - 34) : max(0, trig - 4)]
    vol_prior_avg5 = (sum(x["v"] for x in prior) / len(prior) * 5) if prior else 0
    tstart = (t - timedelta(hours=24)).astimezone(timezone.utc)
    nws = [h for (c, h) in news if c and tstart <= parse_ts(c) <= t.astimezone(timezone.utc)]
    gap = (open_px - pc) / pc * 100
    pct = (p0 - pc) / pc * 100
    relvol = cum_v / max(avg_vol * frac, 1) if avg_vol else 0
    return {
        "sym": sym, "day": day, "time_et": t.strftime("%H:%M"), "mins_since_open": mins,
        "prev_close": round(pc, 4), "p0": p0, "pct_at_alert": round(pct, 1), "gap_open_pct": round(gap, 1),
        "premarket_vol": int(pre_vol), "premarket_high_pct": round((pre_high / pc - 1) * 100, 1) if pre_high else "",
        "avg_vol_20d": int(avg_vol), "relvol": round(relvol, 2), "dollar_vol_at_alert": int(cum_dv),
        "vol5_vs_prior": round(vol5 / vol_prior_avg5, 2) if vol_prior_avg5 else "",
        "below_hod_pct": round((p0 / hod_before - 1) * 100, 1),
        "news_24h": len(nws), "headline": nws[-1] if nws else "",
        "r15": round((px_at(15) / p0 - 1) * 100, 2), "r30": round((px_at(30) / p0 - 1) * 100, 2),
        "r60": round((px_at(60) / p0 - 1) * 100, 2), "r_close": round((reg[-1]["c"] / p0 - 1) * 100, 2),
        "mfe60": round(mfe60, 2), "mae60": round(mae60, 2), "mfe_day": round(mfe_day, 2), "mae_day": round(mae_day, 2),
        "win10_before_loss10": first_hit(10, 10), "win20_before_loss10": first_hit(20, 10),
        "day_high_pct": round((max(x["h"] for x in reg) / pc - 1) * 100, 1),
        "close_pct": round((reg[-1]["c"] / pc - 1) * 100, 1),
    }


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.makedirs(OUT, exist_ok=True)
    api = Alpaca()
    names = {}
    for a in api.assets():
        sym, name = a.get("symbol", ""), a.get("name") or ""
        if a.get("tradable") and a.get("exchange") in EXCHANGES and sym and "/" not in sym and "." not in sym \
                and not SKIP_NAME_RE.search(name) and not FUND_NAME_RE.search(name):
            names[sym] = name
    log.info("%d symbols", len(names))
    end = datetime.now(timezone.utc) - timedelta(minutes=20)
    start = end - timedelta(days=int(DAYS * 1.5) + 35)
    daily = bars(api, names, "1Day", start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%dT%H:%M:%SZ"))
    log.info("daily bars for %d symbols", len(daily))
    all_days = sorted({b["t"][:10] for bs in daily.values() for b in bs})
    test_days = set(all_days[-DAYS:])
    cands = defaultdict(dict)  # day -> sym -> (pc, avgvol)
    universe_days = 0
    for sym, bs in daily.items():
        bs.sort(key=lambda b: b["t"])
        for i in range(20, len(bs)):
            d = bs[i]["t"][:10]
            if d not in test_days:
                continue
            pc = bs[i - 1]["c"]
            if not (MIN_PC <= pc <= MAX_PC):
                continue
            universe_days += 1
            avg = sum(x["v"] for x in bs[i - 20 : i]) / 20
            if bs[i]["h"] >= pc * (1 + TRIGGER / 100) and bs[i]["v"] * bs[i]["vw"] >= 200_000:
                cands[d][sym] = (pc, avg)
    n = sum(len(v) for v in cands.values())
    log.info("%d candidate symbol-days over %d days (%d symbol-days in price range)", n, len(test_days), universe_days)
    syms = sorted({s for v in cands.values() for s in v})
    so = shares_outstanding(syms)
    log.info("shares outstanding for %d", len(so))
    events = []
    for d in sorted(cands):
        day0 = datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=NY)
        s_ = (day0 + timedelta(hours=4)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        e_ = min(day0 + timedelta(hours=20), end).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        mb = bars(api, cands[d].keys(), "1Min", s_, e_)
        nw = news_by_symbol(api, cands[d].keys(), (day0 - timedelta(days=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), e_)
        for sym, (pc, avg) in cands[d].items():
            try:
                ev = analyse_day(sym, d, pc, avg, sorted(mb.get(sym, []), key=lambda b: b["t"]), nw.get(sym, []))
            except Exception as exc:  # noqa: BLE001
                log.warning("%s %s: %s", sym, d, exc)
                continue
            if ev:
                sh = so.get(sym)
                ev["shares_out_m"] = round(sh[0] / 1e6, 2) if sh else ""
                ev["mcap_m"] = round(sh[0] * pc / 1e6, 1) if sh else ""
                ev["name"] = names.get(sym, "")[:60]
                events.append(ev)
        log.info("%s: %d candidates, %d events so far", d, len(cands[d]), len(events))
    if not events:
        sys.exit("no events")
    with open(os.path.join(OUT, "events.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(events[0].keys()))
        w.writeheader()
        for ev in events:
            w.writerow({k: ev.get(k, "") for k in events[0].keys()})
    with open(os.path.join(OUT, "summary.txt"), "w", encoding="utf-8") as f:
        f.write(f"days={len(test_days)} first={min(test_days)} last={max(test_days)} universe_symbol_days={universe_days} "
                f"candidates={n} events={len(events)}\n")
    log.info("done: %d events", len(events))


if __name__ == "__main__":
    main()
