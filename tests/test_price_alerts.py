from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from core import price_alerts


class PriceAlertsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(price_alerts, "DATABASE", Path(folder.name) / "levels.sqlite3")
        database.start()
        self.addCleanup(database.stop)
        self.start = datetime(2026, 12, 4, 11, 31, 34, tzinfo=price_alerts.IST)
        self.first = int(self.start.timestamp()) // 60 * 60

    def test_completed_closes_trigger_once_and_persist(self):
        alerts = price_alerts.save_levels([("above", 25800), ("below", 25780)], self.start)
        duplicate = price_alerts.save_levels([("above", 25800)], self.start)
        self.assertEqual(alerts[0]["id"], duplicate[0]["id"])
        client = Mock()
        client.history.return_value = {"s": "ok", "candles": [
            [self.first, 25790, 25803, 25789, 25800, 0],
            [self.first + 60, 25800, 25806, 25780, 25801, 0],
            [self.first + 120, 25801, 25801, 25770, 25779, 0],
        ]}
        price_alerts.check_levels(datetime(2026, 12, 4, 11, 33, 5, tzinfo=price_alerts.IST), client)
        ready = price_alerts.pending_notifications()
        self.assertEqual([(r["price"], r["triggered"]) for r in ready], [(25801, self.first + 120)])
        price_alerts.mark_announced(ready[0]["id"])
        price_alerts.check_levels(datetime(2026, 12, 4, 11, 34, 5, tzinfo=price_alerts.IST), client)
        self.assertEqual([r["price"] for r in price_alerts.pending_notifications()], [25779])

    def test_retries_missing_candle_without_skipping_it(self):
        price_alerts.save_levels([("above", 25800)], self.start)
        client = Mock()
        client.history.return_value = {"s": "ok", "candles": []}
        now = datetime(2026, 12, 4, 11, 32, 5, tzinfo=price_alerts.IST)
        with self.assertRaises(price_alerts.AlertUnavailable):
            price_alerts.check_levels(now, client)
        self.assertIsNone(price_alerts.current_levels(now)[0]["checked"])
        client.history.return_value = {"s": "ok", "candles": [[self.first, 25799, 25810, 25790, 25801, 0]]}
        price_alerts.check_levels(now, client)
        self.assertEqual(price_alerts.pending_notifications()[0]["price"], 25801)
