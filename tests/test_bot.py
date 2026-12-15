"""Offline tests: no network, no real keys. Run with:  python -m unittest discover -s tests"""
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

os.environ.setdefault("ALERTBOT_ENV_FILE", "/nonexistent")

from alertbot import checks, discord, scanner  # noqa: E402

T0 = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def snap(ts, o, c, v, prev=1.0, price=None):
    return {
        "latestTrade": {"p": price or c},
        "minuteBar": {"t": iso(ts), "o": o, "c": c, "v": v},
        "prevDailyBar": {"c": prev},
    }


class FakeResp:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code, self._payload, self.text = status, payload, text
        self.ok = 200 <= status < 300

    def json(self):
        return self._payload

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


class SpikeDetectorTests(unittest.TestCase):
    def make(self):
        d = scanner.SpikeDetector(multiplier=5, min_volume=1000, min_move_pct=3, pct_levels=[15, 20, 40],
                                  cooldown_minutes=30, warmup_minutes=10)
        d.reset_day(T0)
        return d

    def feed_quiet(self, d, minutes=15):
        for i in range(minutes):
            t = T0 + timedelta(minutes=i)
            self.assertEqual(d.update("ABC", snap(t, 1.0, 1.0, 200), t + timedelta(seconds=30)), [])

    def test_volume_spike_fires_once_then_cooldown(self):
        d = self.make()
        self.feed_quiet(d)
        t = T0 + timedelta(minutes=15)
        alerts = d.update("ABC", snap(t, 1.0, 1.08, 8000), t + timedelta(seconds=30))
        self.assertEqual([a["type"] for a in alerts], ["volume_spike"])
        self.assertGreater(alerts[0]["ratio"], 5)
        t2 = t + timedelta(minutes=1)
        again = d.update("ABC", snap(t2, 1.08, 1.15, 9000), t2 + timedelta(seconds=30))
        self.assertEqual([a for a in again if a["type"] == "volume_spike"], [])

    def test_no_spike_during_warmup(self):
        d = self.make()
        t = T0 + timedelta(minutes=2)
        self.assertEqual(d.update("ABC", snap(t, 1.0, 1.08, 50000), t + timedelta(seconds=30)), [])

    def test_red_bar_or_flat_price_does_not_fire(self):
        d = self.make()
        self.feed_quiet(d)
        t = T0 + timedelta(minutes=15)
        self.assertEqual(d.update("ABC", snap(t, 1.10, 1.00, 8000), t + timedelta(seconds=30)), [])
        t = T0 + timedelta(minutes=16)
        self.assertEqual(d.update("ABC", snap(t, 1.00, 1.005, 8000), t + timedelta(seconds=30)), [])

    def test_stale_bar_ignored(self):
        d = self.make()
        self.feed_quiet(d)
        t = T0 + timedelta(minutes=15)
        self.assertEqual(d.update("ABC", snap(t, 1.0, 1.1, 8000), t + timedelta(minutes=10)), [])

    def test_big_move_levels(self):
        d = self.make()
        t = T0
        seq = [(1.10, False), (1.16, True), (1.18, False), (1.25, True), (1.30, False), (1.45, True), (1.90, False)]
        for i, (price, fires) in enumerate(seq):
            a = d.update("XYZ", snap(t + timedelta(minutes=i), 1, price, 10, prev=1.0), t)
            self.assertEqual(bool(a), fires, price)

    def test_big_move_skips_to_highest_level(self):
        d = self.make()
        a = d.update("XYZ", snap(T0, 1, 1.50, 10, prev=1.0), T0)
        self.assertEqual(len(a), 1)
        self.assertEqual(d.update("XYZ", snap(T0 + timedelta(minutes=1), 1, 1.21, 10, prev=1.0), T0), [])

    def test_format_alerts(self):
        f = scanner.format_alert({"type": "big_move", "symbol": "XYZ", "price": 1.234, "pct_today": 45.2}, {"XYZ": "Xyz Corp"})
        self.assertIn("$XYZ", f["title"])
        f = scanner.format_alert({"type": "volume_spike", "symbol": "XYZ", "price": 1.2, "minute_volume": 9000,
                                  "avg_minute_volume": 100, "ratio": 90, "move_5m": 8, "pct_today": None}, {})
        self.assertIn("90x", f["title"])

    def test_parse_nanosecond_timestamps(self):
        self.assertEqual(scanner.parse_ts("2026-12-14T15:00:00.123456789Z").microsecond, 123456)
        self.assertEqual(scanner.parse_ts("2026-12-14T15:00:00Z"), T0)

    def test_name_filter(self):
        self.assertTrue(scanner.SKIP_NAME_RE.search("Acme Acquisition Corp Warrants"))
        self.assertTrue(scanner.SKIP_NAME_RE.search("Acme Units"))
        self.assertFalse(scanner.SKIP_NAME_RE.search("United Microelectronics"))
        self.assertFalse(scanner.SKIP_NAME_RE.search("Bright Minds Biosciences"))
        self.assertTrue(scanner.FUND_NAME_RE.search("Defiance Daily Target 2x Long LEU ETF"))
        self.assertTrue(scanner.FUND_NAME_RE.search("T-Rex 2X Long WULF Daily Target"))
        self.assertFalse(scanner.FUND_NAME_RE.search("Xenetic Biosciences Inc"))
        self.assertFalse(scanner.FUND_NAME_RE.search("Nexgel Inc"))


