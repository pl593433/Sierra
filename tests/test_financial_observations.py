from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from core import financial_observations as obs


class ObservationsTests(unittest.TestCase):
    def test_snapshot_preserves_requested_order_and_whats_known(self):
        past = (datetime.now(timezone.utc)-timedelta(minutes=15)).isoformat()
        with patch.object(obs.finnhub,"lookup",return_value={
            "status":"ok","quote":{"symbol":"MSFT","price":100.5,"as_of_utc":past}}), patch.object(
            obs.frankfurter,"convert",return_value={"status":"ok","base":"USD","quote":"INR",
                                                   "rate":"83.9","rate_date":"2024-02-09","source":"reference"}):
            result=obs.snapshot([{"provider":"finnhub","symbol":"MSFT","currency":"USD"},
                                 {"provider":"frankfurter","base":"USD","currency":"INR"}],30)
        stock,fx=result["observations"]
        self.assertEqual(stock["freshness"],"stale")
        self.assertIsNone(stock["currency"])
        self.assertEqual(stock["requested_currency"],"USD")
        self.assertEqual(fx["value"],"83.9")
        self.assertEqual(fx["freshness"],"date_only")
        self.assertIsNone(fx["age_seconds"])

    def test_empty_futures_and_invalid_quotes_are_not_substituted(self):
        with patch.object(obs.coingecko,"lookup",return_value={"status":"error","message":"No quote"}) as lookup:
            result=obs.snapshot([{"provider":"coingecko","symbol":"bitcoin","currency":"USD"}])
            self.assertEqual(result["observations"][0]["status"],"unavailable")
            lookup.assert_called_once()
        with self.assertRaises(ValueError):
            obs.snapshot([{"provider":"fyers","symbol":"unknown"}])
        with patch.object(obs.finnhub,"lookup",return_value={
            "status":"ok","quote":{"symbol":"MSFT","price":"NaN","as_of_utc":None}}):
            self.assertEqual(obs.snapshot([{"provider":"finnhub","symbol":"MSFT"}])["observations"][0]["status"],"unavailable")

    def test_malformed_provider_response_does_not_drop_other_observations(self):
        with patch.object(obs.finnhub,"lookup",return_value={"status":"ok","quote":{}}), patch.object(
            obs.alpha_vantage,"lookup",return_value={"status":"ok","quote":{"symbol":"IBM","price":"123.4","trading_date":"2024-02-09"}}):
            one, two = obs.snapshot([{"provider":"finnhub","symbol":"MSFT"},
                                     {"provider":"alpha_vantage","symbol":"IBM"}])["observations"]
        self.assertEqual(one["status"],"unavailable")
        self.assertEqual(two["value"],"123.4")

    def test_capability_discovery_never_calls_provider(self):
        with patch.object(obs.coingecko,"lookup") as fetch:
            self.assertIn("coingecko",obs.capabilities())
        fetch.assert_not_called()
