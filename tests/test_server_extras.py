import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

os.environ.setdefault("ALERTBOT_ENV_FILE", "/nonexistent")

from alertbot import scanner  # noqa: E402
from tests.test_upgrades import HALT_RSS, snap  # noqa: E402

FRI_CLOSE = datetime(2026, 12, 18, 21, 30, tzinfo=timezone.utc)  # Friday 4:30 PM New York


class ExtrasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = mock.patch.multiple(
            scanner,
            SCORELOG_PATH=os.path.join(self.tmp.name, "data", "log.json"),
            META_PATH=os.path.join(self.tmp.name, "data", "meta.json"),
        )
        self.paths.start()
        self.api = mock.Mock()
        self.api.snapshots.return_value = {}

    def tearDown(self):
        self.paths.stop()
        self.tmp.cleanup()

    def test_format_alert_with_catalyst(self):
        notes = {"catalysts": {"XYZ": [{"day": "2026-12-18", "what": "News: big deal"}]}}
        f = scanner.format_alert({"type": "big_move", "symbol": "XYZ", "price": 1.2, "pct_today": 20}, {}, notes, FRI_CLOSE)
        self.assertIn("✅ catalyst", f["title"])

    def test_halts_and_scorecard(self):
        ex = scanner.Extras(self.api)
        stocks = {"TINY": ("Tiny", snap(1.5))}
        resp = mock.Mock(status_code=200, text=HALT_RSS)
        resp.raise_for_status.return_value = None
        with mock.patch("alertbot.halts.requests.get", return_value=resp), \
             mock.patch.object(scanner.discord, "send", return_value=True) as send:
            ex.halts(stocks, FRI_CLOSE)  # first read only remembers
            self.assertEqual(send.call_count, 0)
            ex.halts_at = -1e9
            resp.text = HALT_RSS.replace("10:02:11.123", "10:30:00")
            ex.halts(stocks, FRI_CLOSE)
            self.assertIn("HALTED", send.call_args.kwargs["title"])

            ex.record("TINY", "big_move", 1.5, FRI_CLOSE)
            self.assertTrue(os.path.exists(scanner.SCORELOG_PATH))
            with mock.patch("alertbot.context.requests.get") as get:
                get.return_value.json.return_value = {"scorelog": []}
                ex.weekly_scorecard(FRI_CLOSE)
                ex.weekly_scorecard(FRI_CLOSE)  # only once per week
            titles = [c.kwargs.get("title") or c.args[1] for c in send.call_args_list]
            self.assertEqual(sum("scorecard" in t for t in titles), 1)

    def test_no_scorecard_midweek(self):
        ex = scanner.Extras(self.api)
        with mock.patch.object(scanner.discord, "send") as send:
            ex.weekly_scorecard(datetime(2026, 12, 16, 21, 30, tzinfo=timezone.utc))
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
