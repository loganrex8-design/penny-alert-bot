import os
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone

os.environ.setdefault("ALERTBOT_ENV_FILE", "/nonexistent")

from alertbot import quickscan  # noqa: E402


def s(price, prev=1.0, vol=0, prev_vol=100000):
    return {"latestTrade": {"p": price}, "prevDailyBar": {"c": prev, "v": prev_vol}, "dailyBar": {"v": vol}}


class QuickScanTests(unittest.TestCase):
    def test_scoring_filters_and_once_per_day(self):
        st = {}
        stocks = {
            "GOOD": ("Good", s(1.25, vol=400000)),   # +25%, 8x volume -> score 25 + 45 = 70
            "THIN": ("Thin", s(1.25, vol=1000)),     # under $25k traded on IEX -> skipped
            "CHEAP": ("Cheap", s(0.5, prev=0.4, vol=900000)),  # under $1 -> skipped
            "MEH": ("Meh", s(1.16, vol=60000)),      # +16%, 1.2x volume -> score ~20 -> skipped
        }
        a = quickscan.evaluate(stocks, st, "d1", 0.5)
        self.assertEqual([x["symbol"] for x in a], ["GOOD"])
        self.assertGreaterEqual(a[0]["score"], 50)
        # same stock, a bit higher: no repeat alert
        self.assertEqual(quickscan.evaluate({"GOOD": ("Good", s(1.30, vol=500000))}, st, "d1", 0.5), [])
        # crosses +40%: one follow-up
        a = quickscan.evaluate({"GOOD": ("Good", s(1.45, vol=600000))}, st, "d1", 0.5)
        self.assertTrue(a and a[0]["follow_up"])
        self.assertEqual(quickscan.evaluate({"GOOD": ("Good", s(1.60, vol=700000))}, st, "d1", 0.5), [])

    def test_news_lifts_score(self):
        notes = {"catalysts": {"MEH": [{"day": "2026-12-15", "what": "News"}]}}
        now = datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc)
        a = quickscan.evaluate({"MEH": ("Meh", s(1.30, vol=60000))}, {}, "d", 0.5, {}, now)
        self.assertEqual(len(a), 0)  # +30% and 1.2x volume, no news: score ~34
        a = quickscan.evaluate({"MEH": ("Meh", s(1.30, vol=60000))}, {}, "d", 0.5, notes, now)
        self.assertEqual(len(a), 1)  # same move with news: ~59
        self.assertTrue(a[0]["catalyst"])

    def test_dilution_lowers_score(self):
        notes = {"dilution": {"GOOD": {"day": "2026-12-10", "what": "424B5"}}}
        a = quickscan.evaluate({"GOOD": ("Good", s(1.25, vol=400000))}, {}, "d", 0.5, notes)
        self.assertEqual(a, [])

    def test_daily_cap(self):
        with unittest.mock.patch.object(quickscan.config, "MAX_PRICE_ALERTS_PER_DAY", 3):
            st = {}
            stocks = {f"S{i}": (f"S{i}", s(1.2 + i / 100, vol=400000)) for i in range(5)}
            a = quickscan.evaluate(stocks, st, "d", 1.0)
            self.assertEqual([x["symbol"] for x in a], ["S4", "S3", "S2"])  # best scores first
            more = {f"T{i}": (f"T{i}", s(1.5, vol=900000)) for i in range(3)}
            self.assertEqual(quickscan.evaluate(more, st, "d", 1.0), [])
            self.assertEqual(len(quickscan.evaluate(more, st, "d2", 1.0)), 3)  # new day resets

    def test_budget_paced_from_the_open(self):
        with unittest.mock.patch.object(quickscan.config, "MAX_PRICE_ALERTS_PER_DAY", 20):
            st = {}
            stocks = {f"S{i}": (f"S{i}", s(1.3, vol=4000000)) for i in range(30)}
            self.assertEqual(len(quickscan.evaluate(stocks, st, "d", 0.05)), 7)   # ~30% at the open
            self.assertEqual(len(quickscan.evaluate(stocks, st, "d", 1.0)), 13)  # the rest later

    def test_session_fraction(self):
        now = datetime(2026, 12, 14, 17, 45, tzinfo=timezone.utc)  # 12:45 ET
        clock = {"next_close": (now + timedelta(minutes=195)).isoformat()}
        self.assertAlmostEqual(quickscan.session_fraction(clock, now), 0.5)

    def test_format(self):
        for t in ("big_move", "jump", "surge"):
            f = quickscan.format_alert({"type": t, "symbol": "X", "price": 1.2, "pct_today": 20, "jump": 9,
                                        "before": 1.1, "ratio": 5, "volume": 1000, "score": 60, "relvol": 5})
            self.assertIn("$X", f["title"])


if __name__ == "__main__":
    unittest.main()