class UniverseTests(unittest.TestCase):
    def test_build_universe_filters(self):
        api = mock.Mock()
        api.assets.return_value = [
            {"symbol": "PENY", "name": "Penny Inc", "tradable": True, "exchange": "NASDAQ"},
            {"symbol": "BIG", "name": "Big Inc", "tradable": True, "exchange": "NYSE"},
            {"symbol": "OTCX", "name": "Otc Inc", "tradable": True, "exchange": "OTC"},
            {"symbol": "PENYW", "name": "Penny Inc Warrants", "tradable": True, "exchange": "NASDAQ"},
            {"symbol": "NBIX", "name": "Tradr 2X Long NBIS Daily ETF", "tradable": True, "exchange": "BATS"},
            {"symbol": "FUND", "name": "Some Income Fund", "tradable": True, "exchange": "NYSE"},
        ]
        api.snapshots.side_effect = lambda syms: {s: {"prevDailyBar": {"c": 2.0 if s != "BIG" else 150}} for s in syms}
        self.assertEqual(scanner.build_universe(api), {"PENY": "Penny Inc"})


class DiscordTests(unittest.TestCase):
    def test_retries_on_rate_limit(self):
        s = mock.Mock()
        s.post.side_effect = [FakeResp(429, {"retry_after": 0.01}), FakeResp(204)]
        with mock.patch("time.sleep"):
            self.assertTrue(discord.send("https://example.invalid/hook", "t", session=s))
        self.assertEqual(s.post.call_count, 2)

    def test_bad_webhook_gives_up(self):
        s = mock.Mock()
        s.post.return_value = FakeResp(404)
        self.assertFalse(discord.send("https://example.invalid/hook", "t", session=s))

    def test_no_webhook(self):
        self.assertFalse(discord.send("", "t"))


