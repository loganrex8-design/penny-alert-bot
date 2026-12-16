"""Federal contract study (no Discord): do small caps move after winning a $1M+ federal contract?
Pulls 12 months of new contract awards from USAspending, matches recipients to listed tickers
(same name matching as the bot), then measures daily returns around the award date and the date
USAspending last modified the record (roughly when the bot would first see it).
Writes research/out/contracts.csv."""
import csv, logging, os, sys, time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from research.backtest import bars  # noqa: E402
from alertbot.alpaca import Alpaca  # noqa: E402
from alertbot.checks import normalize_company  # noqa: E402

URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"

def awards(start, end):
    body = {"filters": {"award_type_codes": ["A", "B", "C", "D"],
                        "time_period": [{"start_date": start, "end_date": end, "date_type": "new_awards_only"}],
                        "award_amounts": [{"lower_bound": 1_000_000}]},
            "fields": ["Award ID", "Recipient Name", "Award Amount", "Awarding Agency", "Start Date", "Last Modified Date",
                       "Base Obligation Date", "generated_internal_id"],
            "sort": "Award Amount", "order": "desc", "limit": 100, "page": 1}
    out = []
    for page in range(1, 400):
        body["page"] = page
        for attempt in range(4):
            try:
                r = requests.post(URL, json=body, timeout=90); r.raise_for_status(); break
            except Exception as exc:  # noqa: BLE001
                logging.warning("usaspending %s p%d: %s", start, page, exc); time.sleep(5 * (attempt + 1))
        else:
            break
        d = r.json(); out += d.get("results", [])
        if not (d.get("page_metadata") or {}).get("hasNext"):
            break
    return out

def main():
    logging.basicConfig(level=logging.INFO)
    s = requests.Session(); s.headers["User-Agent"] = os.environ["SEC_USER_AGENT"]
    by_name = {}
    for row in s.get("https://www.sec.gov/files/company_tickers.json", timeout=30).json().values():
        by_name.setdefault(normalize_company(row["title"]), row["ticker"].replace("-", "."))
    today = date.today(); rows = []
    for k in range(12, 0, -1):
        a, b = today - timedelta(days=30 * k), today - timedelta(days=30 * (k - 1) + 1)
        res = awards(a.isoformat(), b.isoformat())
        n = 0
        for c in res:
            t = by_name.get(normalize_company(c.get("Recipient Name")))
            if t:
                rows.append({"ticker": t, **{k2: c.get(k2) for k2 in ["Recipient Name", "Award Amount", "Awarding Agency", "Start Date", "Last Modified Date", "Base Obligation Date"]}}); n += 1
        logging.info("%s..%s: %d awards, %d matched", a, b, len(res), n)
    api = Alpaca()
    tick = sorted({r["ticker"] for r in rows if "." not in r["ticker"]})
    end = datetime.now(timezone.utc) - timedelta(minutes=20)
    daily = bars(api, tick, "1Day", (today - timedelta(days=420)).isoformat(), end.strftime("%Y-%m-%dT%H:%M:%SZ"))
    os.makedirs("research/out", exist_ok=True)
    def path(sym, d):
        bs = sorted(daily.get(sym, []), key=lambda x: x["t"])
        idx = next((i for i, x in enumerate(bs) if x["t"][:10] > d), None)  # first trading day AFTER d
        if idx is None or idx < 2:
            return {}
        pc = bs[idx - 1]["c"]; o = bs[idx]["o"]
        g = lambda j: bs[idx + j]["c"] if idx + j < len(bs) else ""
        return {"pc": pc, "o1": o, "c1": g(0), "c2": g(1), "c5": g(4), "c10": g(9), "vol_prev20": sum(x["v"] for x in bs[max(0, idx - 21):idx - 1]) / 20,
                "v1": bs[idx]["v"], "c_on_d": bs[idx - 1]["c"], "c_before5": bs[max(0, idx - 6)]["c"]}
    with open("research/out/contracts.csv", "w", newline="") as f:
        w = None
        for r in rows:
            for which in ("Start Date", "Last Modified Date"):
                d = (r.get(which) or "")[:10]
                if not d:
                    continue
                p = path(r["ticker"], d)
                if not p:
                    continue
                rec = {**r, "which": which, "date": d, **p}
                if w is None:
                    w = csv.DictWriter(f, fieldnames=list(rec.keys())); w.writeheader()
                w.writerow(rec)
    logging.info("done %d rows", len(rows))

if __name__ == "__main__":
    main()
