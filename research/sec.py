"""Recent SEC filings (form, date, 8-K items) for every symbol in research/data. No Discord.
Writes research/out/sec_filings.json.gz: {sym: [[form, filingDate, items], ...]}"""
import glob, gzip, json, os, time
import requests

def main():
    syms = set()
    for f in glob.glob("research/data/*.json.gz"):
        syms |= {r["sym"] for r in json.load(gzip.open(f, "rt"))}
    s = requests.Session(); s.headers["User-Agent"] = os.environ["SEC_USER_AGENT"]
    m = s.get("https://www.sec.gov/files/company_tickers.json", timeout=30).json()
    cik = {v["ticker"].upper(): int(v["cik_str"]) for v in m.values()}
    out = {}
    for sym in sorted(syms):
        if sym not in cik:
            continue
        time.sleep(0.12)
        try:
            r = s.get(f"https://data.sec.gov/submissions/CIK{cik[sym]:010d}.json", timeout=20)
            rec = r.json()["filings"]["recent"]
        except Exception:
            continue
        out[sym] = [[f, d, it] for f, d, it in zip(rec["form"], rec["filingDate"], rec.get("items", [""] * len(rec["form"]))) if d >= "2025-06-01"]
    os.makedirs("research/out", exist_ok=True)
    with gzip.open("research/out/sec_filings.json.gz", "wt") as f:
        json.dump(out, f)
    print(len(syms), len(out))

if __name__ == "__main__":
    main()
