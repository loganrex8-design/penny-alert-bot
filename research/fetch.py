"""Download raw history for research (no Discord). Saves research/data/YYYY-MM.json.gz.

Each record = one stock-day where a listed non-fund stock with previous close $0.30-$10 traded
at least +10% above the previous close and $200k+ for the day. It holds the regular-session
1-minute bars (SIP, full market volume) plus context, so entry/exit rules can be tested offline.
"""
import gzip
import json
import logging
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from research.backtest import NY, bars, news_by_symbol, shares_outstanding  # noqa: E402
from alertbot.alpaca import Alpaca  # noqa: E402
from alertbot.scanner import EXCHANGES, FUND_NAME_RE, SKIP_NAME_RE, parse_ts  # noqa: E402

log = logging.getLogger("fetch")
DAYS = int(os.environ.get("BT_DAYS", "120"))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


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
    end = datetime.now(timezone.utc) - timedelta(minutes=20)
    start = end - timedelta(days=int(DAYS * 1.5) + 40)
    daily = bars(api, names, "1Day", start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%dT%H:%M:%SZ"))
    all_days = sorted({b["t"][:10] for bs in daily.values() for b in bs})
    test_days = set(all_days[-DAYS:])
    cands = defaultdict(dict)
    universe = defaultdict(int)
    for sym, bs in daily.items():
        bs.sort(key=lambda b: b["t"])
        for i in range(21, len(bs)):
            d = bs[i]["t"][:10]
            if d not in test_days:
                continue
            pc = bs[i - 1]["c"]
            if not (0.3 <= pc <= 10):
                continue
            universe[d] += 1
            if bs[i]["h"] >= pc * 1.10 and bs[i]["v"] * bs[i]["vw"] >= 200_000:
                prev = bs[i - 1]
                cands[d][sym] = {
                    "pc": pc, "avg20": sum(x["v"] for x in bs[i - 20 : i]) / 20,
                    "prev_pct": round((prev["c"] / bs[i - 2]["c"] - 1) * 100, 2),
                    "prev_high_pct": round((prev["h"] / bs[i - 2]["c"] - 1) * 100, 2),
                    "ret5": round((pc / bs[i - 6]["c"] - 1) * 100, 2),
                    "hi20": max(x["h"] for x in bs[i - 20 : i]), "prev_vol": prev["v"],
                }
    log.info("%d candidate stock-days over %d days", sum(len(v) for v in cands.values()), len(test_days))
    so = shares_outstanding(sorted({s for v in cands.values() for s in v}))
    by_month = defaultdict(list)
    for d in sorted(cands):
        day0 = datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=NY)
        s_ = (day0 + timedelta(hours=4)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        e_ = min(day0 + timedelta(hours=16), end).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        mb = bars(api, cands[d].keys(), "1Min", s_, e_)
        nw = news_by_symbol(api, cands[d].keys(), (day0 - timedelta(days=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), e_)
        open_t = day0 + timedelta(hours=9, minutes=30)
        for sym, info in cands[d].items():
            reg, pre_v, pre_h, pre_dv = [], 0, 0, 0
            for b in sorted(mb.get(sym, []), key=lambda b: b["t"]):
                m = int((parse_ts(b["t"]) - open_t).total_seconds() // 60)
                if m < 0:
                    pre_v += b["v"]; pre_h = max(pre_h, b["h"]); pre_dv += b["v"] * (b.get("vw") or b["c"])
                elif m < 390:
                    reg.append([m, b["o"], b["h"], b["l"], b["c"], b["v"], round(b.get("vw") or b["c"], 4)])
            if not reg:
                continue
            sh = so.get(sym)
            by_month[d[:7]].append({
                "sym": sym, "day": d, "name": names.get(sym, "")[:60], **info, "universe": universe[d],
                "pre_vol": pre_v, "pre_high": pre_h, "pre_dv": round(pre_dv), "shares": sh[0] if sh else None,
                "news": [[c, h] for c, h in nw.get(sym, [])], "bars": reg,
            })
        log.info("%s: %d", d, len(cands[d]))
    for m, recs in by_month.items():
        with gzip.open(os.path.join(OUT, f"{m}.json.gz"), "wt", encoding="utf-8") as f:
            json.dump(recs, f, separators=(",", ":"))
    log.info("done")


if __name__ == "__main__":
    main()
