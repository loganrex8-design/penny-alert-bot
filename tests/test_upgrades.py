import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

os.environ.setdefault("ALERTBOT_ENV_FILE", "/nonexistent")

from alertbot import checks, halts, quickscan, scorecard  # noqa: E402
from tests.test_bot import ATOM_FEED, FakeResp  # noqa: E402

T0 = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)  # 10:00 AM New York

HALT_RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:ndaq="http://www.nasdaqtrader.com/">
<channel><title>NASDAQTrader.com</title>
<item>
 <title>TINY</title>
 <ndaq:HaltDate>12/15/2026</ndaq:HaltDate><ndaq:HaltTime>10:02:11.123</ndaq:HaltTime>
 <ndaq:IssueSymbol>TINY</ndaq:IssueSymbol><ndaq:IssueName>Tiny Defense Corp</ndaq:IssueName>
 <ndaq:Market>NASDAQ</ndaq:Market><ndaq:ReasonCode>LUDP</ndaq:ReasonCode>
 <ndaq:PauseThresholdPrice>1.45</ndaq:PauseThresholdPrice>
 <ndaq:ResumptionDate></ndaq:ResumptionDate><ndaq:ResumptionQuoteTime></ndaq:ResumptionQuoteTime>
 <ndaq:ResumptionTradeTime></ndaq:ResumptionTradeTime>
</item>
<item>
 <ndaq:HaltDate>12/15/2026</ndaq:HaltDate><ndaq:HaltTime>09:50:00</ndaq:HaltTime>
 <ndaq:IssueSymbol>AAPL</ndaq:IssueSymbol><ndaq:ReasonCode>T1</ndaq:ReasonCode>
 <ndaq:ResumptionTradeTime></ndaq:ResumptionTradeTime>
