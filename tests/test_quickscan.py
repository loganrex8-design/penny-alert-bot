import os
import unittest
from datetime import datetime, timedelta, timezone

os.environ.setdefault("ALERTBOT_ENV_FILE", "/nonexistent")

from alertbot import quickscan  # noqa: E402


def s(price, prev=1.0, vol=0, prev_vol=100000):
    return {"latestTrade": {"p": price}, "prevDailyBar": {"c": prev, "v": prev_vol}, "dailyBar": {"v": vol}}


class QuickScanTests(unittest.TestCase):
    def test_levels_jumps_and_surges(self):
        st = {}
        a = quickscan.evaluate({"AAA": ("A", s(1.16)), "BBB": ("B", s(1.0))}, st, "2026-12-14", 0.5)
        self.assertEqual([(x["symbol"], x["type"]) for x in a], [("AAA", "big_move")])
        # same level again: nothing. BBB jumps 10% since last run.
        a = quickscan.evaluate({"AAA": ("A", s(1.17)), "BBB": ("B", s(1.10))}, st, "2026-12-14", 0.5)
        self.assertEqual([(x["symbol"], x["type"]) for x in a], [("BBB", "jump")])
        # CCC: heavy volume for time of day (300k vs expected 50k), up 6%
        a = quickscan.evaluate({"CCC": ("C", s(1.06, vol=300000))}, st, "2026-12-14", 0.5)
        self.assertEqual([(x["symbol"], x["type"]) for x in a], [("CCC", "surge")])
        self.assertEqual(quickscan.evaluate({"CCC": ("C", s(1.06, vol=400000))}, st, "2026-12-14", 0.5), [])
        # new day resets
        a = quickscan.evaluate({"AAA": ("A", s(1.16))}, st, "2026-12-15", 0.5)
        self.assertEqual(len(a), 1)

    def test_skips_to_highest_level(self):
        st = {}
        a = quickscan.evaluate({"AAA": ("A", s(1.5))}, st, "d", 1)
        self.assertEqual(len(a), 1)
        self.assertEqual(quickscan.evaluate({"AAA": ("A", s(1.25))}, st, "d", 1), [])

    def test_session_fraction(self):
        now = datetime(2026, 12, 14, 17, 45, tzinfo=timezone.utc)  # 12:45 ET
        clock = {"next_close": (now + timedelta(minutes=195)).isoformat()}
        self.assertAlmostEqual(quickscan.session_fraction(clock, now), 0.5)

    def test_format(self):
        for t in ("big_move", "jump", "surge"):
            f = quickscan.format_alert({"type": t, "symbol": "X", "price": 1.2, "pct_today": 20, "jump": 9,
                                        "before": 1.1, "ratio": 5, "volume": 1000})
            self.assertIn("$X", f["title"])


if __name__ == "__main__":
    unittest.main()
