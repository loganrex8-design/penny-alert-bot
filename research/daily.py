"""Daily-bar study (no Discord): what happens the next days after a small cap's big up day?
Writes research/out/daily_events.csv.gz: every day a $0.30-$10 (prev close) stock closed +10% or more."""
import csv, gzip, logging, os, sys
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from research.backtest import bars  # noqa: E402
from alertbot.alpaca import Alpaca  # noqa: E402
from alertbot.scanner import EXCHANGES, FUND_NAME_RE, SKIP_NAME_RE  # noqa: E402

def main():
    logging.basicConfig(level=logging.INFO)
    api = Alpaca()
    names = [a["symbol"] for a in api.assets() if a.get("tradable") and a.get("exchange") in EXCHANGES
             and "/" not in a["symbol"] and "." not in a["symbol"]
             and not SKIP_NAME_RE.search(a.get("name") or "") and not FUND_NAME_RE.search(a.get("name") or "")]
    end = datetime.now(timezone.utc) - timedelta(minutes=20)
    d = bars(api, names, "1Day", (end - timedelta(days=760)).strftime("%Y-%m-%d"), end.strftime("%Y-%m-%dT%H:%M:%SZ"))
    os.makedirs("research/out", exist_ok=True)
    with gzip.open("research/out/daily_events.csv.gz", "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sym", "day", "pc", "o", "h", "l", "c", "v", "vw", "avg20", "hi20", "prev_pct",
                    "n1o", "n1h", "n1l", "n1c", "n1v", "n2c", "n5c", "n5min", "n5max"])
        for s, bs in d.items():
            bs.sort(key=lambda b: b["t"])
            for i in range(21, len(bs) - 1):
                pc, b = bs[i - 1]["c"], bs[i]
                if not (0.3 <= pc <= 10) or b["c"] < pc * 1.10 or b["v"] * b["vw"] < 200_000:
                    continue
                n = bs[i + 1 : i + 6]
                w.writerow([s, b["t"][:10], pc, b["o"], b["h"], b["l"], b["c"], b["v"], b["vw"],
                            round(sum(x["v"] for x in bs[i - 20 : i]) / 20), max(x["h"] for x in bs[i - 20 : i]),
                            round((pc / bs[i - 2]["c"] - 1) * 100, 2),
                            n[0]["o"], n[0]["h"], n[0]["l"], n[0]["c"], n[0]["v"],
                            n[1]["c"] if len(n) > 1 else "", n[-1]["c"] if len(n) == 5 else "",
                            min(x["l"] for x in n), max(x["h"] for x in n)])

if __name__ == "__main__":
    main()