ATOM_FEED = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom">
<title>Latest Filings</title>
<entry>
<title>8-K - Tiny Defense Corp (0001111111) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1111111/000111111126000001-index.htm"/>
<summary type="html"> &lt;b&gt;Filed:&lt;/b&gt; 2026-12-14 &lt;b&gt;AccNo:&lt;/b&gt; 0001111111-26-000001 &lt;b&gt;Size:&lt;/b&gt; 300 KB&lt;br&gt;Item 1.01: Entry into a Material Definitive Agreement&lt;br&gt;Item 9.01: Financial Statements and Exhibits</summary>
<updated>2026-12-14T16:05:00-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0001111111-26-000001</id>
</entry>
<entry>
<title>8-K - Some Agent LLC (0002222222) (Filed by)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/x"/>
<summary type="html">AccNo: 0002222222-26-000009</summary>
<updated>2026-12-14T16:05:00-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0002222222-26-000009</id>
</entry>
</feed>"""


class ChecksTests(unittest.TestCase):
    def setUp(self):
        self.api = mock.Mock()
        self.api.snapshots.side_effect = lambda syms: {s: {"latestTrade": {"p": 1.5}, "prevDailyBar": {"c": 1.0}} for s in syms}

    def test_normalize_company(self):
        self.assertEqual(checks.normalize_company("LOCKHEED MARTIN CORPORATION"), "LOCKHEED MARTIN")
        self.assertEqual(checks.normalize_company("Lockheed Martin Corp"), "LOCKHEED MARTIN")
        self.assertEqual(checks.normalize_company("The Boeing Company"), "BOEING")
        self.assertEqual(checks.normalize_company("AT&T Inc."), "AT AND T")

    def test_parse_feed(self):
        rows = checks.parse_filings_feed(ATOM_FEED)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["cik"], 1111111)
        self.assertEqual(rows[0]["accession"], "0001111111-26-000001")
        self.assertEqual(rows[0]["items"], ["1.01", "9.01"])

    def test_filings_first_run_is_silent_then_alerts(self):
        sess = mock.Mock()
        sess.get.return_value = FakeResp(200, text=ATOM_FEED)
        by_cik = {1111111: ("TINY", "Tiny Defense Corp")}
        with mock.patch.object(checks.config, "SEC_USER_AGENT", "Test test@example.com"), \
             mock.patch.object(checks.config, "FILING_FORMS", ["8-K"]):
            state = {}
            self.assertEqual(checks.check_filings(state, self.api, by_cik, sess), [])
            self.assertIn("0001111111-26-000001", state["seen_filings"])
            # second run: a new filing appears
            sess.get.return_value = FakeResp(200, text=ATOM_FEED.replace("000001", "000002"))
            alerts = checks.check_filings(state, self.api, by_cik, sess)
        self.assertEqual(len(alerts), 1)
        self.assertIn("$TINY", alerts[0]["title"])
        self.assertIn("⭐", alerts[0]["title"])

    def test_sec_requires_user_agent(self):
        with mock.patch.object(checks.config, "SEC_USER_AGENT", ""):
            with self.assertRaises(RuntimeError):
                checks.sec_headers()

    def test_news(self):
        now = T0
        self.api.news.return_value = [{"id": 1, "headline": "old", "symbols": ["AAA"]}]
        state = {}
        self.assertEqual(checks.check_news(state, self.api, now), [])
        self.api.news.return_value = [
            {"id": 2, "headline": "Tiny Corp awarded Army contract", "summary": "", "symbols": ["TINY"], "url": "u", "source": "benzinga"},
            {"id": 1, "headline": "old", "symbols": ["AAA"]},
        ]
        alerts = checks.check_news(state, self.api, now + timedelta(minutes=15))
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0]["title"].startswith("🔥"))

    def test_contracts(self):
        payload = {
            "results": [
                {"generated_internal_id": "CONT_AWD_1", "Recipient Name": "TINY DEFENSE CORPORATION",
                 "Award Amount": 5_000_000, "Awarding Agency": "Department of the Army", "Description": "Drones",
                 "Start Date": "2026-12-10"},
                {"generated_internal_id": "CONT_AWD_2", "Recipient Name": "PRIVATE CO LLC", "Award Amount": 9_000_000},
            ],
            "page_metadata": {"hasNext": False},
        }
        sess = mock.Mock()
        sess.post.return_value = FakeResp(200, {"results": [], "page_metadata": {"hasNext": False}})
        state = {}
        by_name = {"TINY DEFENSE": "TINY"}
        self.assertEqual(checks.check_contracts(state, self.api, by_name, sess, date(2026, 12, 14)), [])
        sess.post.return_value = FakeResp(200, payload)
        alerts = checks.check_contracts(state, self.api, by_name, sess, date(2026, 12, 14))
        self.assertEqual(len(alerts), 1)
        self.assertIn("$TINY won a $5,000,000", alerts[0]["title"])
        body = sess.post.call_args.kwargs["json"]
        self.assertEqual(body["filters"]["time_period"][0]["date_type"], "new_awards_only")
        # repeat run: nothing new
        self.assertEqual(checks.check_contracts(state, self.api, by_name, sess, date(2026, 12, 14)), [])

    def test_state_roundtrip_and_cap(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s", "state.json")
            checks.save_state({"seen_news": list(range(5000))}, p)
            self.assertEqual(len(checks.load_state(p)["seen_news"]), checks.MAX_SEEN)
            self.assertEqual(checks.load_state(os.path.join(d, "missing.json")), {})


if __name__ == "__main__":
    unittest.main()