</item>
</channel></rss>"""


def snap(price, prev=1.0, day="2026-12-14"):
    return {"latestTrade": {"p": price}, "prevDailyBar": {"c": prev, "t": f"{day}T05:00:00Z", "v": 1000}, "dailyBar": {"v": 0}}


class HaltTests(unittest.TestCase):
    def test_parse(self):
        rows = halts.parse_halts(HALT_RSS)
        self.assertEqual([r["IssueSymbol"] for r in rows], ["TINY", "AAPL"])
        self.assertEqual(rows[0]["ReasonCode"], "LUDP")
        self.assertEqual(rows[0]["ResumptionTradeTime"], "")

    def test_halt_then_resume(self):
        watched = {"TINY": ("Tiny", snap(1.5))}
        state = {}
        rows = halts.parse_halts(HALT_RSS)
        self.assertEqual(halts.check_halts(rows, state, watched), [])  # first run just remembers
        rows[0]["HaltTime"] = "10:20:00"  # a new halt
        ev = halts.check_halts(rows, state, watched)
        self.assertEqual([k for k, _ in ev], ["halted"])
        self.assertEqual(halts.check_halts(rows, state, watched), [])
        rows[0]["ResumptionTradeTime"] = "10:25:00"
        ev = halts.check_halts(rows, state, watched)
        self.assertEqual([k for k, _ in ev], ["resumed"])
        f = quickscan.format_halt("halted", rows[0], watched["TINY"], {}, T0)
        self.assertIn("HALTED", f["title"])

    def test_reason_text(self):
        self.assertIn("Volatility", halts.reason_text("LUDP"))
        self.assertEqual(halts.reason_text(""), "not given")


class DilutionAndCatalystTests(unittest.TestCase):
    def setUp(self):
        self.api = mock.Mock()
        self.api.snapshots.side_effect = lambda syms: {s: {"latestTrade": {"p": 1.5}, "prevDailyBar": {"c": 1.0}} for s in syms}

    def run_feed(self, feed, forms):
        sess = mock.Mock()
        by_cik = {1111111: ("TINY", "Tiny Defense Corp")}
        with mock.patch.object(checks.config, "SEC_USER_AGENT", "T t@example.com"), \
             mock.patch.object(checks.config, "FILING_FORMS", forms):
            state = {}
            sess.get.return_value = FakeResp(200, text=feed)
            checks.check_filings(state, self.api, by_cik, sess)
            sess.get.return_value = FakeResp(200, text=feed.replace("000001", "000002"))
            return state, checks.check_filings(state, self.api, by_cik, sess)

    def test_424b5_is_dilution(self):
        feed = ATOM_FEED.replace("8-K - Tiny", "424B5 - Tiny").replace("Item 1.01: Entry into a Material Definitive Agreement&lt;br&gt;", "")
        state, alerts = self.run_feed(feed, ["424B5"])
        self.assertEqual(len(alerts), 1)
        self.assertIn("dilution risk", alerts[0]["title"])
        self.assertIn("TINY", state["dilution"])

    def test_8k_is_catalyst(self):
        state, alerts = self.run_feed(ATOM_FEED, ["8-K"])
        self.assertIn("TINY", state["catalysts"])
        self.assertEqual(alerts[0]["_score"][1], "filing")

    def test_item_302_is_dilution(self):
        feed = ATOM_FEED.replace("Item 1.01: Entry into a Material Definitive Agreement", "Item 3.02: Unregistered Sales of Equity Securities")
        state, alerts = self.run_feed(feed, ["8-K"])
        self.assertIn("dilution", alerts[0]["title"])

    def test_tags_on_price_alert(self):
        notes = {"catalysts": {"XYZ": [{"day": "2026-12-15", "what": "News: XYZ wins Army deal"}]},
                 "dilution": {"XYZ": {"day": "2026-12-01", "what": "Shelf registration"}}}
        a = {"type": "big_move", "symbol": "XYZ", "price": 1.2, "pct_today": 20}
        f = quickscan.format_alert(a, notes, T0)
        self.assertIn("✅ catalyst", f["title"])
        self.assertIn("⚠️ dilution", f["title"])
        f = quickscan.format_alert(dict(a, symbol="NOPE"), notes, T0)
        self.assertNotIn("catalyst", f["title"])
        self.assertTrue(any("No news" in str(v) for _, v, _ in f["fields"]))

    def test_old_catalysts_pruned(self):
        state = {"catalysts": {"A": [{"day": "2026-12-01", "what": "x"}], "B": [{"day": "2026-12-15", "what": "y"}]},
                 "dilution": {"A": {"day": "2026-10-01", "what": "x"}}}
        checks.prune_notes(state, T0)
        self.assertEqual(list(state["catalysts"]), ["B"])
        self.assertEqual(state["dilution"], {})

    def test_post_records_score_and_strips_key(self):
        state = {}
        alerts = [dict(title="t", _score=("TINY", "news", 1.5))]
        with mock.patch.object(checks.discord, "send", return_value=True) as send:
            checks.post(alerts, state)
        self.assertNotIn("_score", send.call_args.kwargs)
        self.assertEqual(state["scorelog"][0]["sym"], "TINY")


class ScorecardTests(unittest.TestCase):
    def test_fill_and_summarize(self):
        log = []
        scorecard.record(log, "AAA", "big_move", 1.0, T0)
        scorecard.record(log, "BBB", "big_move", 2.0, T0)
        scorecard.fill(log, {"AAA": snap(1.1, day="2026-12-14"), "BBB": snap(1.9)}, T0 + timedelta(minutes=20))
        self.assertEqual(log[0]["p15"], 1.1)
        self.assertNotIn("p60", log[0])
        scorecard.fill(log, {"AAA": snap(1.2)}, T0 + timedelta(minutes=70))
        self.assertEqual(log[0]["p60"], 1.2)
        # next day: prevDailyBar is the alert's day -> close recorded
        scorecard.fill(log, {"AAA": snap(1.3, prev=1.25, day="2026-12-15")}, T0 + timedelta(days=1))
        self.assertEqual(log[0]["pclose"], 1.25)
        summary = scorecard.summarize(log, "2026-12-01T00:00:00Z")
        kind, stats = summary[0]
        self.assertEqual((kind, stats["n"]), ("big_move", 2))
        self.assertAlmostEqual(stats["p15"][0], 2.5)  # avg of +10% and -5%
        text = scorecard.format_summary(summary, 7)
        self.assertIn("Up 15/20/40%", text)

    def test_late_check_marks_missing(self):
        log = []
        scorecard.record(log, "AAA", "jump", 1.0, T0)
        scorecard.fill(log, {"AAA": snap(1.1)}, T0 + timedelta(minutes=200))
        self.assertIsNone(log[0]["p15"])
        self.assertIsNone(log[0]["p60"])

    def test_prunes_old(self):
        log = []
        scorecard.record(log, "AAA", "jump", 1.0, T0 - timedelta(days=60))
        scorecard.fill(log, {}, T0)
        self.assertEqual(log, [])

    def test_empty_summary(self):
        self.assertIn("No alerts", scorecard.format_summary([], 7))


class QuickScanStateTests(unittest.TestCase):
    def test_new_day_keeps_halts(self):
        st = {"day": "2026-12-14", "halts": {"k": "halted"}, "alerted": {"A": 15}, "sent_today": 9}
        quickscan.evaluate({}, st, "2026-12-15", 0.5)
        self.assertEqual(st["halts"], {"k": "halted"})
        self.assertEqual((st["alerted"], st["sent_today"]), ({}, 0))


if __name__ == "__main__":
    unittest.main()


class ConfigTests(unittest.TestCase):
    def test_empty_env_uses_default(self):
        from alertbot import config
        with mock.patch.dict(os.environ, {"FILING_FORMS": "", "MAX_PRICE": ""}):
            self.assertEqual(config._list("FILING_FORMS", "8-K,6-K"), ["8-K", "6-K"])
            self.assertEqual(config._float("MAX_PRICE", 5), 5.0)
            self.assertEqual(config._str("ALPACA_TRADING_URL", "x"), "x")


class AlpacaSymbolTests(unittest.TestCase):
    def test_drops_invalid_symbols_and_retries(self):
        import requests
        from alertbot.alpaca import Alpaca
        sess = mock.Mock()
        sess.headers = {}
        bad = mock.Mock(status_code=400, text='{"message":"code=400, message=invalid symbol: ABCD"}')
        err = requests.HTTPError(response=bad)
        calls = []

        def get(url, params=None, timeout=None):
            calls.append(params["symbols"])
            if "ABCD" in params["symbols"]:
                r = mock.Mock(status_code=400, ok=False)
                r.raise_for_status.side_effect = err
                return r
            r = mock.Mock(status_code=200, ok=True)
            r.json.return_value = {s: {"latestTrade": {"p": 1}} for s in params["symbols"].split(",")}
            return r

        sess.get.side_effect = get
        api = Alpaca("k", "s", session=sess)
        out = api.snapshots(["AAA", "ABCD", "ICR-PA", "BRK.B"])
        self.assertEqual(sorted(out), ["AAA", "BRK.B"])
        self.assertNotIn("ICR-PA", ",".join(calls))


class CheckPostLimitTests(unittest.TestCase):
    def test_dedupe_rank_and_caps(self):
        now = datetime(2026, 12, 15, 23, 30, tzinfo=timezone.utc)
        alerts = [dict(title=f"n{i}", _score=("AAA", "news", 1.0), _rank=i) for i in range(3)]
        alerts += [dict(title="dil", _score=("BBB", "dilution", 2.0), _rank=50),
                   dict(title="dil2", _score=("BBB", "dilution", 2.0), _rank=50)]
        alerts += [dict(title=f"x{i}", _score=(f"S{i}", "news", 1.0), _rank=1) for i in range(10)]
        state = {}
        with mock.patch.object(checks.discord, "send", return_value=True) as send:
            sent = checks.post(alerts, state, now)
        titles = [c.kwargs["title"] for c in send.call_args_list]
        self.assertEqual(sent, checks.MAX_ALERTS_PER_RUN)
        self.assertEqual(titles[0], "dil")          # most important first
        self.assertEqual(titles.count("dil2"), 0)   # one dilution warning per stock
        self.assertEqual(sum(t.startswith("n") for t in titles), 1)  # one news alert per stock per day
        with mock.patch.object(checks.discord, "send", return_value=True) as send:
            checks.post([dict(title="again", _score=("BBB", "dilution", 2.0))], state, now)
        send.assert_not_called()

    def test_daily_cap(self):
        now = datetime(2026, 12, 15, 21, 30, tzinfo=timezone.utc)  # after the close: full budget
        state = {}
        with mock.patch.object(checks.config, "MAX_CHECK_ALERTS_PER_DAY", 4), \
             mock.patch.object(checks.discord, "send", return_value=True) as send:
            checks.post([dict(title=f"a{i}", _score=(f"S{i}", "news", 1.0)) for i in range(3)], state, now)
            checks.post([dict(title=f"b{i}", _score=(f"T{i}", "news", 1.0)) for i in range(3)], state, now)
            self.assertEqual(send.call_count, 4)
            checks.post([dict(title="c", _score=("U", "news", 1.0))], state, now + timedelta(days=1))
            self.assertEqual(send.call_count, 5)  # new day resets

    def test_allowance_paced(self):
        with mock.patch.object(checks.config, "MAX_CHECK_ALERTS_PER_DAY", 20):
            self.assertEqual(checks.daily_allowance(datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)), 8)
            self.assertEqual(checks.daily_allowance(datetime(2026, 12, 16, 21, 0, tzinfo=timezone.utc)), 20)

    def test_quiet_news_skipped(self):
        api = mock.Mock()
        api.snapshots.side_effect = lambda syms: {s: {"latestTrade": {"p": 2.0}, "prevDailyBar": {"c": 2.0}} for s in syms}
        api.news.return_value = [{"id": 1, "headline": "old", "symbols": ["AAA"]}]
        state = {}
        checks.check_news(state, api, T0)
        api.news.return_value = [{"id": 2, "headline": "Company to present at conference", "symbols": ["QQQ"]}]
        self.assertEqual(checks.check_news(state, api, T0 + timedelta(minutes=15)), [])
